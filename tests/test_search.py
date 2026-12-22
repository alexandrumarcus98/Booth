from datetime import UTC
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.config import settings
from backend.app.database import init_db
from backend.app.main import app


@pytest_asyncio.fixture(autouse=True)
async def setup_search_db():
    await init_db()


@pytest.mark.asyncio
async def test_search_filters_linkless_dmca_stub_torrents():
    mock_prowlarr_results = [
        {
            "guid": "linkless-stub-1",
            "title": "Dune.Part.Two.2024.2160p.REMUX-DMCA-STUB",
            "category": "Movies",
            "indexer": "1337x",
            "size": 75_000_000_000,
            "size_formatted": "69.85 GB",
            "seeders": 900,
            "leechers": 10,
            "download_url": None,
            "magnet_url": None,
            "info_hash": None,
            "is_adult": False,
        },
        {
            "guid": "valid-release-1",
            "title": "Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX.DV.Atmos-Framestor",
            "category": "Movies",
            "indexer": "PrivateMovies",
            "size": 82_000_000_000,
            "size_formatted": "76.37 GB",
            "seeders": 120,
            "leechers": 4,
            "download_url": "http://seedbox-tunnel:9696/prowlarr/1/download?apikey=x",
            "magnet_url": None,
            "info_hash": "DEADBEEF1234",
            "is_adult": False,
        },
        {
            "guid": "valid-magnet-2",
            "title": "Dune.Part.Two.2024.1080p.WEB-DL-NTb",
            "category": "Movies",
            "indexer": "Knaben",
            "size": 12_000_000_000,
            "size_formatted": "11.18 GB",
            "seeders": 45,
            "leechers": 2,
            "download_url": None,
            "magnet_url": "magnet:?xt=urn:btih:CAFEBABE5678",
            "info_hash": None,
            "is_adult": False,
        },
    ]

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={
                "username": settings.ADMIN_USERNAME,
                "password": settings.ADMIN_PASSWORD,
            },
        )
        assert login.status_code == 200

        with patch(
            "backend.app.services.prowlarr.prowlarr_client.search",
            new=AsyncMock(return_value=mock_prowlarr_results),
        ):
            res = await client.post(
                "/api/search",
                json={
                    "query": "DuneLinklessFilterTest",
                    "category": "Movies",
                    "ai_smart_search": False,
                },
            )
            assert res.status_code == 200
            data = res.json()
            guids = [r["guid"] for r in data["results"]]
            assert "linkless-stub-1" not in guids
            assert set(guids) == {"valid-release-1", "valid-magnet-2"}
            assert all(r["can_grab"] is True for r in data["results"])


@pytest.mark.asyncio
async def test_prowlarr_partial_results_and_4k_2160p_expansion(monkeypatch):
    from unittest.mock import MagicMock

    import httpx

    from backend.app.services.prowlarr import ProwlarrClient, expand_resolution_queries

    assert expand_resolution_queries("sumiko smile 4k") == [
        "sumiko smile 4k",
        "sumiko smile 2160p",
    ]
    assert expand_resolution_queries("sumiko smile 2160p") == [
        "sumiko smile 2160p",
        "sumiko smile 4K",
    ]

    client = ProwlarrClient()
    indexers_payload = [
        {
            "id": 3,
            "name": "1337x",
            "enable": True,
            "capabilities": {"categories": [{"id": 6000}]},
        },
        {
            "id": 9,
            "name": "Knaben",
            "enable": True,
            "capabilities": {"categories": [{"id": 6000}]},
        },
        {
            "id": 7,
            "name": "YTS",
            "enable": True,
            "capabilities": {"categories": [{"id": 2000}]},
        },
    ]

    async def fake_get(url, headers=None, params=None, timeout=None):
        if url.endswith("/api/v1/indexer"):
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = indexers_payload
            return resp

        idx_id = (params or {}).get("indexerIds")
        q = (params or {}).get("query")
        if idx_id == 3:
            raise httpx.ReadTimeout("1337x timed out")
        resp = MagicMock()
        resp.status_code = 200
        if idx_id == 9 and q == "sumiko smile 2160p":
            resp.json.return_value = [
                {
                    "guid": "knaben-1",
                    "title": "Sumiko.Smile.2160p.MP4",
                    "categories": [{"id": 6000, "name": "XXX"}],
                    "indexer": "Knaben",
                    "size": 8_000_000_000,
                    "seeders": 12,
                    "leechers": 1,
                    "infoHash": "AABBCC112233",
                    "magnetUrl": "magnet:?xt=urn:btih:AABBCC112233",
                }
            ]
        elif idx_id == 9 and q == "sumiko smile 4k":
            resp.json.return_value = []
        else:
            resp.json.return_value = []
        return resp

    mock_http = MagicMock()
    mock_http.get = AsyncMock(side_effect=fake_get)
    monkeypatch.setattr("backend.app.services.prowlarr.get_search_client", lambda: mock_http)

    # Vault locked must block Adult immediately
    assert await client.search("sumiko smile 4k", category="Adult", vault_unlocked=False) == []

    # Vault unlocked preserves partial results from Knaben even though 1337x timed out,
    # and skips YTS (Movies-only).
    results = await client.search("sumiko smile 4k", category="Adult", vault_unlocked=True)
    assert len(results) == 1
    assert results[0]["guid"] == "knaben-1"
    assert results[0]["indexer"] == "Knaben"
    assert results[0]["is_adult"] is True


