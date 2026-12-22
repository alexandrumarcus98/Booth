"""HTTP-level upstream client resilience tests using respx."""

from __future__ import annotations

import httpx
import pytest
import respx

from backend.app.config import settings
from backend.app.services import arr_client as arr_mod
from backend.app.services import http_clients
from backend.app.services import prowlarr as prowlarr_mod
from backend.app.services import qbittorrent as qb_mod
from backend.app.services import tmdb as tmdb_mod
from backend.app.services.watchdog import _inspect_indexer_health


@pytest.fixture(autouse=True)
async def _reset_http_clients():
    await http_clients.close_http_clients()
    tmdb_mod.clear_tmdb_caches()
    yield
    await http_clients.close_http_clients()
    tmdb_mod.clear_tmdb_caches()


@pytest.mark.asyncio
async def test_prowlarr_respx_timeout_307_401_and_expired_indexer(monkeypatch):
    monkeypatch.setattr(settings, "PROWLARR_URL", "http://prowlarr.test:9696")
    monkeypatch.setattr(settings, "PROWLARR_API_KEY", "test-prowlarr-key")
    monkeypatch.setattr(settings, "SEARCH_DEADLINE_SECONDS", 2.0)

    # 1. Timeout on /api/v1/search -> graceful empty result + marked failed
    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://prowlarr.test:9696/api/v1/indexer").mock(
            return_value=httpx.Response(200, json=[{"id": 1, "name": "SlowIdx", "enable": True, "categories": []}])
        )
        mock.get("http://prowlarr.test:9696/api/v1/search").mock(side_effect=httpx.ReadTimeout("timed out"))

        meta: dict = {}
        tok = prowlarr_mod._search_meta_var.set(meta)
        try:
            results = await prowlarr_mod.prowlarr_client.search("dune")
        finally:
            prowlarr_mod._search_meta_var.reset(tok)
        assert results == []
        assert "SlowIdx" in meta.get("timed_out_indexers", [])

    # 2. HTTP 307 redirect to a URL base path (redirects are disabled by SSRF policy)
    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://prowlarr.test:9696/api/v1/indexer").mock(
            return_value=httpx.Response(200, json=[{"id": 1, "name": "BasePathIdx", "enable": True, "categories": []}])
        )
        mock.get("http://prowlarr.test:9696/api/v1/search").mock(
            return_value=httpx.Response(307, headers={"Location": "/prowlarr/api/v1/search"})
        )

        results = await prowlarr_mod.prowlarr_client.search("dune")
        assert results == []

    # 3. HTTP 401/403 -> empty search + health reports unreachable
    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://prowlarr.test:9696/api/v1/indexer").mock(return_value=httpx.Response(401, text="Unauthorized"))
        mock.get("http://prowlarr.test:9696/api/v1/indexerstatus").mock(return_value=httpx.Response(401))
        mock.get("http://prowlarr.test:9696/api/v1/health").mock(return_value=httpx.Response(403))
        mock.get("http://prowlarr.test:9696/api/v1/search").mock(return_value=httpx.Response(403))

        assert await prowlarr_mod.prowlarr_client.search("dune") == []
        health = await prowlarr_mod.prowlarr_client.get_health_and_indexer_status()
        assert health["reachable"] is False

    # 4. Indexer search returns empty [] because its site login/cookie expired -> triage flags auth_expired
    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://prowlarr.test:9696/api/v1/indexer").mock(
            return_value=httpx.Response(
                200,
                json=[{"id": 7, "name": "PrivateCookieIdx", "enable": True, "categories": [{"id": 2000}]}],
            )
        )
        mock.get("http://prowlarr.test:9696/api/v1/search").mock(return_value=httpx.Response(200, json=[]))
        mock.get("http://prowlarr.test:9696/api/v1/indexerstatus").mock(
            return_value=httpx.Response(
                200,
                json=[{"indexerId": 7, "disabledTill": "2099-01-01T00:00:00Z"}],
            )
        )
        mock.get("http://prowlarr.test:9696/api/v1/health").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "source": "IndexerStatusCheck",
                        "type": "warning",
                        "message": "PrivateCookieIdx: HTTP 401 unauthorized - login cookie expired",
                    }
                ],
            )
        )

        search_hits = await prowlarr_mod.prowlarr_client.search("dune")
        assert search_hits == []
        health_payload = await prowlarr_mod.prowlarr_client.get_health_and_indexer_status()
        assert health_payload["reachable"] is True
        issues = _inspect_indexer_health(health_payload, vault_unlocked=False)
        assert any(issue["kind"] == "auth_expired" for issue in issues)


@pytest.mark.asyncio
async def test_arr_client_respx_timeout_307_and_401(monkeypatch):
    monkeypatch.setattr(settings, "RADARR_URL", "http://radarr.test:7878")
    monkeypatch.setattr(settings, "RADARR_API_KEY", "test-radarr-key")
    client = arr_mod.radarr_client

    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://radarr.test:7878/api/v3/movie").mock(side_effect=httpx.ReadTimeout("timeout"))
        mock.get("http://radarr.test:7878/api/v3/series").mock(side_effect=httpx.ReadTimeout("timeout"))
        ok, items = await client.fetch_library_titles_with_status()
        assert ok is False
        assert items == []

    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://radarr.test:7878/api/v3/movie").mock(
            return_value=httpx.Response(307, headers={"Location": "/radarr/api/v3/movie"})
        )
        ok, items = await client.fetch_library_titles_with_status()
        assert ok is False
        assert items == []

    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://radarr.test:7878/api/v3/movie").mock(return_value=httpx.Response(401, text="Unauthorized"))
        ok, items = await client.fetch_library_titles_with_status()
        assert ok is False
        assert items == []


