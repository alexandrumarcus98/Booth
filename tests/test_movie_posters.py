"""TMDB posters for movies downloaded directly through qBittorrent (no Radarr entry)."""

from __future__ import annotations

import httpx
import pytest
import respx
from sqlalchemy import text

from backend.app.config import settings
from backend.app.database import engine
from backend.app.security import create_session_token
from backend.app.services import http_clients
from backend.app.services import library_mirror as lm
from backend.app.services import tmdb as tmdb_mod

SEARCH_URL = "https://api.themoviedb.org/3/search/movie"


@pytest.fixture(autouse=True)
async def _clean_state(monkeypatch):
    await http_clients.close_http_clients()
    tmdb_mod.clear_tmdb_caches()
    monkeypatch.setattr(settings, "TMDB_READ_ONLY_API_KEY", "test-key")
    await lm.ensure_library_mirror_schema(force=True)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM library_items"))
        await conn.execute(text("DELETE FROM movie_posters"))
    yield
    await http_clients.close_http_clients()


def _hit(title: str, year: int, poster: str = "/p.jpg", **extra) -> dict:
    return {"id": 1, "title": title, "release_date": f"{year}-05-01", "poster_path": poster, **extra}


def _torrent(name: str, h: str = "a", **extra) -> dict:
    return {"hash": h * 40, "name": name, "progress": 1.0, "category": "", **extra}


def _mock_search(results: list[dict]):
    return respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, json={"results": results}))


async def _library(torrents: list[dict]) -> dict:
    overview = {"movies": [], "shows": [], "adult": []}
    return await lm.attach_direct_movie_posters(lm.merge_qbit_torrents_into_library(overview, torrents))


@respx.mock
async def test_lookup_prefers_exact_title_over_a_more_popular_near_match():
    _mock_search(
        [
            _hit("Avatar: The Way of Water", 2009, "/water.jpg", popularity=900),
            _hit("Avatar", 2009, "/avatar.jpg", popularity=5),
        ]
    )
    assert await tmdb_mod.lookup_movie_poster("Avatar", 2009) == "avatar.jpg"


@respx.mock
async def test_lookup_never_guesses_when_only_a_similar_title_exists():
    _mock_search([_hit("Avatar: The Way of Water", 2009, "/water.jpg", popularity=900)])
    assert await tmdb_mod.lookup_movie_poster("Avatar", 2009) is None


@respx.mock
@pytest.mark.parametrize(("found_year", "expected"), [(2021, "p.jpg"), (2022, "p.jpg"), (1984, None)])
async def test_lookup_accepts_only_years_within_one(found_year, expected):
    _mock_search([_hit("Dune", found_year)])
    assert await tmdb_mod.lookup_movie_poster("Dune", 2021) == expected


@respx.mock
async def test_lookup_ignores_results_flagged_adult():
    _mock_search([_hit("Dune", 2021, adult=True)])
    assert await tmdb_mod.lookup_movie_poster("Dune", 2021) is None


@respx.mock
@pytest.mark.parametrize("reply", [httpx.Response(429), httpx.Response(500), httpx.ReadTimeout("slow")])
async def test_lookup_failure_is_not_reported_as_not_found(reply):
    respx.get(SEARCH_URL).mock(side_effect=[reply])
    with pytest.raises(tmdb_mod.TmdbLookupError):
        await tmdb_mod.lookup_movie_poster("Dune", 2021)


@respx.mock
async def test_direct_movie_gets_poster_without_a_lookup_on_the_read_path():
    route = _mock_search([_hit("Dune", 2021, "/dune.jpg")])
    torrents = [_torrent("Dune.2021.1080p.BluRay.x264-GRP")]

    before = await _library(torrents)
    assert before["movies"][0]["poster_url"] is None
    assert route.call_count == 0

    await lm.refresh_direct_movie_posters(torrents)
    looked_up = route.call_count
    after = await _library(torrents)
    assert after["movies"][0]["poster_url"] == "/api/media/preview/img/dune.jpg?size=w342"
    assert route.call_count == looked_up


@respx.mock
async def test_radarr_poster_is_kept():
    overview = {
        "movies": [
            {
                "id": 7,
                "title": "Dune",
                "clean_title": "dune",
                "year": 2021,
                "has_file": False,
                "poster_url": "/radarr.jpg",
            }
        ],
        "shows": [],
        "adult": [],
    }
    _mock_search([_hit("Dune", 2021, "/tmdb.jpg")])
    torrents = [_torrent("Dune.2021.1080p.BluRay")]
    await lm.refresh_direct_movie_posters(torrents)
    merged = await lm.attach_direct_movie_posters(lm.merge_qbit_torrents_into_library(overview, torrents))
    assert [m["poster_url"] for m in merged["movies"]] == ["/radarr.jpg"]