@pytest.mark.asyncio
async def test_prowlarr_custom_category_adult_indexer_omits_category_filter(
    monkeypatch,
):
    from unittest.mock import MagicMock

    from backend.app.services.prowlarr import ProwlarrClient

    monkeypatch.setattr(settings, "ADULT_INDEXER_KEYWORDS", "customvault")
    client = ProwlarrClient()
    indexers_payload = [
        {
            "id": 12,
            "name": "CustomVault",
            "enable": True,
            "capabilities": {"categories": [{"id": 100001}]},
        },
    ]
    seen_params: list[dict] = []

    async def fake_get(url, headers=None, params=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 200
        if url.endswith("/api/v1/indexer"):
            resp.json.return_value = indexers_payload
            return resp
        if url.endswith("/api/v1/indexerstatus"):
            resp.json.return_value = []
            return resp
        seen_params.append(dict(params or {}))
        resp.json.return_value = []
        return resp

    mock_http = MagicMock()
    mock_http.get = AsyncMock(side_effect=fake_get)
    monkeypatch.setattr("backend.app.services.prowlarr.get_search_client", lambda: mock_http)

    await client.search("test release", category="Adult", vault_unlocked=True)
    assert seen_params
    assert all("categories" not in p for p in seen_params)
    assert all(p.get("indexerIds") == 12 for p in seen_params)

    # Non-adult indexer with empty capability buckets still retains requested categories
    client._indexer_cache = None
    indexers_payload = [
        {
            "id": 15,
            "name": "GenericMovies",
            "enable": True,
            "capabilities": {"categories": []},
        },
    ]
    seen_params.clear()
    await client.search("test movie", category="Movies", vault_unlocked=False)
    assert seen_params
    assert all(p.get("categories") == [2000] for p in seen_params)
    assert all(p.get("indexerIds") == 15 for p in seen_params)


@pytest.mark.asyncio
async def test_4k_query_heuristic_ranking_and_empty_cache_guard():
    from backend.app.ai_assistant import ai_assistant
    from backend.app.services.cache import search_cache

    search_cache.clear()
    _enriched, summary = ai_assistant.enrich_and_score_heuristically(
        query="sumiko smile 2160p",
        releases=[
            {
                "guid": "hd-high-seed",
                "title": "Sumiko.Smile.1080p.WEB-DL",
                "size": 2_000_000_000,
                "size_formatted": "1.86 GB",
                "seeders": 50,
                "indexer": "Knaben",
            },
            {
                "guid": "uhd-pick",
                "title": "Sumiko.Smile.2160p.MP4",
                "size": 8_000_000_000,
                "size_formatted": "7.45 GB",
                "seeders": 8,
                "indexer": "VaultGallery",
            },
        ],
        library_items=[],
    )
    assert summary is not None
    assert summary.recommended_guid == "uhd-pick"

    # Transient empty search result must not poison search_cache
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={
                "username": settings.ADMIN_USERNAME,
                "password": settings.ADMIN_PASSWORD,
            },
        )
        assert login.status_code == 200
        with patch(
            "backend.app.services.prowlarr.prowlarr_client.search",
            new=AsyncMock(return_value=[]),
        ):
            r = await client.post(
                "/api/search",
                json={
                    "query": "TransientEmptyQuery",
                    "category": "Movies",
                    "ai_smart_search": False,
                },
            )
            assert r.status_code == 200
            assert r.json()["results"] == []
            assert search_cache.get("TransientEmptyQuery|movies|v0") is None