@pytest.mark.asyncio
async def test_qbittorrent_respx_timeout_307_and_403(monkeypatch):
    monkeypatch.setattr(settings, "QBITTORRENT_URL", "http://qb.test:8080")
    monkeypatch.setattr(settings, "QBITTORRENT_USERNAME", "admin")
    monkeypatch.setattr(settings, "QBITTORRENT_PASSWORD", "secret")
    qb = qb_mod.QBittorrentClient()

    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://qb.test:8080/api/v2/torrents/info").mock(side_effect=httpx.ReadTimeout("timeout"))
        assert await qb.get_torrent("abc123") is None

    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://qb.test:8080/api/v2/torrents/info").mock(
            return_value=httpx.Response(307, headers={"Location": "/qb/api/v2/torrents/info"})
        )
        assert await qb.get_torrent("abc123") is None

    with respx.mock(assert_all_called=False) as mock:
        login_route = mock.post("http://qb.test:8080/api/v2/auth/login").mock(return_value=httpx.Response(403))
        info_route = mock.get("http://qb.test:8080/api/v2/torrents/info").mock(return_value=httpx.Response(403))
        assert await qb.get_torrent("abc123") is None
        assert login_route.called
        assert info_route.call_count == 2


@pytest.mark.asyncio
async def test_tmdb_respx_timeout_307_and_401(monkeypatch):
    monkeypatch.setattr(settings, "TMDB_READ_ONLY_API_KEY", "test-tmdb-key")

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=httpx.ReadTimeout("timeout"))
        assert await tmdb_mod.lookup_media_preview("Dune 2021", category="movies") is None

    tmdb_mod.clear_tmdb_caches()
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://api.themoviedb.org/3/search/movie").mock(
            return_value=httpx.Response(307, headers={"Location": "/v3/search/movie"})
        )
        assert await tmdb_mod.lookup_media_preview("Dune 2021", category="movies") is None

    tmdb_mod.clear_tmdb_caches()
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://api.themoviedb.org/3/search/movie").mock(return_value=httpx.Response(401))
        assert await tmdb_mod.lookup_media_preview("Dune 2021", category="movies") is None


@pytest.mark.asyncio
async def test_arr_library_maps_tmdb_poster_to_same_origin_proxy(monkeypatch):
    monkeypatch.setattr(settings, "RADARR_URL", "http://radarr.test:7878")
    monkeypatch.setattr(settings, "RADARR_API_KEY", "test-radarr-key")
    movies = [
        {
            "id": 7,
            "title": "Scary Movie",
            "cleanTitle": "scarymovie",
            "year": 2000,
            "hasFile": True,
            "images": [
                {"coverType": "fanart", "remoteUrl": "https://image.tmdb.org/t/p/original/fan123.jpg"},
                {"coverType": "poster", "remoteUrl": "https://image.tmdb.org/t/p/original/abc_DEF-1.jpg"},
            ],
        },
        {
            "id": 8,
            "title": "Other",
            "images": [{"coverType": "poster", "remoteUrl": "https://evil.example/p.jpg"}],
        },
    ]
    with respx.mock(assert_all_called=False) as mock:
        mock.get("http://radarr.test:7878/api/v3/movie").mock(return_value=httpx.Response(200, json=movies))
        ok, items = await arr_mod.radarr_client.fetch_library_titles_with_status()
    assert ok is True
    assert items[0]["poster_url"] == "/api/media/preview/img/abc_DEF-1.jpg?size=w342"
    assert items[1]["poster_url"] is None


@pytest.mark.asyncio
async def test_sonarr_show_posters_resolved_via_tmdb_and_reused(monkeypatch):
    from backend.app.services import library_mirror as lm

    calls: list[str] = []

    async def fake_lookup(title: str, year: int | None = None):
        calls.append(title)
        return {"Severance": "sev123.jpg"}.get(title)

    monkeypatch.setattr(lm, "lookup_show_poster", fake_lookup)
    await lm.replace_service_library_items("sonarr", [])

    items = [
        {"id": 1, "title": "Severance", "year": 2022, "poster_url": None},
        {"id": 2, "title": "Unknown Show", "year": 2020, "poster_url": None},
        {"id": 3, "title": "Has One", "year": 2019, "poster_url": "/api/media/preview/img/x.jpg?size=w342"},
    ]
    await lm._fill_show_posters(items)
    assert items[0]["poster_url"] == "/api/media/preview/img/sev123.jpg?size=w342"
    assert items[1]["poster_url"] is None
    assert items[2]["poster_url"].endswith("x.jpg?size=w342")
    assert calls == ["Severance", "Unknown Show"]

    await lm.replace_service_library_items("sonarr", items)
    calls.clear()
    again = [{"id": 1, "title": "Severance", "year": 2022, "poster_url": None}]
    await lm._fill_show_posters(again)
    assert again[0]["poster_url"].endswith("sev123.jpg?size=w342")
    assert calls == []
    await lm.replace_service_library_items("sonarr", [])