@respx.mock
@pytest.mark.parametrize(
    "torrent",
    [
        _torrent("Some Home Recording 1080p"),
        _torrent("Studio.Title.2024.XXX.1080p"),
        _torrent("Studio.Title.2024.1080p", category="adult-manual"),
        _torrent("Severance.2022.S01E01.1080p"),
    ],
    ids=["no-year", "adult-name", "adult-category", "tv-episode"],
)
async def test_names_that_must_not_be_sent_to_tmdb(torrent):
    route = _mock_search([])
    await lm.refresh_direct_movie_posters([torrent])
    assert route.call_count == 0


@respx.mock
async def test_not_found_is_remembered_then_retried_after_a_week(monkeypatch):
    route = _mock_search([])
    torrents = [_torrent("Obscure.Film.2019.1080p.WEB-DL")]
    await lm.refresh_direct_movie_posters(torrents)
    first = route.call_count
    assert first > 0
    await lm.refresh_direct_movie_posters(torrents)
    assert route.call_count == first

    async with engine.begin() as conn:
        await conn.execute(text("UPDATE movie_posters SET checked_at = checked_at - :s"), {"s": 7 * 86400 + 1})
    await lm.refresh_direct_movie_posters(torrents)
    assert route.call_count > first


@respx.mock
async def test_tmdb_outage_stops_the_run_and_is_retried_next_time():
    route = respx.get(SEARCH_URL).mock(return_value=httpx.Response(503))
    torrents = [_torrent("Dune.2021.1080p", "a"), _torrent("Heat.1995.1080p", "b")]
    await lm.refresh_direct_movie_posters(torrents)
    assert route.call_count == 1

    route.mock(return_value=httpx.Response(200, json={"results": [_hit("Dune", 2021, "/dune.jpg")]}))
    await lm.refresh_direct_movie_posters(torrents[:1])
    assert (await _library(torrents[:1]))["movies"][0]["poster_url"].startswith("/api/media/preview/img/dune.jpg")


@respx.mock
async def test_lookups_per_run_are_limited(monkeypatch):
    monkeypatch.setattr(lm, "_MAX_MOVIE_POSTER_LOOKUPS", 2)
    _mock_search([])
    torrents = [_torrent(f"Film {w}.2019.1080p", h) for w, h in (("One", "a"), ("Two", "b"), ("Three", "c"))]
    await lm.refresh_direct_movie_posters(torrents)
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT COUNT(*) FROM movie_posters"))).scalar() == 2


@respx.mock
async def test_no_lookups_without_a_tmdb_key(monkeypatch):
    monkeypatch.setattr(settings, "TMDB_READ_ONLY_API_KEY", "")
    route = _mock_search([])
    await lm.refresh_direct_movie_posters([_torrent("Dune.2021.1080p")])
    assert route.call_count == 0


@respx.mock
async def test_library_sync_step_fills_posters_from_the_live_queue(monkeypatch):
    _mock_search([_hit("Dune", 2021, "/dune.jpg")])
    torrents = [_torrent("Dune.2021.1080p")]

    async def no_sync():
        return {}

    async def queue(filter_status="all", force_refresh=False):
        return True, torrents

    monkeypatch.setattr(lm, "sync_library_mirror", no_sync)
    monkeypatch.setattr(lm.qb_client, "get_queue_with_status", queue)
    await lm._run_library_sync_step()
    assert (await _library(torrents))["movies"][0]["poster_url"].startswith("/api/media/preview/img/dune.jpg")


@respx.mock
async def test_library_endpoint_returns_saved_posters(monkeypatch):
    from backend.app.main import app
    from backend.app.routers import library as library_router
    from backend.app.security import get_current_session

    _mock_search([_hit("Dune", 2021, "/dune.jpg")])
    torrents = [_torrent("Dune.2021.1080p")]
    await lm.refresh_direct_movie_posters(torrents)

    async def queue(filter_status="all", force_refresh=False):
        return True, torrents

    monkeypatch.setattr(library_router.qb_client, "get_queue_with_status", queue)
    token = create_session_token("u1", role="user", vault_unlocked=False)
    app.dependency_overrides[get_current_session] = lambda: {"sub": "u1", "role": "user", "vault_unlocked": False}
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.cookies.set(settings.COOKIE_NAME, token)
            res = await client.get("/api/library")
    finally:
        app.dependency_overrides.pop(get_current_session, None)
        lm.reset_last_good_qbit_torrents()
    assert res.status_code == 200
    assert [m["poster_url"] for m in res.json()["movies"]] == ["/api/media/preview/img/dune.jpg?size=w342"]