@pytest.mark.asyncio
async def test_search_does_not_call_llm_and_ai_pick_curates_on_demand():
    from backend.app.ai_assistant import ai_assistant
    from backend.app.schemas import SmartRankingSummary
    from backend.app.services.cache import curator_cache, search_cache

    search_cache._cache.clear()
    curator_cache.clear()
    mock_releases = [
        {
            "guid": "rel-1",
            "title": "Dune.2021.2160p.WEB-DL.AAC.MP4",
            "category": "Movies",
            "indexer": "PrivateTracker",
            "size": 19_000_000_000,
            "size_formatted": "17.69 GB",
            "seeders": 95,
            "leechers": 2,
            "download_url": "https://private-tracker.example/dl/dune",
            "magnet_url": None,
            "info_hash": "a" * 40,
        }
    ]
    fake_summary = SmartRankingSummary(
        ai_active=True,
        query_intent="On-demand pick",
        recommended_guid="rel-1",
        recommended_title="Dune.2021.2160p.WEB-DL.AAC.MP4",
        recommendation_reason="Selected on demand via AI Pick.",
        model_used="Gemini Test",
    )
    mock_curate = AsyncMock(return_value=(fake_summary, {"rel-1": "Selected on demand"}, False))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/auth/login",
            json={
                "username": settings.ADMIN_USERNAME,
                "password": settings.ADMIN_PASSWORD,
            },
        )
        with (
            patch(
                "backend.app.services.prowlarr.prowlarr_client.search",
                new=AsyncMock(return_value=mock_releases),
            ),
            patch.object(ai_assistant, "curate_top_candidates", mock_curate),
        ):
            search_res = await client.get("/api/search?q=DuneOnDemandTest&category=Movies")
            assert search_res.status_code == 200
            assert mock_curate.await_count == 0
            candidates = search_res.json()["results"]
            assert len(candidates) == 1

            pick_res = await client.post(
                "/api/search/ai-pick",
                json={
                    "query": "DuneOnDemandTest",
                    "category": "Movies",
                    "candidates": candidates,
                },
            )
            assert pick_res.status_code == 200
            assert mock_curate.await_count == 1
            body = pick_res.json()
            assert body["ai_ranking"]["recommended_guid"] == "rel-1"
            assert body["ai_ranking"]["ai_active"] is True


