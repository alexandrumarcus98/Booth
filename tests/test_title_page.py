"""Tests for GET /api/title/{title_id} and the /title/{title_id} SPA route."""

from __future__ import annotations

import json
import time

import httpx
import pytest
import respx
from sqlalchemy import select, text

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, engine, init_db
from backend.app.main import app
from backend.app.models import User
from backend.app.security import create_session_token
from backend.app.services import library_mirror as lm
from backend.app.services import library_view as lv
from backend.app.services import media_db
from backend.app.services import title_page as tp
from backend.app.services.title_colours import SET_COLOURS, set_colour

_ADMIN_VER = 1


@pytest.fixture(autouse=True)
async def _clean_state(monkeypatch):
    global _ADMIN_VER
    await init_db()
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().first()
        _ADMIN_VER = int(getattr(admin, "token_version", 1) or 1) if admin is not None else 1
    lm.reset_last_good_qbit_torrents()
    await lm.ensure_library_mirror_schema(force=True)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM library_items"))
        await conn.execute(text("DELETE FROM title_facts"))
        await conn.execute(text("DELETE FROM playback_progress"))

    async def no_sync():
        return {}

    async def no_warnings(torrents):
        return {}

    monkeypatch.setattr(lm, "sync_library_mirror", no_sync)
    monkeypatch.setattr(lv, "sync_library_mirror", no_sync)
    monkeypatch.setattr(tp, "queue_warnings", no_warnings)
    yield
    lm.reset_last_good_qbit_torrents()


def _mock_queue(monkeypatch, ok: bool, torrents: list[dict]):
    async def queue(filter_status="all", force_refresh=False):
        return ok, torrents

    monkeypatch.setattr(lv.qb_client, "get_queue_with_status", queue)


