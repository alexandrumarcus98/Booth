import asyncio
import json

import httpx
import pytest
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, init_db
from backend.app.main import app
from backend.app.models import SearchLog
from backend.app.services.cache import _PROWLARR_CACHE, make_search_cache_key, search_cache
from backend.app.services.http_clients import close_http_clients
from backend.app.services.prowlarr import prowlarr_client


@pytest_asyncio.fixture(autouse=True)
async def _setup_stream_env(monkeypatch):
    await init_db()
    search_cache.clear()
    _PROWLARR_CACHE.clear()
    monkeypatch.setattr(prowlarr_client, "_indexer_cache", None)
    monkeypatch.setattr(prowlarr_client, "_disabled_cache", None)
    monkeypatch.setattr(settings, "PROWLARR_URL", "http://prowlarr.test")
    monkeypatch.setattr(settings, "PROWLARR_API_KEY", "test-api-key")
    await close_http_clients()
    yield
    await close_http_clients()


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        evt_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                evt_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((evt_name, json.loads("\n".join(data_lines))))
    return events


@pytest.mark.asyncio
async def test_search_stream_event_order_dedup_headers_and_single_log(monkeypatch):
    monkeypatch.setattr(settings, "SEARCH_STREAM_DEADLINE_SECONDS", 0.35)
    monkeypatch.setattr(settings, "SEARCH_INDEXER_TIMEOUT_SECONDS", 2.0)

    indexers_payload = [
        {"id": 1, "name": "FastIndexer", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
        {"id": 2, "name": "MediumIndexer", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
        {"id": 3, "name": "SlowTimeoutIndexer", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
    ]

    async def _handle_search(request: httpx.Request) -> httpx.Response:
        idx_id = request.url.params.get("indexerIds")
        if idx_id == "1":
            await asyncio.sleep(0.01)
            return httpx.Response(
                200,
                json=[
                    {
                        "guid": "fast-1080",
                        "title": "Dune.Part.Two.2024.1080p.WEB-DL.x264",
                        "categories": [{"id": 2040, "name": "Movies/HD"}],
                        "indexer": "FastIndexer",
                        "size": 5_000_000_000,
                        "seeders": 90,
                        "leechers": 4,
                        "infoHash": "a" * 40,
                        "magnetUrl": "magnet:?xt=urn:btih:" + ("a" * 40),
                    },
                    {
                        "guid": "fast-720",
                        "title": "Dune.Part.Two.2024.720p.WEB-DL.x264",
                        "categories": [{"id": 2040, "name": "Movies/HD"}],
                        "indexer": "FastIndexer",
                        "size": 2_000_000_000,
                        "seeders": 30,
                        "leechers": 2,
                        "infoHash": "b" * 40,
                        "magnetUrl": "magnet:?xt=urn:btih:" + ("b" * 40),
                    },
                ],
            )
        if idx_id == "2":
            await asyncio.sleep(0.08)
            return httpx.Response(
                200,
                json=[
                    # Duplicate infoHash already emitted by FastIndexer -> must be deduplicated out
                    {
                        "guid": "med-dup",
                        "title": "Dune.Part.Two.2024.1080p.WEB-DL.x264",
                        "categories": [{"id": 2040, "name": "Movies/HD"}],
                        "indexer": "MediumIndexer",
                        "size": 5_000_000_000,
                        "seeders": 95,
                        "leechers": 3,
                        "infoHash": "a" * 40,
                        "magnetUrl": "magnet:?xt=urn:btih:" + ("a" * 40),
                    },
                    {
                        "guid": "med-4k",
                        "title": "Dune.Part.Two.2024.2160p.UHD.BluRay.x265",
                        "categories": [{"id": 2045, "name": "Movies/UHD"}],
                        "indexer": "MediumIndexer",
                        "size": 18_000_000_000,
                        "seeders": 120,
                        "leechers": 5,
                        "infoHash": "c" * 40,
                        "magnetUrl": "magnet:?xt=urn:btih:" + ("c" * 40),
                    },
                ],
            )
        await asyncio.sleep(2.0)
        return httpx.Response(200, json=[])

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as router:
        router.get("http://prowlarr.test/api/v1/indexer").mock(return_value=httpx.Response(200, json=indexers_payload))
        router.get("http://prowlarr.test/api/v1/indexerstatus").mock(return_value=httpx.Response(200, json=[]))
        router.get("http://prowlarr.test/api/v1/search").mock(side_effect=_handle_search)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            login = await client.post(
                "/api/auth/login",
                json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
            )
            assert login.status_code == 200

            res = await client.get("/api/search/stream?q=DuneStreamOrderTest&cat=Movies")
            assert res.status_code == 200
            assert "text/event-stream" in res.headers.get("content-type", "")
            assert res.headers.get("x-accel-buffering") == "no"
            assert "no-cache" in res.headers.get("cache-control", "")

            events = _parse_sse(res.text)
            names = [name for name, _ in events]
            assert names[0] == "local"
            assert names[-1] == "done"

            batches = [data for name, data in events if name == "batch"]
            assert [b["indexer"] for b in batches] == ["FastIndexer", "MediumIndexer"]
            assert set(r["guid"] for r in batches[0]["results"]) == {"fast-1080", "fast-720"}
            # Duplicate infoHash from MediumIndexer was stripped; only med-4k remains
            assert [r["guid"] for r in batches[1]["results"]] == ["med-4k"]

            done_payload = events[-1][1]
            assert "SlowTimeoutIndexer" in done_payload["timed_out_indexers"]
            assert done_payload["partial"] is True
            assert done_payload["total_found"] == 3
            assert set(done_payload["ranking"]) == {"fast-1080", "fast-720", "med-4k"}

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(SearchLog).where(SearchLog.query == "DuneStreamOrderTest"))).scalars().all()
        assert len(rows) == 1
        assert rows[0].result_count == 3
        assert "SlowTimeoutIndexer" in json.loads(rows[0].timed_out_indexers or "[]")


@pytest.mark.asyncio
async def test_search_stream_cancels_upstream_tasks_on_disconnect(monkeypatch):
    monkeypatch.setattr(settings, "SEARCH_STREAM_DEADLINE_SECONDS", 5.0)
    monkeypatch.setattr(settings, "SEARCH_INDEXER_TIMEOUT_SECONDS", 5.0)

    slow_cancelled = asyncio.Event()
    slow_started = asyncio.Event()
    disconnected = False

    async def _is_disconnected() -> bool:
        return disconnected

    async def _handle_search(request: httpx.Request) -> httpx.Response:
        idx_id = request.url.params.get("indexerIds")
        if idx_id == "1":
            return httpx.Response(200, json=[])
        slow_started.set()
        try:
            await asyncio.sleep(10.0)
        except asyncio.CancelledError:
            slow_cancelled.set()
            raise
        return httpx.Response(200, json=[])

    indexers_payload = [
        {"id": 1, "name": "QuickIndexer", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
        {"id": 2, "name": "HangingIndexer", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
    ]

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as router:
        router.get("http://prowlarr.test/api/v1/indexer").mock(return_value=httpx.Response(200, json=indexers_payload))
        router.get("http://prowlarr.test/api/v1/indexerstatus").mock(return_value=httpx.Response(200, json=[]))
        router.get("http://prowlarr.test/api/v1/search").mock(side_effect=_handle_search)

        async def _trigger_disconnect():
            await slow_started.wait()
            await asyncio.sleep(0.05)
            nonlocal disconnected
            disconnected = True

        trigger_task = asyncio.create_task(_trigger_disconnect())
        seen_summary = None
        async for msg in prowlarr_client.search_stream(
            query="DisconnectCancelTest",
            category="Movies",
            vault_unlocked=False,
            is_disconnected=_is_disconnected,
        ):
            if msg.get("kind") == "summary":
                seen_summary = msg
        await trigger_task

    assert seen_summary is not None
    assert seen_summary["cancelled"] is True
    assert slow_cancelled.is_set()


@pytest.mark.asyncio
async def test_search_stream_vault_stealth_for_locked_session(monkeypatch):
    monkeypatch.setattr(settings, "SEARCH_STREAM_DEADLINE_SECONDS", 1.0)

    indexers_payload = [
        {"id": 1, "name": "MoviesIdx", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
        {"id": 2, "name": "AdultOnlyIdx", "enable": True, "capabilities": {"categories": [{"id": 6000}]}},
    ]

    async def _handle_search(request: httpx.Request) -> httpx.Response:
        # Even if a general indexer accidentally returns an XXX row, locked session must strip it
        return httpx.Response(
            200,
            json=[
                {
                    "guid": "safe-movie-1",
                    "title": "Interstellar.2014.1080p.BluRay.x264",
                    "categories": [{"id": 2040, "name": "Movies/HD"}],
                    "indexer": "MoviesIdx",
                    "size": 8_000_000_000,
                    "seeders": 60,
                    "leechers": 2,
                    "infoHash": "1" * 40,
                    "magnetUrl": "magnet:?xt=urn:btih:" + ("1" * 40),
                },
                {
                    "guid": "leaked-xxx-1",
                    "title": "Secret.Adult.Scene.1080p.XXX.MP4",
                    "categories": [{"id": 6000, "name": "XXX/HD"}],
                    "indexer": "MoviesIdx",
                    "size": 2_000_000_000,
                    "seeders": 40,
                    "leechers": 1,
                    "infoHash": "2" * 40,
                    "magnetUrl": "magnet:?xt=urn:btih:" + ("2" * 40),
                },
            ],
        )

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as router:
        router.get("http://prowlarr.test/api/v1/indexer").mock(return_value=httpx.Response(200, json=indexers_payload))
        router.get("http://prowlarr.test/api/v1/indexerstatus").mock(return_value=httpx.Response(200, json=[]))
        router.get("http://prowlarr.test/api/v1/search").mock(side_effect=_handle_search)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unauthenticated -> 401
            unauth = await client.get("/api/search/stream?q=Interstellar&cat=All")
            assert unauth.status_code == 401

            login = await client.post(
                "/api/auth/login",
                json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
            )
            assert login.status_code == 200

            # Locked vault + Adult or xxx alias -> stealth 404
            locked_adult = await client.get("/api/search/stream?q=Interstellar&cat=Adult")
            assert locked_adult.status_code == 404
            locked_xxx = await client.get("/api/search/stream?q=Interstellar&cat=xxx")
            assert locked_xxx.status_code == 404

            # Locked vault + All category -> strips adult items from local, batch, and done
            res = await client.get("/api/search/stream?q=InterstellarVaultTest&cat=All")
            assert res.status_code == 200
            events = _parse_sse(res.text)
            for name, payload in events:
                if name in ("local", "batch"):
                    for row in payload.get("results", []):
                        assert row["guid"] != "leaked-xxx-1"
                        assert row.get("preview_token") is None
                if name == "done":
                    assert "leaked-xxx-1" not in payload.get("ranking", [])
                    assert "safe-movie-1" in payload.get("ranking", [])


@pytest.mark.asyncio
async def test_search_stream_fresh_cache_hit_skips_prowlarr():
    cached_row = {
        "guid": "cached-1",
        "title": "Inception.2010.2160p.UHD.BluRay.x265",
        "category": "Movies/UHD",
        "category_id": 2045,
        "indexer": "CachedTracker",
        "sources": ["CachedTracker"],
        "best_source": "CachedTracker",
        "size": 15_000_000_000,
        "size_formatted": "13.97 GB",
        "seeders": 110,
        "leechers": 3,
        "download_url": None,
        "magnet_url": "magnet:?xt=urn:btih:" + ("e" * 40),
        "info_hash": "e" * 40,
        "already_grabbed": False,
        "can_grab": True,
        "in_library": False,
        "quality_score": 92,
        "muuvies_score": 0.91,
        "badges": [],
        "ai_pick": True,
        "res": "4K 2160p",
    }
    cache_key = make_search_cache_key("InceptionCacheStream", "Movies", False, deep=False)
    search_cache.set(cache_key, ([cached_row], None))

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as router:
        search_route = router.get("http://prowlarr.test/api/v1/search").mock(return_value=httpx.Response(200, json=[]))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (
                await client.post(
                    "/api/auth/login",
                    json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
                )
            ).status_code == 200

            res = await client.get("/api/search/stream?q=InceptionCacheStream&cat=Movies&prefetch=true")
            assert res.status_code == 200
            events = _parse_sse(res.text)
            assert [name for name, _ in events] == ["local", "done"]
            assert events[0][1]["cached"] is True
            assert [r["guid"] for r in events[0][1]["results"]] == ["cached-1"]
            assert events[1][1]["ranking"] == ["cached-1"]
            assert search_route.call_count == 0