@pytest.mark.asyncio
async def test_format_filter_and_adult_indexer_discovery(monkeypatch):
    from backend.app.services.cache import _PROWLARR_CACHE, search_cache
    from backend.app.services.prowlarr import ProwlarrClient, expand_resolution_queries
    from backend.app.services.search_scoring import expand_deep_queries

    assert expand_resolution_queries("Pamela Anderson", format_filter="2160p") == [
        "Pamela Anderson 2160p",
        "Pamela Anderson 4K",
        "Pamela Anderson",
    ]
    assert expand_resolution_queries("Pamela Anderson", format_filter="480p") == [
        "Pamela Anderson 480p",
        "Pamela Anderson SD",
        "Pamela Anderson",
    ]
    deep_adult = expand_deep_queries("Pamela Anderson", category="Adult")
    assert any("2160p" in q for q in deep_adult)

    # Adult-named indexer missing explicit 6000 capability is still queried for Adult, never for Movies
    monkeypatch.setattr(settings, "ADULT_INDEXER_KEYWORDS", "adultvault")
    p_client = ProwlarrClient()
    p_client._indexer_cache = (
        1e12,
        [
            (1, "MovieTracker", {2000}),
            (2, "AdultVaultTracker", {8000}),
        ],
    )
    assert await p_client._get_enabled_indexer_ids([6000]) == [2]
    assert await p_client._get_enabled_indexer_ids([2000]) == [1]

    search_cache.clear()
    _PROWLARR_CACHE.clear()
    adult_releases = [
        {
            "guid": "ad-4k",
            "title": "Pamela.Anderson.1995.2160p.WEB-DL.MP4",
            "category": "XXX/UHD",
            "category_id": 6000,
            "indexer": "MockAdult",
            "size": 5_000_000_000,
            "size_formatted": "4.66 GB",
            "seeders": 32,
            "leechers": 2,
            "magnet_url": "magnet:?xt=urn:btih:" + ("1" * 40),
            "info_hash": "1" * 40,
            "is_adult": True,
        },
        {
            "guid": "ad-1080",
            "title": "Pamela.Anderson.1995.1080p.MP4",
            "category": "XXX/HD",
            "category_id": 6000,
            "indexer": "MockAdult",
            "size": 2_000_000_000,
            "size_formatted": "1.86 GB",
            "seeders": 40,
            "leechers": 1,
            "magnet_url": "magnet:?xt=urn:btih:" + ("2" * 40),
            "info_hash": "2" * 40,
            "is_adult": True,
        },
        {
            "guid": "ad-480",
            "title": "Pamela.Anderson.1995.480p.DVDRip.MP4",
            "category": "XXX/SD",
            "category_id": 6000,
            "indexer": "MockAdult",
            "size": 700_000_000,
            "size_formatted": "667.6 MB",
            "seeders": 18,
            "leechers": 0,
            "magnet_url": "magnet:?xt=urn:btih:" + ("3" * 40),
            "info_hash": "3" * 40,
            "is_adult": True,
        },
    ]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (
            await client.post(
                "/api/auth/login",
                json={
                    "username": settings.ADMIN_USERNAME,
                    "password": settings.ADMIN_PASSWORD,
                },
            )
        ).status_code == 200

        # Vault locked -> Adult returns 404 even with format_filter
        locked = await client.post(
            "/api/search",
            json={
                "query": "Pamela Anderson",
                "category": "Adult",
                "format_filter": "2160p",
            },
        )
        assert locked.status_code == 404

        assert (await client.post("/api/vault/unlock", json={"pin": settings.VAULT_PIN})).status_code == 200

        with patch(
            "backend.app.services.prowlarr.prowlarr_client.search",
            new=AsyncMock(return_value=adult_releases),
        ):
            res_4k = await client.post(
                "/api/search",
                json={
                    "query": "Pamela Anderson",
                    "category": "Adult",
                    "format_filter": "2160p",
                },
            )
            assert res_4k.status_code == 200
            body_4k = res_4k.json()
            assert body_4k["format_filter"] == "2160p"
            assert [r["guid"] for r in body_4k["results"]] == ["ad-4k"]
            assert body_4k["results"][0]["res"] == "4K 2160p"

            res_480 = await client.post(
                "/api/search",
                json={
                    "query": "Pamela Anderson",
                    "category": "Adult",
                    "format_filter": "480p",
                },
            )
            assert res_480.status_code == 200
            body_480 = res_480.json()
            assert [r["guid"] for r in body_480["results"]] == ["ad-480"]
            assert body_480["results"][0]["res"] == "480p"

            res_all = await client.post(
                "/api/search",
                json={
                    "query": "Pamela Anderson",
                    "category": "Adult",
                    "format_filter": "all",
                },
            )
            assert res_all.status_code == 200
            assert len(res_all.json()["results"]) == 3


def test_underscore_resolutions_tv_profiles_and_preview_indexer_adult_flag(monkeypatch):
    """Verify underscore resolution boundaries, TV size profile fallback, and preview-indexer adult marking."""
    from backend.app.ai_assistant import parse_release_attributes
    from backend.app.config import settings
    from backend.app.services import adult_preview as ap_svc
    from backend.app.services.prowlarr import prowlarr_client
    from backend.app.services.search_scoring import (
        _compute_wsm_components,
        matches_format_filter,
    )

    attrs = parse_release_attributes("Movie_720p_WEB-DL.MP4")
    assert attrs["resolution"] == "720p"
    assert matches_format_filter({"title": "Movie_720p_WEB-DL.MP4"}, "720p") is True
    assert parse_release_attributes("Shadow.2024.WEB-DL.x264")["resolution"] is None

    small_ep = {
        "title": "Show.S01E01.720p.WEB-DL.x264",
        "category": "TV/HD",
        "indexer": "MockTV",
        "size": int(1.8 * (1024**3)),
        "seeders": 25,
        "leechers": 2,
        "magnet_url": "magnet:?xt=urn:btih:" + ("a" * 40),
    }
    bloated_ep = {
        **small_ep,
        "size": int(8.0 * (1024**3)),
    }
    assert _compute_wsm_components(small_ep, 1.0, "TV Shows") > _compute_wsm_components(bloated_ep, 1.0, "TV Shows")

    monkeypatch.setattr(
        settings,
        "ADULT_PREVIEW_SOURCES_JSON",
        '{"StudioFeed":{"hosts":["studio-feed.example"],"parser":"gallery"}}',
    )
    ap_svc.clear_preview_caches()
    raw_row = [
        {
            "guid": "pv-1",
            "title": "Sample.Clip.2026.1080p.MP4",
            "indexer": "StudioFeed",
            "categories": [],
            "size": 1_000_000_000,
            "seeders": 10,
            "leechers": 0,
            "magnetUrl": "magnet:?xt=urn:btih:" + ("f" * 40),
            "infoHash": "f" * 40,
        }
    ]
    assert prowlarr_client._sanitize_items(raw_row, vault_unlocked=False) == []
    unlocked_rows = prowlarr_client._sanitize_items(raw_row, vault_unlocked=True)
    assert len(unlocked_rows) == 1
    assert unlocked_rows[0]["is_adult"] is True