async def _seed_facts(
    kind: str,
    name_key: str,
    year: int,
    *,
    tmdb_id: int = 11,
    title: str = "Example Film",
    runtime_min: int = 121,
    director: str = "Jane Doe",
    overview: str = "A full summary.",
    poster: str = "poster.jpg",
    backdrop: str = "still.jpg",
    colour: str = "#ef5d5d",
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT OR REPLACE INTO title_facts
                    (kind, name_key, year, tmdb_id, title, facts_year, runtime_min,
                     director, overview, poster, backdrop, colour, checked_at, colour_checked_at)
                VALUES
                    (:kind, :name_key, :year, :tmdb_id, :title, :year, :runtime_min,
                     :director, :overview, :poster, :backdrop, :colour, :now, :now)
                """
            ),
            {
                "kind": kind,
                "name_key": name_key,
                "year": year,
                "tmdb_id": tmdb_id,
                "title": title,
                "runtime_min": runtime_min,
                "director": director,
                "overview": overview,
                "poster": poster,
                "backdrop": backdrop,
                "colour": colour,
                "now": time.time(),
            },
        )


def _token(*, vault_unlocked: bool = False) -> str:
    vault_exp = int(time.time()) + 1800 if vault_unlocked else 0
    return create_session_token(
        settings.ADMIN_USERNAME,
        role="admin",
        vault_unlocked=vault_unlocked,
        vault_exp=vault_exp,
        ver=_ADMIN_VER,
    )


async def _admin_id() -> int:
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().first()
        assert user is not None
        return int(user.id)


async def test_owned_film(monkeypatch):
    await lm.replace_service_library_items(
        "radarr",
        [
            {
                "id": 7,
                "title": "Example Film",
                "year": 2021,
                "has_file": True,
                "file_path": "/secret/path/Example.Film.2021.1080p.BluRay.mkv",
                "size_bytes": 5_000_000_000,
                "tmdb_id": 11,
                "added_at": 1700000000.0,
            }
        ],
    )
    await _seed_facts("movie", "examplefilm", 2021, tmdb_id=11, colour="#ef5d5d")
    uid = await _admin_id()
    async with AsyncSessionLocal() as db:
        await media_db.upsert_playback_progress_row(
            db,
            user_id=uid,
            item_id="radarr:7",
            title="Example Film",
            position_seconds=340.5,
            duration_seconds=7260.0,
            completed=False,
        )
    _mock_queue(monkeypatch, True, [])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        res = await client.get("/api/title/radarr:7")

    assert res.status_code == 200
    body = res.json()
    assert body["title_id"] == "radarr:7"
    assert body["kind"] == "movie"
    assert body["colour"] == "#ef5d5d"
    assert body["runtime_min"] == 121
    assert body["director"] == "Jane Doe"
    assert body["overview"] == "A full summary."
    assert body["state"] == "ready"
    assert body["play_id"] == "radarr:7"
    assert body["position_seconds"] == 340.5
    assert body["duration_seconds"] == 7260.0
    assert body["completed"] is False
    assert len(body["copies"]) == 1
    assert body["copies"][0]["size_bytes"] == 5_000_000_000
    assert body["copies"][0]["resolution"] == "1080p"
    assert body["copies"][0]["source"] == "BluRay"
    assert "/secret/path" not in json.dumps(body)


async def test_film_downloading_for_radarr(monkeypatch):
    h = "a" * 40
    await lm.replace_service_library_items(
        "radarr",
        [{"id": 7, "title": "Example Film", "year": 2021, "has_file": False, "tmdb_id": 11}],
    )
    _mock_queue(
        monkeypatch,
        True,
        [
            {
                "hash": h,
                "name": "Example.Film.2021.1080p.WEB-DL",
                "category": "Movies",
                "progress": 0.62,
                "size": 2_000_000_000,
            }
        ],
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        res = await client.get("/api/title/radarr:7")

    assert res.status_code == 200
    body = res.json()
    assert body["state"] == "downloading"
    assert body["download_pct"] == 62
    assert body["play_id"] == f"qb:{h}"
    assert body["copies"][0]["play_id"] == f"qb:{h}"
    assert body["copies"][0]["state"] == "downloading"
    assert body["copies"][0]["download_pct"] == 62


async def test_missing_film(monkeypatch):
    await lm.replace_service_library_items(
        "radarr",
        [{"id": 8, "title": "Missing Film", "year": 2023, "has_file": False}],
    )
    _mock_queue(monkeypatch, True, [])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        res = await client.get("/api/title/radarr:8")

    assert res.status_code == 200
    body = res.json()
    assert body["state"] == "missing"
    assert body["play_id"] is None
    assert body["copies"] == []


async def test_same_file_is_listed_once(monkeypatch):
    h1, h2 = "a" * 40, "b" * 40
    await lm.replace_service_library_items(
        "radarr",
        [
            {
                "id": 7,
                "title": "Example Film",
                "year": 2021,
                "has_file": True,
                "file_path": "/media/Example.Film.2021.1080p.BluRay.mkv",
                "size_bytes": 5_000_000_000,
            }
        ],
    )
    _mock_queue(
        monkeypatch,
        True,
        [
            # Within 2% of Radarr's size -> deduplicated
            {
                "hash": h1,
                "name": "Example.Film.2021.1080p.BluRay",
                "category": "Movies",
                "progress": 1.0,
                "size": 5_050_000_000,
            },
            # Different size -> listed as second copy
            {
                "hash": h2,
                "name": "Example.Film.2021.2160p.REMUX",
                "category": "Movies",
                "progress": 1.0,
                "size": 25_000_000_000,
            },
        ],
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        res = await client.get("/api/title/radarr:7")

    assert res.status_code == 200
    copies = res.json()["copies"]
    assert [c["play_id"] for c in copies] == ["radarr:7", f"qb:{h2}"]


async def test_sonarr_show_plays_only_its_first_episode(monkeypatch):
    direct_hash = "c" * 40
    await lm.replace_service_library_items(
        "sonarr",
        [{"id": 5, "title": "Example Show", "year": 2020, "has_file": True, "episode_count": 8}],
    )
    await _seed_facts("tv", "exampleshow", 2020, tmdb_id=22, title="Example Show", director="Should Not Show")
    _mock_queue(
        monkeypatch,
        True,
        [{"hash": direct_hash, "name": "Direct.Show.S01E01.1080p", "category": "TV Shows", "progress": 1.0}],
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        sonarr_res = await client.get("/api/title/sonarr:5")
        direct_res = await client.get(f"/api/title/qb:{direct_hash}")

    s_body = sonarr_res.json()
    assert s_body["first_episode_only"] is True
    assert s_body["director"] is None
    assert s_body["episode_count"] == 8

    d_body = direct_res.json()
    assert d_body["first_episode_only"] is False


@respx.mock
async def test_tmdb_ids(monkeypatch):
    await _seed_facts("movie", "unownedfilm", 2024, tmdb_id=11, title="Unowned Film")
    await lm.replace_service_library_items(
        "radarr",
        [{"id": 7, "title": "Owned Film", "year": 2022, "has_file": True, "tmdb_id": 12}],
    )
    await _seed_facts("movie", "ownedfilm", 2022, tmdb_id=12, title="Owned Film")
    _mock_queue(monkeypatch, True, [])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        unowned = await client.get("/api/title/tmdb:movie:11")
        owned = await client.get("/api/title/tmdb:movie:12")
        unknown = await client.get("/api/title/tmdb:movie:999")

    assert unowned.status_code == 200
    assert unowned.json()["title_id"] == "tmdb:movie:11"
    assert unowned.json()["state"] == "missing"

    assert owned.status_code == 200
    assert owned.json()["title_id"] == "radarr:7"

    assert unknown.status_code == 404


async def test_unsafe_file_is_reported(monkeypatch):
    h = "d" * 40
    _mock_queue(
        monkeypatch,
        True,
        [{"hash": h, "name": "Risky.Film.2021.1080p", "category": "Movies", "progress": 1.0, "size": 100}],
    )

    async def warn(torrents):
        return {h: "Contains an executable file."}

    monkeypatch.setattr(tp, "queue_warnings", warn)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        res = await client.get(f"/api/title/qb:{h}")

    assert res.status_code == 200
    assert res.json()["copies"][0]["file_warning"] == "Contains an executable file."


async def test_locked_title_is_the_same_as_an_unknown_one(monkeypatch):
    adult_hash = "e" * 40
    await lm.replace_service_library_items("whisparr", [{"id": 3, "title": "Private Entry", "year": 2024}])
    _mock_queue(
        monkeypatch,
        True,
        [{"hash": adult_hash, "name": "Private.Clip.2024.XXX.1080p", "category": "adult", "progress": 1.0}],
    )

    ids = [
        "whisparr:3",
        f"qb:{adult_hash}",
        f"qb:{'f' * 40}",
        "radarr:999",
        "tmdb:movie:0",
        "tmdb:tv:0",
        "tmdb:movie:999",
        "tmdb:movie:x",
        "nonsense",
        "a" * 300,
    ]
    responses: list[httpx.Response] = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token(vault_unlocked=False))
        for tid in ids:
            responses.append(await client.get(f"/api/title/{tid}"))

    ref_headers = {k.lower(): v for k, v in responses[0].headers.items() if k.lower() != "x-request-id"}
    for res in responses:
        assert res.status_code == 404
        assert res.json() == {"detail": "We can't find that title."}
        cur_headers = {k.lower(): v for k, v in res.headers.items() if k.lower() != "x-request-id"}
        assert cur_headers == ref_headers


async def test_adult_title_vault_open(monkeypatch):
    await lm.replace_service_library_items(
        "whisparr", [{"id": 3, "title": "Shared Title", "year": 2024, "has_file": True}]
    )
    await _seed_facts("movie", "sharedtitle", 2024, colour="#ef5d5d", runtime_min=99, backdrop="leak.jpg")
    _mock_queue(monkeypatch, True, [])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token(vault_unlocked=True))
        res = await client.get("/api/title/whisparr:3")

    assert res.status_code == 200
    body = res.json()
    assert body["kind"] == "adult"
    assert body["colour"] == set_colour("sharedtitle")
    assert body["colour"] in SET_COLOURS
    assert body["director"] is None
    assert body["overview"] is None
    assert body["runtime_min"] is None
    assert body["backdrop_url"] is None


async def test_works_with_qbittorrent_down(monkeypatch):
    await lm.replace_service_library_items(
        "radarr", [{"id": 7, "title": "Example Film", "year": 2021, "has_file": True}]
    )
    lm.remember_qbit_torrents(
        [{"hash": "1" * 40, "name": "Cached.Film.2020.1080p", "category": "Movies", "progress": 1.0}]
    )
    _mock_queue(monkeypatch, False, [])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        res = await client.get("/api/title/radarr:7")

    assert res.status_code == 200
    assert res.json()["title_id"] == "radarr:7"


async def test_not_cached(monkeypatch):
    await lm.replace_service_library_items(
        "radarr", [{"id": 7, "title": "Example Film", "year": 2021, "has_file": True}]
    )
    _mock_queue(monkeypatch, True, [])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        res = await client.get("/api/title/radarr:7")

    assert res.status_code == 200
    assert res.headers.get("cache-control") == "private, no-store"


async def test_signed_out():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/title/radarr:7")
    assert res.status_code == 401


async def test_page_address_serves_the_app():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        lib = await client.get("/library")
        get_res = await client.get("/title/tmdb:movie:11")
        head_res = await client.head("/title/tmdb:movie:11")
    assert get_res.status_code == lib.status_code == 200
    assert head_res.status_code == 200
    assert get_res.headers.get("cache-control") == lib.headers.get("cache-control")


async def test_two_direct_copies_open_same_title_page_and_list_both(monkeypatch):
    h1, h2 = "1" * 40, "2" * 40
    _mock_queue(
        monkeypatch,
        True,
        [
            {
                "hash": h1,
                "name": "Example.Film.2021.1080p.WEB-DL",
                "category": "Movies",
                "progress": 1.0,
                "size": 2_000_000_000,
            },
            {
                "hash": h2,
                "name": "Example.Film.2021.2160p.REMUX",
                "category": "Movies",
                "progress": 0.4,
                "size": 20_000_000_000,
            },
        ],
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        first = await client.get(f"/api/title/qb:{h1}")
        second = await client.get(f"/api/title/qb:{h2}")

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["title_id"] == first.json()["title_id"] == f"qb:{h1}"
    assert [c["play_id"] for c in first.json()["copies"]] == [f"qb:{h1}", f"qb:{h2}"]
    assert [c["play_id"] for c in second.json()["copies"]] == [f"qb:{h1}", f"qb:{h2}"]


async def test_old_download_link_redirects_after_radarr_takes_over(monkeypatch):
    h = "3" * 40
    await lm.replace_service_library_items(
        "radarr",
        [
            {
                "id": 7,
                "title": "Example Film",
                "year": 2021,
                "has_file": True,
                "file_path": "/media/Example.Film.2021.1080p.BluRay.mkv",
                "size_bytes": 5_000_000_000,
            }
        ],
    )
    _mock_queue(
        monkeypatch,
        True,
        [
            {
                "hash": h,
                "name": "Example.Film.2021.1080p.BluRay",
                "category": "Movies",
                "progress": 1.0,
                "size": 5_000_000_000,
            }
        ],
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token())
        res = await client.get(f"/api/title/qb:{h}")

    assert res.status_code == 200
    body = res.json()
    assert body["title_id"] == "radarr:7"
    assert [c["play_id"] for c in body["copies"]] == ["radarr:7"]


async def test_adult_duplicate_stays_404_when_locked_even_if_name_matches_radarr(monkeypatch):
    adult_hash = "4" * 40
    await lm.replace_service_library_items(
        "radarr",
        [{"id": 7, "title": "Shared Title", "year": 2024, "has_file": True}],
    )
    _mock_queue(
        monkeypatch,
        True,
        [
            {
                "hash": adult_hash,
                "name": "Shared.Title.2024.XXX.1080p",
                "category": "adult",
                "progress": 1.0,
                "size": 2_000_000_000,
            }
        ],
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token(vault_unlocked=False))
        res = await client.get(f"/api/title/qb:{adult_hash}")

    assert res.status_code == 404
    assert res.json() == {"detail": "We can't find that title."}


async def test_missing_radarr_and_sonarr_open_finished_download_page(monkeypatch):
    movie_hash, show_hash = "5" * 40, "6" * 40
    await lm.replace_service_library_items(
        "radarr",
        [
            {
                "id": 7,
                "title": "Example Film",
                "year": 2021,
                "has_file": False,
                "poster_url": "/api/media/preview/img/radarr.jpg?size=w342",
                "tmdb_id": 11,
            }
        ],
    )
    await lm.replace_service_library_items(
        "sonarr",
        [
            {
                "id": 5,
                "title": "Example Show",
                "year": 2020,
                "has_file": False,
                "episode_count": 8,
            }
        ],
    )
    await lm.replace_service_library_items(
        "whisparr",
        [{"id": 9, "title": "Example Film", "year": 2021, "has_file": False}],
    )
    _mock_queue(
        monkeypatch,
        True,
        [
            {
                "hash": movie_hash,
                "name": "Example.Film.2021.1080p.BluRay",
                "category": "Movies",
                "progress": 1.0,
                "size": 4_000_000_000,
            },
            {
                "hash": show_hash,
                "name": "Example.Show.2020.S01E01.1080p.WEB-DL",
                "category": "TV Shows",
                "progress": 1.0,
                "size": 2_000_000_000,
            },
        ],
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(settings.COOKIE_NAME, _token(vault_unlocked=False))
        radarr_res = await client.get("/api/title/radarr:7")
        movie_dl_res = await client.get(f"/api/title/qb:{movie_hash}")
        sonarr_res = await client.get("/api/title/sonarr:5")
        show_dl_res = await client.get(f"/api/title/qb:{show_hash}")
        whisparr_res = await client.get("/api/title/whisparr:9")
        unknown_res = await client.get("/api/title/radarr:999")

    assert radarr_res.status_code == 200
    assert radarr_res.json() == movie_dl_res.json()
    assert radarr_res.json()["title_id"] == f"qb:{movie_hash}"

    assert sonarr_res.status_code == 200
    assert sonarr_res.json() == show_dl_res.json()
    assert sonarr_res.json()["title_id"] == f"qb:{show_hash}"

    assert whisparr_res.status_code == unknown_res.status_code == 404
    assert whisparr_res.json() == unknown_res.json() == {"detail": "We can't find that title."}
