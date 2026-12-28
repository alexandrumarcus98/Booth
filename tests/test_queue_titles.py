"""Tests for matching queue downloads to library titles and colours."""

from __future__ import annotations

import time

import httpx
import pytest
from sqlalchemy import select, text

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, engine, init_db
from backend.app.main import app
from backend.app.models import User
from backend.app.routers import queue as queue_router
from backend.app.security import create_session_token, get_current_session
from backend.app.services import library_mirror as lm
from backend.app.services import library_view as lv
from backend.app.services.title_colours import SET_COLOURS, set_colour

_ADMIN_VER = 1


@pytest.fixture(autouse=True)
async def _clean_tables(monkeypatch):
    global _ADMIN_VER
    await init_db()
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().first()
        _ADMIN_VER = int(getattr(admin, "token_version", 1) or 1) if admin is not None else 1
    await lm.ensure_library_mirror_schema(force=True)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM library_items"))
        await conn.execute(text("DELETE FROM title_facts"))

    async def no_sync():
        return {}

    async def no_warnings(torrents):
        return {}

    monkeypatch.setattr(lm, "sync_library_mirror", no_sync)
    monkeypatch.setattr(queue_router, "queue_warnings", no_warnings)
    yield


async def _seed_facts(
    kind: str,
    name_key: str,
    year: int,
    *,
    tmdb_id: int = 10,
    title: str = "Example Film",
    poster: str = "fact.jpg",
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
                    (:kind, :name_key, :year, :tmdb_id, :title, :year, 120,
                     'Director', 'Overview', :poster, 'still.jpg', :colour, :now, :now)
                """
            ),
            {
                "kind": kind,
                "name_key": name_key,
                "year": year,
                "tmdb_id": tmdb_id,
                "title": title,
                "poster": poster,
                "colour": colour,
                "now": time.time(),
            },
        )


def _torrent(h: str, name: str, category: str = "Movies", **extra) -> dict:
    return {
        "hash": h,
        "name": name,
        "size": 1000,
        "progress": 0.5,
        "dlspeed": 10,
        "upspeed": 0,
        "eta": 100,
        "state": "downloading",
        "category": category,
        "num_seeds": 5,
        "num_leechs": 1,
        **extra,
    }


async def test_torrent_of_a_radarr_film_points_at_it():
    h = "a" * 40
    await lm.replace_service_library_items(
        "radarr",
        [
            {
                "id": 7,
                "title": "Example Film",
                "year": 2021,
                "has_file": False,
                "poster_url": "/api/media/preview/img/radarr.jpg?size=w342",
            }
        ],
    )
    await _seed_facts("movie", "examplefilm", 2021, colour="#7d84f2")

    refs = await lv.match_torrents([_torrent(h, "Example.Film.2021.1080p.WEB-DL")])
    ref = refs[h]
    assert ref.title_id == "radarr:7"
    assert ref.title == "Example Film"
    assert ref.year == 2021
    assert ref.poster_url == "/api/media/preview/img/radarr.jpg?size=w342"
    assert ref.colour == "#7d84f2"


async def test_finished_torrent_replacing_missing_radarr_points_at_playable_copy():
    h = "2" * 40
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
    await _seed_facts("movie", "examplefilm", 2021, tmdb_id=11, colour="#7d84f2")

    refs = await lv.match_torrents([_torrent(h, "Example.Film.2021.1080p.BluRay", progress=1.0)])
    ref = refs[h]
    assert ref.title_id == f"qb:{h}"
    assert ref.title == "Example Film"
    assert ref.year == 2021
    assert ref.poster_url == "/api/media/preview/img/radarr.jpg?size=w342"
    assert ref.colour == "#7d84f2"


async def test_two_direct_copies_share_one_title_id():
    h1, h2 = "3" * 40, "4" * 40
    await _seed_facts("movie", "examplefilm", 2021, tmdb_id=11, title="Example Film", colour="#7d84f2")

    refs = await lv.match_torrents(
        [
            _torrent(h1, "Example.Film.2021.1080p.WEB-DL", progress=1.0, size=2_000_000_000),
            _torrent(h2, "Example.Film.2021.2160p.REMUX", progress=0.5, size=20_000_000_000),
        ]
    )
    assert refs[h1].title_id == f"qb:{h1}"
    assert refs[h2].title_id == f"qb:{h1}"


async def test_missing_radarr_finished_and_downloading_copies_share_canonical_id():
    h1, h2 = "5" * 40, "6" * 40
    await lm.replace_service_library_items(
        "radarr",
        [{"id": 7, "title": "Example Film", "year": 2021, "has_file": False, "tmdb_id": 11}],
    )
    refs = await lv.match_torrents(
        [
            _torrent(h1, "Example.Film.2021.1080p.WEB-DL", progress=0.4, size=2_000_000_000),
            _torrent(h2, "Example.Film.2021.2160p.BluRay", progress=1.0, size=10_000_000_000),
        ]
    )
    assert refs[h1].title_id == f"qb:{h2}"
    assert refs[h2].title_id == f"qb:{h2}"


async def test_direct_torrent_with_facts_uses_its_own_page():
    h = "b" * 40
    await _seed_facts("movie", "directfilm", 2022, title="Direct Film", poster="direct.jpg", colour="#e7a818")

    refs = await lv.match_torrents([_torrent(h, "Direct.Film.2022.1080p.BluRay")])
    ref = refs[h]
    assert ref.title_id == f"qb:{h}"
    assert ref.title == "Direct Film"
    assert ref.poster_url == "/api/media/preview/img/direct.jpg?size=w342"
    assert ref.colour == "#e7a818"


async def test_unmatched_torrent_keeps_its_file_name(monkeypatch):
    h = "c" * 40
    raw_name = "Obscure.Release.2019.720p.WEB"

    async def fake_visible(vault_unlocked=False):
        return [_torrent(h, raw_name)]

    monkeypatch.setattr(queue_router, "get_visible_torrents", fake_visible)
    token = create_session_token(settings.ADMIN_USERNAME, role="admin", vault_unlocked=False, ver=_ADMIN_VER)
    app.dependency_overrides[get_current_session] = lambda: {
        "sub": settings.ADMIN_USERNAME,
        "role": "admin",
        "vault_unlocked": False,
    }
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.cookies.set(settings.COOKIE_NAME, token)
            res = await client.get("/api/queue")
    finally:
        app.dependency_overrides.pop(get_current_session, None)

    assert res.status_code == 200
    [item] = res.json()
    assert item["title_id"] == f"qb:{h}"
    assert item["title"] is None
    assert item["name"] == raw_name
    assert item["colour"] == set_colour("obscurerelease")


async def test_wrong_year_is_not_a_match():
    h = "d" * 40
    await lm.replace_service_library_items("radarr", [{"id": 7, "title": "Example Film", "year": 1984}])

    refs = await lv.match_torrents([_torrent(h, "Example.Film.2021.1080p.WEB-DL")])
    ref = refs[h]
    assert ref.title_id == f"qb:{h}"
    assert ref.title is None


async def test_game_has_no_title_page():
    h = "e" * 40
    refs = await lv.match_torrents([_torrent(h, "Some.Game.v1.2", category="games")])
    assert refs == {}


async def test_adult_torrent_vault_open_and_locked(monkeypatch):
    h = "f" * 40
    adult = _torrent(h, "Shared.Title.2024.XXX.1080p", category="adult")
    await _seed_facts("movie", "sharedtitle", 2024, title="Normal Film", poster="leak.jpg", colour="#ef5d5d")
    await lm.replace_service_library_items("whisparr", [{"id": 3, "title": "Shared Title", "year": 2024}])

    async def fake_visible(vault_unlocked=False):
        return [adult] if vault_unlocked else []

    monkeypatch.setattr(queue_router, "get_visible_torrents", fake_visible)

    # Vault open
    vault_exp = int(time.time()) + 1800
    open_tok = create_session_token(
        settings.ADMIN_USERNAME, role="admin", vault_unlocked=True, vault_exp=vault_exp, ver=_ADMIN_VER
    )
    app.dependency_overrides[get_current_session] = lambda: {
        "sub": settings.ADMIN_USERNAME,
        "role": "admin",
        "vault_unlocked": True,
        "vault_exp": vault_exp,
    }
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.cookies.set(settings.COOKIE_NAME, open_tok)
            res_open = await client.get("/api/queue")
    finally:
        app.dependency_overrides.pop(get_current_session, None)
    assert res_open.status_code == 200
    [item] = res_open.json()
    assert item["title_id"] == f"qb:{h}"
    assert item["title"] is None
    assert item["poster_url"] is None
    assert item["colour"] == set_colour("sharedtitle")
    assert item["colour"] in SET_COLOURS

    # Vault locked
    locked_tok = create_session_token(settings.ADMIN_USERNAME, role="admin", vault_unlocked=False, ver=_ADMIN_VER)
    app.dependency_overrides[get_current_session] = lambda: {
        "sub": settings.ADMIN_USERNAME,
        "role": "admin",
        "vault_unlocked": False,
    }
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.cookies.set(settings.COOKIE_NAME, locked_tok)
            res_locked = await client.get("/api/queue")
    finally:
        app.dependency_overrides.pop(get_current_session, None)
    assert res_locked.status_code == 200
    assert res_locked.json() == []


async def test_queue_still_answers_when_matching_fails(monkeypatch):
    h = "1" * 40

    async def fake_visible(vault_unlocked=False):
        return [_torrent(h, "Example.Film.2021.1080p")]

    async def boom(torrents):
        raise RuntimeError("db busy")

    monkeypatch.setattr(queue_router, "get_visible_torrents", fake_visible)
    monkeypatch.setattr(queue_router, "match_torrents", boom)
    token = create_session_token(settings.ADMIN_USERNAME, role="admin", vault_unlocked=False, ver=_ADMIN_VER)
    app.dependency_overrides[get_current_session] = lambda: {
        "sub": settings.ADMIN_USERNAME,
        "role": "admin",
        "vault_unlocked": False,
    }
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.cookies.set(settings.COOKIE_NAME, token)
            res = await client.get("/api/queue")
    finally:
        app.dependency_overrides.pop(get_current_session, None)

    assert res.status_code == 200
    [item] = res.json()
    assert item["title_id"] is None
    assert item["title"] is None
    assert item["year"] is None
    assert item["poster_url"] is None
    assert item["colour"] is None