@pytest.mark.asyncio
async def test_curator_shares_base_cache_key_across_format_filters():
    """Format switches share one base cache key; curator filters candidates in-memory and updates the base key."""
    from unittest.mock import AsyncMock, patch

    from httpx import ASGITransport, AsyncClient

    from backend.app.config import settings
    from backend.app.main import app
    from backend.app.schemas import SmartRankingSummary
    from backend.app.services.cache import _PROWLARR_CACHE, make_search_cache_key, search_cache

    search_cache.clear()
    _PROWLARR_CACHE.clear()
    movie_rows = [
        {
            "guid": "m-4k",
            "title": "Blade.Runner.2049.2160p.WEB-DL.x265",
            "category": "Movies",
            "category_id": 2000,
            "indexer": "MockMovies",
            "size": 12_000_000_000,
            "size_formatted": "11.18 GB",
            "seeders": 30,
            "leechers": 2,
            "magnet_url": "magnet:?xt=urn:btih:" + ("a" * 40),
            "info_hash": "a" * 40,
        },
        {
            "guid": "m-1080",
            "title": "Blade.Runner.2049.1080p.WEB-DL.x264",
            "category": "Movies",
            "category_id": 2000,
            "indexer": "MockMovies",
            "size": 5_000_000_000,
            "size_formatted": "4.66 GB",
            "seeders": 80,
            "leechers": 3,
            "magnet_url": "magnet:?xt=urn:btih:" + ("b" * 40),
            "info_hash": "b" * 40,
        },
    ]
    mock_prowlarr = AsyncMock(return_value=movie_rows)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (
            await client.post(
                "/api/auth/login",
                json={
                    "username": settings.ADMIN_USERNAME,
                    "password": settings.ADMIN_PASSWORD,
                },
            )
        ).status_code == 200

        with patch(
            "backend.app.services.prowlarr.prowlarr_client.search",
            new=mock_prowlarr,
        ):
            s_res = await client.post(
                "/api/search",
                json={
                    "query": "Blade Runner",
                    "category": "Movies",
                    "format_filter": "1080p",
                },
            )
            assert s_res.status_code == 200
            assert [r["guid"] for r in s_res.json()["results"]] == ["m-1080"]
            assert mock_prowlarr.await_count == 1
            assert "format_filter" not in mock_prowlarr.await_args.kwargs

            # Switching 1080p -> 2160p reuses the cached set without calling Prowlarr again
            s_res_4k = await client.post(
                "/api/search",
                json={
                    "query": "Blade Runner",
                    "category": "Movies",
                    "format_filter": "2160p",
                },
            )
            assert s_res_4k.status_code == 200
            assert [r["guid"] for r in s_res_4k.json()["results"]] == ["m-4k"]
            assert mock_prowlarr.await_count == 1

        from backend.app.ai_assistant import ai_assistant as ai_singleton

        curated = SmartRankingSummary(
            ai_active=True,
            recommended_guid="m-1080",
            recommended_title="Blade.Runner.2049.1080p.WEB-DL.x264",
            recommendation_reason="Best 1080p stream",
            model_used="mock-ai",
        )
        with patch.object(
            ai_singleton,
            "curate_top_candidates",
            new=AsyncMock(return_value=(curated, {"m-1080": "Top pick"}, False)),
        ):
            c_res = await client.post(
                "/api/search/curator",
                json={
                    "query": "Blade Runner",
                    "category": "Movies",
                    "format_filter": "1080p",
                },
            )
            assert c_res.status_code == 200
            assert c_res.json()["ai_ranking"]["recommended_guid"] == "m-1080"

        base_key = make_search_cache_key("Blade Runner", "Movies", False)
        updated = search_cache.get(base_key)
        assert updated is not None
        assert updated[1].recommended_guid == "m-1080"


