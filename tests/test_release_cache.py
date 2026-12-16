"""Persistent SQLite + FTS5 trigram release_cache tests (including vault isolation and SSE refresh)."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import httpx
import pytest
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, engine, init_db
from backend.app.main import app
from backend.app.models import ReleaseCache, utcnow
from backend.app.services.cache import _PROWLARR_CACHE, make_search_cache_key, search_cache
from backend.app.services.http_clients import close_http_clients
from backend.app.services.prowlarr import prowlarr_client
from backend.app.services.release_cache import (
    prune_release_cache,
    query_release_cache,
    seed_search_cache_from_release_cache,
    upsert_releases,
)


@pytest_asyncio.fixture(autouse=True)
async def _setup_release_cache_env(monkeypatch):
    await init_db()
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM release_cache"))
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


def _sample_release(
    *,
    guid: str,
    title: str,
    category: str = "Movies/HD",
    category_id: int = 2040,
    seeders: int = 40,
    is_adult: bool = False,
    info_hash: str | None = None,
    preview_token: str | None = None,
) -> dict:
    ih = info_hash or (uuid.uuid4().hex + "00000000")
    row = {
        "guid": guid,
        "title": title,
        "category": category,
        "category_id": category_id,
        "indexer": "MockIndexer",
        "sources": ["MockIndexer"],
        "best_source": "MockIndexer",
        "size": 4_500_000_000,
        "size_formatted": "4.19 GB",
        "seeders": seeders,
        "leechers": 3,
        "download_url": None,
        "magnet_url": f"magnet:?xt=urn:btih:{ih}",
        "info_hash": ih,
        "already_grabbed": False,
        "can_grab": True,
        "in_library": False,
        "quality_score": 80,
        "muuvies_score": 0.82,
        "badges": [],
        "ai_pick": False,
        "is_adult": is_adult,
    }
    if preview_token:
        row["preview_token"] = preview_token
    return row


@pytest.mark.asyncio
async def test_upsert_preserves_first_seen_strips_transient_and_updates_fts():
    t0 = utcnow() - timedelta(minutes=25)
    t1 = utcnow() - timedelta(minutes=5)

    inserted = await upsert_releases(
        [
            _sample_release(
                guid="rc-1",
                title="Blade.Runner.2049.2017.2160p.UHD.BluRay.x265",
                seeders=42,
                preview_token=f"tok-{uuid.uuid4().hex[:8]}",
            )
        ],
        query="Blade Runner",
        category="Movies",
        now=t0,
    )
    assert inserted == 1

    updated = await upsert_releases(
        [
            _sample_release(
                guid="rc-1",
                title="Blade.Runner.2049.2017.2160p.UHD.BluRay.x265",
                seeders=88,
            )
        ],
        query="Blade Runner 2049",
        category="Movies",
        now=t1,
    )
    assert updated == 1

    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(ReleaseCache).where(ReleaseCache.guid == "rc-1"))).scalar_one()
        assert row.seeders == 88
        assert row.last_query == "Blade Runner 2049"
        assert row.first_seen < row.last_seen
        stored_payload = json.loads(row.payload)
        assert "preview_token" not in stored_payload

    # FTS5 trigram matches partial substring ("runn" -> "blade runner 2049")
    hits = await query_release_cache("runn", category="Movies", vault_unlocked=False, now=utcnow())
    assert [h["guid"] for h in hits] == ["rc-1"]
    assert hits[0]["seeders"] == 88
    assert isinstance(hits[0]["cached_age_minutes"], int)
    assert 4 <= hits[0]["cached_age_minutes"] <= 6
    assert hits[0]["cached_seen_at"] is not None

    # Short 2-char query falls back to LIKE safely
    short_hits = await query_release_cache("bl", category="Movies", vault_unlocked=False, now=utcnow())
    assert [h["guid"] for h in short_hits] == ["rc-1"]


@pytest.mark.asyncio
async def test_query_release_cache_enforces_strict_vault_isolation_and_categories():
    now = utcnow()
    await upsert_releases(
        [
            _sample_release(
                guid="movie-1",
                title="Arrival.2016.1080p.BluRay.x264",
                category="Movies/HD",
                category_id=2040,
            ),
            _sample_release(
                guid="tv-1",
                title="Arrival.S01E01.1080p.WEB-DL.x264",
                category="TV/HD",
                category_id=5040,
            ),
            _sample_release(
                guid="adult-1",
                title="Arrival.Private.Scene.1080p.XXX.MP4",
                category="XXX/HD",
                category_id=6000,
                is_adult=True,
            ),
        ],
        query="Arrival",
        category="All",
        now=now - timedelta(minutes=10),
    )

    # Locked vault NEVER sees adult rows, regardless of category
    locked_all = await query_release_cache("Arrival", category="All", vault_unlocked=False, now=now)
    assert {h["guid"] for h in locked_all} == {"movie-1", "tv-1"}

    locked_adult = await query_release_cache("Arrival", category="Adult", vault_unlocked=False, now=now)
    assert locked_adult == []

    locked_movies = await query_release_cache("Arrival", category="Movies", vault_unlocked=False, now=now)
    assert [h["guid"] for h in locked_movies] == ["movie-1"]

    locked_tv = await query_release_cache("Arrival", category="TV", vault_unlocked=False, now=now)
    assert [h["guid"] for h in locked_tv] == ["tv-1"]

    # Unlocked vault can see adult rows in All and Adult, but Movies/TV still stay clean
    unlocked_adult = await query_release_cache("Arrival", category="Adult", vault_unlocked=True, now=now)
    assert [h["guid"] for h in unlocked_adult] == ["adult-1"]

    unlocked_all = await query_release_cache("Arrival", category="All", vault_unlocked=True, now=now)
    assert {h["guid"] for h in unlocked_all} == {"movie-1", "tv-1", "adult-1"}

    unlocked_movies = await query_release_cache("Arrival", category="Movies", vault_unlocked=True, now=now)
    assert [h["guid"] for h in unlocked_movies] == ["movie-1"]


@pytest.mark.asyncio
async def test_prune_release_cache_deletes_expired_and_enforces_row_cap():
    now = utcnow()
    await upsert_releases(
        [_sample_release(guid="expired-1", title="Expired.Movie.1999.1080p")],
        query="Expired",
        now=now - timedelta(days=35),
    )
    for idx in range(5):
        await upsert_releases(
            [_sample_release(guid=f"fresh-{idx}", title=f"Fresh.Movie.{idx}.2025.1080p")],
            query="Fresh",
            now=now - timedelta(hours=10 - idx),
        )

    deleted = await prune_release_cache(now=now, retention_days=30, max_rows=3)
    assert deleted == 3  # 1 expired + 2 oldest over cap

    async with AsyncSessionLocal() as db:
        remaining = (await db.execute(select(ReleaseCache.guid))).scalars().all()
    assert set(remaining) == {"fresh-2", "fresh-3", "fresh-4"}


@pytest.mark.asyncio
async def test_startup_seed_warms_search_cache_as_stale_and_excludes_adult():
    now = utcnow()
    await upsert_releases(
        [
            _sample_release(guid="seed-movie", title="Dune.Part.Two.2024.2160p.UHD", seeders=95),
            _sample_release(
                guid="seed-adult",
                title="Adult.Private.Clip.1080p.XXX",
                category="XXX/HD",
                category_id=6000,
                is_adult=True,
                seeders=120,
            ),
        ],
        query="Dune Seed Test",
        now=now - timedelta(minutes=8),
    )
    await upsert_releases(
        [
            _sample_release(
                guid="adult-only-q",
                title="Secret.Adult.Only.1080p.XXX",
                category="XXX/HD",
                category_id=6000,
                is_adult=True,
            )
        ],
        query="Secret Adult Query",
        now=now - timedelta(minutes=2),
    )

    seeded = await seed_search_cache_from_release_cache(now=now)
    assert seeded == 1

    key = make_search_cache_key("Dune Seed Test", "All", False, deep=False)
    cached_data, status = search_cache.get_swr(key)
    assert status == "hit_stale"
    assert cached_data is not None
    results, _summary = cached_data
    assert [r["guid"] for r in results] == ["seed-movie"]
    assert results[0]["cached_age_minutes"] == 8

    # Adult-only query was never seeded into locked search_cache
    adult_key = make_search_cache_key("Secret Adult Query", "All", False, deep=False)
    adult_data, adult_status = search_cache.get_swr(adult_key)
    assert adult_data is None
    assert adult_status == "miss"


@pytest.mark.asyncio
async def test_stream_emits_release_cache_in_local_and_refreshes_in_live_batch(monkeypatch):
    monkeypatch.setattr(settings, "SEARCH_STREAM_DEADLINE_SECONDS", 1.0)
    monkeypatch.setattr(settings, "SEARCH_INDEXER_TIMEOUT_SECONDS", 2.0)

    shared_ih = "f" * 40
    # Seed release_cache with a 12-minute-old movie + an adult row with the same keyword
    await upsert_releases(
        [
            _sample_release(
                guid="cached-interstellar",
                title="Interstellar.2014.2160p.UHD.BluRay.x265",
                seeders=35,
                info_hash=shared_ih,
            ),
            _sample_release(
                guid="cached-adult-interstellar",
                title="Interstellar.Parody.XXX.1080p.MP4",
                category="XXX/HD",
                category_id=6000,
                is_adult=True,
                seeders=50,
            ),
        ],
        query="Interstellar",
        category="All",
        now=utcnow() - timedelta(minutes=12),
    )

    indexers_payload = [
        {"id": 1, "name": "FastIndexer", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
    ]

    async def _handle_search(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                # Same infoHash as cached row, now with live seeders=140
                {
                    "guid": "cached-interstellar",
                    "title": "Interstellar.2014.2160p.UHD.BluRay.x265",
                    "categories": [{"id": 2045, "name": "Movies/UHD"}],
                    "indexer": "FastIndexer",
                    "size": 16_000_000_000,
                    "seeders": 140,
                    "leechers": 6,
                    "infoHash": shared_ih,
                    "magnetUrl": f"magnet:?xt=urn:btih:{shared_ih}",
                },
                # Brand new live release
                {
                    "guid": "live-new-1080",
                    "title": "Interstellar.2014.1080p.BluRay.x264",
                    "categories": [{"id": 2040, "name": "Movies/HD"}],
                    "indexer": "FastIndexer",
                    "size": 9_000_000_000,
                    "seeders": 75,
                    "leechers": 2,
                    "infoHash": "e" * 40,
                    "magnetUrl": "magnet:?xt=urn:btih:" + ("e" * 40),
                },
            ],
        )

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as router:
        router.get("http://prowlarr.test/api/v1/indexer").mock(return_value=httpx.Response(200, json=indexers_payload))
        router.get("http://prowlarr.test/api/v1/indexerstatus").mock(return_value=httpx.Response(200, json=[]))
        router.get("http://prowlarr.test/api/v1/search").mock(side_effect=_handle_search)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (
                await client.post(
                    "/api/auth/login",
                    json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
                )
            ).status_code == 200

            res = await client.get("/api/search/stream?q=Interstellar&cat=Movies")
            assert res.status_code == 200
            events = _parse_sse(res.text)

            local_evt = next(data for name, data in events if name == "local")
            local_guids = [r["guid"] for r in local_evt["results"]]
            assert local_guids == ["cached-interstellar"]
            assert local_evt["results"][0]["seeders"] == 35
            assert 11 <= local_evt["results"][0]["cached_age_minutes"] <= 13

            batches = [data for name, data in events if name == "batch"]
            assert len(batches) == 1
            batch_by_guid = {r["guid"]: r for r in batches[0]["results"]}
            # Live batch re-emits the previously cached release with fresh seeders & no cached_age_minutes
            assert set(batch_by_guid) == {"cached-interstellar", "live-new-1080"}
            assert batch_by_guid["cached-interstellar"]["seeders"] == 140
            assert batch_by_guid["cached-interstellar"].get("cached_age_minutes") is None

            # Locked session never sees adult row anywhere
            for name, payload in events:
                if name in ("local", "batch"):
                    assert all(r["guid"] != "cached-adult-interstellar" for r in payload.get("results", []))

    # Background upsert stored the brand-new release and updated seeders on the existing one
    async with AsyncSessionLocal() as db:
        rows = {
            r.guid: r
            for r in (
                await db.execute(
                    select(ReleaseCache).where(ReleaseCache.guid.in_(["cached-interstellar", "live-new-1080"]))
                )
            )
            .scalars()
            .all()
        }
    assert rows["cached-interstellar"].seeders == 140
    assert rows["live-new-1080"].seeders == 75


@pytest.mark.asyncio
async def test_post_search_upserts_live_results_into_release_cache():
    indexers_payload = [
        {"id": 1, "name": "PostIndexer", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
    ]

    async def _handle_search(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "guid": "post-upserted-1",
                    "title": "Oppenheimer.2023.2160p.UHD.BluRay.x265",
                    "categories": [{"id": 2045, "name": "Movies/UHD"}],
                    "indexer": "PostIndexer",
                    "size": 19_000_000_000,
                    "seeders": 85,
                    "leechers": 4,
                    "infoHash": "d" * 40,
                    "magnetUrl": "magnet:?xt=urn:btih:" + ("d" * 40),
                },
            ],
        )

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as router:
        router.get("http://prowlarr.test/api/v1/indexer").mock(return_value=httpx.Response(200, json=indexers_payload))
        router.get("http://prowlarr.test/api/v1/indexerstatus").mock(return_value=httpx.Response(200, json=[]))
        router.get("http://prowlarr.test/api/v1/search").mock(side_effect=_handle_search)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (
                await client.post(
                    "/api/auth/login",
                    json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
                )
            ).status_code == 200

            res = await client.post("/api/search", json={"query": "Oppenheimer", "category": "Movies"})
            assert res.status_code == 200
            data = res.json()
            assert [r["guid"] for r in data["results"]] == ["post-upserted-1"]

    hits = await query_release_cache("Oppenheimer", category="Movies", vault_unlocked=False)
    assert [h["guid"] for h in hits] == ["post-upserted-1"]
    assert hits[0]["seeders"] == 85


@pytest.mark.asyncio
async def test_stream_rechecks_vault_grant_before_emitting_local_event(monkeypatch):
    """If vault_exp lapses during the initial local gather, `local` must NOT emit adult cached rows."""
    import backend.app.routers.search as search_router

    await upsert_releases(
        [
            _sample_release(
                guid="exp-safe-1",
                title="ExpiringVaultTest.2024.1080p.BluRay.x264",
                category="Movies/HD",
                category_id=2040,
            ),
            _sample_release(
                guid="exp-adult-1",
                title="ExpiringVaultTest.Private.Scene.1080p.XXX.MP4",
                category="XXX/HD",
                category_id=6000,
                is_adult=True,
            ),
        ],
        query="ExpiringVaultTest",
        category="All",
        now=utcnow() - timedelta(minutes=5),
    )

    calls = {"n": 0}

    def _expiring_vault_check(_session) -> bool:
        calls["n"] += 1
        # First call (request entry) -> unlocked; subsequent calls (after local gather + batches) -> expired/locked
        return calls["n"] == 1

    monkeypatch.setattr(search_router, "check_vault_unlocked", _expiring_vault_check)
    monkeypatch.setattr(settings, "SEARCH_STREAM_DEADLINE_SECONDS", 0.5)

    with respx.mock(assert_all_mocked=False, assert_all_called=False) as router:
        router.get("http://prowlarr.test/api/v1/indexer").mock(return_value=httpx.Response(200, json=[]))
        router.get("http://prowlarr.test/api/v1/indexerstatus").mock(return_value=httpx.Response(200, json=[]))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (
                await client.post(
                    "/api/auth/login",
                    json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
                )
            ).status_code == 200

            res = await client.get("/api/search/stream?q=ExpiringVaultTest&cat=All")
            assert res.status_code == 200
            events = _parse_sse(res.text)
            local_evt = next(data for name, data in events if name == "local")
            assert local_evt["vault_active"] is True
            assert [r["guid"] for r in local_evt["results"]] == ["exp-safe-1"]


@pytest.mark.asyncio
async def test_vault_derived_library_fields_are_never_persisted_or_replayed():
    row = _sample_release(guid="lib-1", title="Studio.Public.Title.2024.1080p")
    row.update({"in_library": True, "library_item_id": "whisparr:9", "library_item_title": "Private Library Title"})
    await upsert_releases([row], query="Studio Public Title")
    hits = await query_release_cache("Studio Public Title", vault_unlocked=False)
    assert [h["guid"] for h in hits] == ["lib-1"]
    for key in ("in_library", "library_item_id", "library_item_title"):
        assert key not in hits[0]
    async with AsyncSessionLocal() as session:
        stored = (await session.execute(select(ReleaseCache).where(ReleaseCache.guid == "lib-1"))).scalar_one()
    assert "Private Library Title" not in stored.payload


@pytest.mark.asyncio
async def test_nested_models_round_trip_as_objects_not_strings():
    from backend.app.schemas import QualityBadge, SearchResultItem

    row = _sample_release(guid="badge-1", title="Badge.Movie.2024.2160p")
    row["badges"] = [QualityBadge(label="4K", color="green")]
    await upsert_releases([row], query="Badge Movie")
    hits = await query_release_cache("Badge Movie", vault_unlocked=False)
    assert hits[0]["badges"][0]["label"] == "4K"
    SearchResultItem(**hits[0])  # a later SSE "local" event must validate


@pytest.mark.asyncio
async def test_category_filter_pages_past_newer_rows_of_other_categories():
    now = utcnow()
    movies = [_sample_release(guid=f"mov-{i}", title=f"Paging.Test.Movie.{i}.1080p", seeders=10) for i in range(12)]
    await upsert_releases(movies, query="Paging Test", now=now - timedelta(days=1))
    show = _sample_release(
        guid="old-tv", title="Paging.Test.Show.S01E01.1080p", category="TV/HD", category_id=5040, seeders=5
    )
    await upsert_releases([show], query="Paging Test", now=now - timedelta(days=2))
    hits = await query_release_cache("Paging Test", category="TV", vault_unlocked=False, limit=1, now=now)
    assert [h["guid"] for h in hits] == ["old-tv"]


@pytest.mark.asyncio
async def test_startup_seed_keeps_games_out_of_all():
    now = utcnow()
    await upsert_releases(
        [
            _sample_release(guid="seed-film", title="Seeded.Cat.Film.2024.1080p"),
            _sample_release(guid="seed-game", title="Seeded.Cat.Game.Repack", category="PC/Games", category_id=4050),
        ],
        query="Seeded Cat",
        now=now - timedelta(minutes=5),
    )
    await seed_search_cache_from_release_cache(now=now)
    cached, _status = search_cache.get_swr(make_search_cache_key("Seeded Cat", "All", False, deep=False))
    assert cached is not None
    assert [r["guid"] for r in cached[0]] == ["seed-film"]


@pytest.mark.asyncio
async def test_query_qualifiers_are_enforced_on_cached_rows():
    rows = [
        _sample_release(guid="dune-4k", title="Dune.2021.2160p.UHD.BluRay"),
        _sample_release(guid="dune-hd", title="Dune.2021.1080p.BluRay"),
    ]
    await upsert_releases(rows, query="Dune")
    hits = await query_release_cache("Dune 2160p", vault_unlocked=False)
    assert [h["guid"] for h in hits] == ["dune-4k"]
    assert {h["guid"] for h in await query_release_cache("Dune", vault_unlocked=False)} == {"dune-4k", "dune-hd"}


@pytest.mark.asyncio
async def test_in_library_badge_is_never_persisted_or_replayed():
    from backend.app.schemas import QualityBadge

    row = _sample_release(guid="badge-lib", title="Public.Release.2024.1080p")
    row["badges"] = [QualityBadge(label="In Library", color="yellow"), QualityBadge(label="1080p", color="blue")]
    await upsert_releases([row], query="Public Release")
    async with AsyncSessionLocal() as session:
        stored = (await session.execute(select(ReleaseCache).where(ReleaseCache.guid == "badge-lib"))).scalar_one()
    assert "In Library" not in stored.payload
    # legacy row written before the fix: still stripped on replay
    legacy = json.loads(stored.payload)
    legacy["badges"].insert(0, {"label": "In Library", "color": "yellow"})
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE release_cache SET payload=:p WHERE guid='badge-lib'"), {"p": json.dumps(legacy)}
        )
    hits = await query_release_cache("Public Release", vault_unlocked=False)
    assert [b["label"] for b in hits[0]["badges"]] == ["1080p"]