@pytest.mark.asyncio
async def test_explicit_expand_format_caches_separately_and_respects_vault():
    """Explicit expand_format=True queries upstream with format_filter under its own cache key and obeys vault lock."""
    from backend.app.services.cache import _PROWLARR_CACHE, make_search_cache_key, search_cache

    search_cache.clear()
    _PROWLARR_CACHE.clear()

    base_rows = [
        {
            "guid": "opp-1080",
            "title": "Oppenheimer.2023.1080p.WEB-DL.x264",
            "category": "Movies/HD",
            "category_id": 2040,
            "indexer": "MockMovies",
            "size": 4_500_000_000,
            "size_formatted": "4.19 GB",
            "seeders": 90,
            "leechers": 4,
            "magnet_url": "magnet:?xt=urn:btih:" + ("c" * 40),
            "info_hash": "c" * 40,
        }
    ]
    expanded_4k_rows = [
        {
            "guid": "opp-4k",
            "title": "Oppenheimer.2023.2160p.UHD.BluRay.x265",
            "category": "Movies/UHD",
            "category_id": 2045,
            "indexer": "MockMovies",
            "size": 18_000_000_000,
            "size_formatted": "16.76 GB",
            "seeders": 65,
            "leechers": 2,
            "magnet_url": "magnet:?xt=urn:btih:" + ("d" * 40),
            "info_hash": "d" * 40,
        }
    ]

    async def fake_search(**kwargs):
        if kwargs.get("format_filter") == "2160p":
            return expanded_4k_rows
        return base_rows

    mock_prowlarr = AsyncMock(side_effect=fake_search)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (
            await client.post(
                "/api/auth/login",
                json={
                    "username": settings.ADMIN_USERNAME,
                    "password": settings.ADMIN_PASSWORD,
                },
            )
        ).status_code == 200

        with patch("backend.app.services.prowlarr.prowlarr_client.search", new=mock_prowlarr):
            # 1. Default full-set fetch (page_size=500) does not pass format_filter upstream
            r1 = await client.post(
                "/api/search",
                json={"query": "Oppenheimer", "category": "All", "format_filter": "all", "page_size": 500},
            )
            assert r1.status_code == 200
            assert r1.json()["results"][0]["category_id"] == 2040
            assert mock_prowlarr.await_count == 1
            assert "format_filter" not in mock_prowlarr.await_args.kwargs

            # 2. Explicit "Find more 4K" triggers upstream expansion and caches under _expand:2160p
            r2 = await client.post(
                "/api/search",
                json={
                    "query": "Oppenheimer",
                    "category": "All",
                    "format_filter": "2160p",
                    "expand_format": True,
                    "page_size": 500,
                },
            )
            assert r2.status_code == 200
            assert [r["guid"] for r in r2.json()["results"]] == ["opp-4k"]
            assert mock_prowlarr.await_count == 2
            assert mock_prowlarr.await_args.kwargs.get("format_filter") == "2160p"
            assert (
                search_cache.get(make_search_cache_key("Oppenheimer", "All", False, expand_format="2160p")) is not None
            )

            # 3. Repeat explicit expansion hits expansion cache (no 3rd upstream call)
            r3 = await client.post(
                "/api/search",
                json={
                    "query": "Oppenheimer",
                    "category": "All",
                    "format_filter": "2160p",
                    "expand_format": True,
                    "page_size": 500,
                },
            )
            assert r3.status_code == 200
            assert [r["guid"] for r in r3.json()["results"]] == ["opp-4k"]
            assert mock_prowlarr.await_count == 2

            # 4. Vault locked: format_filter="vr" + expand_format=True is downgraded to "all" (never expands VR)
            r_vr = await client.post(
                "/api/search",
                json={
                    "query": "Oppenheimer",
                    "category": "All",
                    "format_filter": "vr",
                    "expand_format": True,
                    "page_size": 500,
                },
            )
            assert r_vr.status_code == 200
            assert r_vr.json()["format_filter"] == "all"
            assert mock_prowlarr.await_count == 2

            # 5. Vault locked: Adult category still returns stealth 404 even with expand_format=True
            r_adult = await client.post(
                "/api/search",
                json={
                    "query": "Oppenheimer",
                    "category": "Adult",
                    "format_filter": "2160p",
                    "expand_format": True,
                },
            )
            assert r_adult.status_code == 404

            # 6. page_size=500 returns >100 rows without truncating at default limit=100
            many_rows = [
                {
                    "guid": f"many-{i}",
                    "title": f"Many.Movie.{2000 + (i % 25)}.1080p.WEB-DL-G{i}",
                    "category": "Movies/HD",
                    "category_id": 2040,
                    "indexer": "MockMovies",
                    "size": 4_000_000_000 + i * 10_000_000,
                    "size_formatted": "3.73 GB",
                    "seeders": 10 + i,
                    "leechers": 1,
                    "magnet_url": f"magnet:?xt=urn:btih:{i:040x}",
                    "info_hash": f"{i:040x}",
                }
                for i in range(150)
            ]
            with patch(
                "backend.app.services.prowlarr.prowlarr_client.search",
                new=AsyncMock(return_value=many_rows),
            ):
                r_many = await client.post(
                    "/api/search",
                    json={"query": "ManyMovieTest", "category": "All", "page_size": 500},
                )
                assert r_many.status_code == 200
                body_many = r_many.json()
                assert body_many["total_found"] == 150
                assert len(body_many["results"]) == 150


@pytest.mark.asyncio
async def test_prowlarr_deadline_returns_partial_results_and_skips_disabled(
    monkeypatch,
):
    import asyncio
    import json
    from datetime import datetime, timedelta
    from unittest.mock import MagicMock

    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import select

    from backend.app.config import settings
    from backend.app.database import AsyncSessionLocal
    from backend.app.main import app
    from backend.app.models import SearchLog
    from backend.app.services.cache import _PROWLARR_CACHE, search_cache
    from backend.app.services.prowlarr import prowlarr_client

    _PROWLARR_CACHE.clear()
    search_cache.clear()
    monkeypatch.setattr(prowlarr_client, "_indexer_cache", None)
    monkeypatch.setattr(prowlarr_client, "_disabled_cache", None)

    future_till = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
    queried_indexers = []

    async def _fake_get(url: str, **kwargs):
        if url.endswith("/api/v1/indexer"):
            return MagicMock(
                status_code=200,
                json=lambda: [
                    {
                        "id": 1,
                        "name": "FastIndexer",
                        "enable": True,
                        "capabilities": {"categories": [{"id": 2000}]},
                    },
                    {
                        "id": 2,
                        "name": "SlowIndexer",
                        "enable": True,
                        "capabilities": {"categories": [{"id": 2000}]},
                    },
                    {
                        "id": 3,
                        "name": "1337x",
                        "enable": True,
                        "capabilities": {"categories": [{"id": 2000}]},
                    },
                    {
                        "id": 4,
                        "name": "Disabled1337x",
                        "enable": True,
                        "capabilities": {"categories": [{"id": 2000}]},
                    },
                ],
            )
        if url.endswith("/api/v1/indexerstatus"):
            return MagicMock(
                status_code=200,
                json=lambda: [{"indexerId": 4, "disabledTill": future_till}],
            )
        params = kwargs.get("params") or {}
        idx_id = params.get("indexerIds")
        queried_indexers.append(idx_id)
        if idx_id == 2:
            await asyncio.sleep(1.5)
            return MagicMock(status_code=200, json=lambda: [])
        return MagicMock(
            status_code=200,
            json=lambda: [
                {
                    "guid": f"fast-{idx_id}",
                    "title": "Dune.Part.Two.2024.1080p.WEB-DL.x264",
                    "size": 5_000_000_000,
                    "seeders": 120,
                    "leechers": 5,
                    "indexer": "FastIndexer",
                    "categories": [{"id": 2000, "name": "Movies"}],
                    "downloadUrl": "https://example.invalid/fast.torrent",
                }
            ],
        )

    fake_client = MagicMock()
    fake_client.get = _fake_get
    monkeypatch.setattr("backend.app.services.prowlarr.get_search_client", lambda: fake_client)
    monkeypatch.setattr(settings, "SEARCH_DEADLINE_SECONDS", 0.15)
    monkeypatch.setattr(settings, "SEARCH_INDEXER_TIMEOUT_SECONDS", 2.0)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={
                "username": settings.ADMIN_USERNAME,
                "password": settings.ADMIN_PASSWORD,
            },
        )
        assert login.status_code == 200

        res = await client.post(
            "/api/search",
            json={
                "query": "Dune Deadline Test",
                "category": "Movies",
                "ai_smart_search": False,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["total_results"] == 1
        assert body["partial"] is True
        assert body["slow_indexers"] == ["SlowIndexer"]
        assert body["skipped_indexers"] == ["1337x"]
        assert body["duration_ms"] is not None
        assert body["duration_ms"] < 1000
        # Disabled indexer (4) and known-slow indexer in non-deep mode (3) were not queried
        assert 4 not in queried_indexers
        assert 3 not in queried_indexers
        # Partial results from a timed-out search must not pollute _PROWLARR_CACHE
        assert _PROWLARR_CACHE.get(("dune deadline test", "movies", False)) is None

        # Locked vault session must never expose adult slow-indexer names in skipped_indexers
        monkeypatch.setattr(
            prowlarr_client,
            "_indexer_cache",
            (
                1e12,
                [
                    (1, "FastIndexer", {2000}),
                    (5, "XXXClub", set()),
                ],
            ),
        )
        res_locked = await client.post(
            "/api/search",
            json={
                "query": "Dune Vault Meta Test",
                "category": "All",
                "ai_smart_search": False,
            },
        )
        assert res_locked.status_code == 200
        assert "XXXClub" not in res_locked.json()["skipped_indexers"]

    async with AsyncSessionLocal() as session:
        row = (
            (
                await session.execute(
                    select(SearchLog).where(SearchLog.query == "Dune Deadline Test").order_by(SearchLog.id.desc())
                )
            )
            .scalars()
            .first()
        )
        assert row is not None
        assert row.duration_ms is not None
        assert "SlowIndexer" in json.loads(row.timed_out_indexers)
        timings = json.loads(row.indexer_timings)
        assert "FastIndexer" in timings


def _item_kwargs(title: str) -> dict:
    return {
        "guid": "g1",
        "title": title,
        "category": "TV Shows",
        "indexer": "idx",
        "size": 1,
        "size_formatted": "1 B",
        "seeders": 1,
        "leechers": 0,
    }


def test_search_result_item_exposes_parsed_release_fields():
    from backend.app.schemas import SearchResultItem

    ep = SearchResultItem(**_item_kwargs("Severance.S02E03.1080p.WEB-DL"))
    assert (ep.season, ep.episode, ep.resolution, ep.is_pack) == (2, 3, "1080p", False)
    assert ep.show_key == "severance"

    movie = SearchResultItem(**_item_kwargs("Dune.2021.BluRay"))
    assert movie.season is None and movie.resolution is None
    assert movie.subtitle_langs == []


@pytest.mark.asyncio
async def test_search_api_returns_season_and_resolution():
    rows = [
        {
            "guid": "sev-1",
            "title": "Severance.S02E03.1080p.WEB-DL",
            "category": "TV Shows",
            "indexer": "EZTV",
            "size": 2_000_000_000,
            "size_formatted": "1.86 GB",
            "seeders": 30,
            "leechers": 1,
            "download_url": None,
            "magnet_url": "magnet:?xt=urn:btih:ABCDEF0123456789",
            "info_hash": None,
            "is_adult": False,
        }
    ]
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        with patch(
            "backend.app.services.prowlarr.prowlarr_client.search",
            new=AsyncMock(return_value=rows),
        ):
            res = await client.post(
                "/api/search",
                json={"query": "SeveranceParsedFieldsTest", "category": "TV Shows", "ai_smart_search": False},
            )
    assert res.status_code == 200
    item = res.json()["results"][0]
    assert item["season"] == 2 and item["episode"] == 3
    assert item["resolution"] == "1080p"


@pytest.mark.asyncio
async def test_search_api_returns_series_groups_for_tv():
    def row(guid: str, title: str) -> dict:
        return {
            "guid": guid,
            "title": title,
            "category": "TV Shows",
            "indexer": "EZTV",
            "size": 2_000_000_000,
            "size_formatted": "1.86 GB",
            "seeders": 30,
            "leechers": 1,
            "download_url": None,
            "magnet_url": f"magnet:?xt=urn:btih:{guid.upper()}ABCDEF0123456789",
            "info_hash": None,
            "is_adult": False,
        }

    rows = [
        row("w1", "The.Witcher.S01.COMPLETE.1080p.WEB-DL"),
        row("w2", "The.Witcher.S02E01.1080p.WEB-DL"),
        row("m1", "The.Witcher.Movie.2021.1080p"),
    ]
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        with patch(
            "backend.app.services.prowlarr.prowlarr_client.search",
            new=AsyncMock(return_value=rows),
        ):
            res = await client.post(
                "/api/search",
                json={"query": "WitcherSeriesGroupTest", "category": "TV Shows", "ai_smart_search": False},
            )
    assert res.status_code == 200
    data = res.json()
    assert len(data["results"]) == 3  # flat list unchanged
    groups = data["series_groups"]
    assert len(groups) == 1 and groups[0]["show_key"] == "the witcher"
    assert [s["season"] for s in groups[0]["seasons"]] == [1, 2]
    assert [i["guid"] for i in groups[0]["seasons"][0]["packs"]] == ["w1"]
