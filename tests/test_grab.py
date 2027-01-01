from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.config import settings
from backend.app.database import init_db
from backend.app.main import app


@pytest_asyncio.fixture(autouse=True)
async def setup_grab_db():
    await init_db()


@pytest.mark.asyncio
async def test_quick_grab_retries_once_and_returns_422_on_dead_torrent(monkeypatch):
    fake_client = MagicMock()
    monkeypatch.setattr("backend.app.services.qbittorrent.get_search_client", lambda: fake_client)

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

        # 1. Transient ReadTimeout on attempt 1 -> succeeds on retry attempt 2 with 18s/4s timeout
        bencoded = b"d8:announce3:url4:infod4:name4:teste4:teste"
        fake_client.get = AsyncMock(
            side_effect=[
                httpx.ReadTimeout("timeout 1"),
                MagicMock(status_code=200, content=bencoded, headers={}),
            ]
        )
        fake_client.post = AsyncMock(return_value=MagicMock(status_code=200, text="Ok."))

        ok_res = await client.post(
            "/api/grab/quick",
            json={
                "title": "Dune Part Two 2160p",
                "download_url": "http://seedbox-tunnel:9696/prowlarr/1/download?apikey=x",
                "category": "Movies",
                "indexer": "MockTracker",
                "size": 1000,
            },
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["success"] is True
        assert fake_client.get.await_count == 2
        t = fake_client.get.call_args.kwargs["timeout"]
        assert isinstance(t, httpx.Timeout) and t.read == 18.0 and t.connect == 4.0

        # 2. Both attempts fail with no magnet/infoHash -> HTTP 422 Unprocessable Entity (not 502)
        fake_client.get = AsyncMock(side_effect=[httpx.ReadTimeout("t1"), httpx.ReadTimeout("t2")])
        fake_client.post = AsyncMock()
        dead_res = await client.post(
            "/api/grab/quick",
            json={
                "title": "Dead Tracker Release",
                "download_url": "http://seedbox-tunnel:9696/prowlarr/99/download?apikey=x",
                "category": "Movies",
                "indexer": "DeadIndexer",
                "size": 1000,
            },
        )
        assert dead_res.status_code == 422
        assert "Prowlarr .torrent download failed" in dead_res.json()["detail"]
        assert fake_client.get.await_count == 2
        fake_client.post.assert_not_awaited()


def test_clean_release_title_and_lookup_candidates():
    from backend.app.services.arr_client import (
        _build_lookup_candidates,
        _clean_release_title,
    )

    clean_tv, yr_tv = _clean_release_title(
        "Dexter.Resurrection.S02E01.2160p.ATVP.WEB-DL.DV.HDR10+.DDP5.1.Atmos.H265.MP4-BTM"
    )
    assert clean_tv == "Dexter Resurrection"
    assert yr_tv is None

    clean_br, yr_br = _clean_release_title("Blade.Runner.2049.2017.2160p.BluRay.x265-TERMiNAL")
    assert clean_br == "Blade Runner 2049 2017"
    assert yr_br == 2017

    cands_br, _ = _build_lookup_candidates("Blade.Runner.2049.2017.2160p.BluRay.x265-TERMiNAL", is_sonarr=False)
    assert cands_br[:2] == ["Blade Runner 2049 2017", "Blade Runner 2049"]

    clean_sp, yr_sp = _clean_release_title("Spider-Man.No.Way.Home.2021.1080p.WEB-DL.DDP5.1.H264-CMRG")
    assert clean_sp == "Spider-Man No Way Home 2021"
    assert yr_sp == 2021


@pytest.mark.asyncio
async def test_arr_monitor_cleans_release_title_for_sonarr_and_radarr(monkeypatch):
    from backend.app.routers import grab as grab_router

    monkeypatch.setattr(grab_router.sonarr_client, "api_key", "test-sonarr-key")
    monkeypatch.setattr(grab_router.radarr_client, "api_key", "test-radarr-key")
    monkeypatch.setattr(settings, "PROWLARR_ARR_URL", "http://10.20.30.40:9696")

    fake_client = MagicMock()
    monkeypatch.setattr("backend.app.services.arr_client.get_search_client", lambda: fake_client)

    raw_tv = "Dexter.Resurrection.S02E01.2160p.ATVP.WEB-DL.DV.HDR10+.DDP5.1.Atmos.H265.MP4-BTM"
    raw_movie = "Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX.DV.HDR10+.TrueHD.Atmos-FraMeSToR"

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

        # 1. Sonarr: cleans release name for /series/lookup, keeps raw release title for /release/push
        fake_client.get = AsyncMock(
            return_value=MagicMock(
                status_code=200,
                json=lambda: [
                    {
                        "title": "Dexter: Resurrection",
                        "tvdbId": 456789,
                        "titleSlug": "dexter-resurrection",
                        "images": [],
                        "seasons": [],
                        "id": 0,
                    }
                ],
            )
        )
        fake_client.post = AsyncMock(return_value=MagicMock(status_code=201, text="{}"))

        tv_res = await client.post(
            "/api/grab/arr",
            json={
                "title": raw_tv,
                "category": "TV Shows",
                "indexer": "MockTV",
                "download_url": "http://seedbox-tunnel:9696/prowlarr/10/download?apikey=x",
                "size": 5000,
            },
        )
        assert tv_res.status_code == 200
        assert tv_res.json()["target"] == "sonarr"
        assert fake_client.get.call_args.kwargs["params"] == {"term": "Dexter Resurrection"}
        # First POST adds the series, second POST pushes the raw release title
        assert fake_client.post.call_args_list[0].args[0].endswith("/api/v3/series")
        assert fake_client.post.call_args_list[0].kwargs["json"]["title"] == "Dexter: Resurrection"
        assert fake_client.post.call_args_list[0].kwargs["json"]["addOptions"]["searchForMissingEpisodes"] is False
        assert fake_client.post.call_args_list[1].args[0].endswith("/api/v3/release/push")
        assert fake_client.post.call_args_list[1].kwargs["json"]["title"] == raw_tv
        assert (
            fake_client.post.call_args_list[1].kwargs["json"]["downloadUrl"]
            == "http://10.20.30.40:9696/prowlarr/10/download?apikey=x"
        )

        # 2. Radarr: if "Dune Part Two 2024" returns empty, falls back to "Dune Part Two" and matches year=2024
        fake_client.get = AsyncMock(
            side_effect=[
                MagicMock(status_code=200, json=lambda: []),
                MagicMock(
                    status_code=200,
                    json=lambda: [
                        {
                            "title": "Dune: Part Two (Fan Edit)",
                            "year": 2023,
                            "tmdbId": 1,
                            "titleSlug": "fan",
                            "id": 0,
                        },
                        {
                            "title": "Dune: Part Two",
                            "year": 2024,
                            "tmdbId": 693134,
                            "titleSlug": "dune-part-two-693134",
                            "id": 0,
                        },
                    ],
                ),
            ]
        )
        fake_client.post = AsyncMock(return_value=MagicMock(status_code=201, text="{}"))

        mv_res = await client.post(
            "/api/grab/arr",
            json={
                "title": raw_movie,
                "category": "Movies",
                "indexer": "MockMovies",
                "download_url": "http://seedbox-tunnel:9696/prowlarr/20/download?apikey=x",
                "size": 8000,
            },
        )
        assert mv_res.status_code == 200
        assert mv_res.json()["target"] == "radarr"
        assert fake_client.get.call_args_list[0].kwargs["params"] == {"term": "Dune Part Two 2024"}
        assert fake_client.get.call_args_list[1].kwargs["params"] == {"term": "Dune Part Two"}
        assert fake_client.post.call_args_list[0].kwargs["json"]["tmdbId"] == 693134
        assert fake_client.post.call_args_list[0].kwargs["json"]["addOptions"]["searchForMovie"] is False


@pytest.mark.asyncio
async def test_quick_grab_adult_uses_adult_manual_category_and_vault_stealth(
    monkeypatch,
):
    from backend.app.services import qbittorrent as qb_mod

    add_mock = AsyncMock(return_value=(True, None, 200))
    monkeypatch.setattr(qb_mod.qb_client, "add_torrent_with_status", add_mock)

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

        # Locked vault returns 404 stealth for adult grabs
        locked_res = await client.post(
            "/api/grab/quick",
            json={
                "title": "Adult.Release.2026.2160p",
                "category": "adult",
                "indexer": "PornoLab",
                "magnet_url": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
            },
        )
        assert locked_res.status_code == 404

        unlock = await client.post("/api/vault/unlock", json={"pin": settings.VAULT_PIN})
        assert unlock.status_code == 200

        unlocked_res = await client.post(
            "/api/grab/quick",
            json={
                "title": "Adult.Release.2026.2160p",
                "category": "adult",
                "indexer": "PornoLab",
                "magnet_url": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
            },
        )
        assert unlocked_res.status_code == 200
        assert add_mock.await_args.kwargs["category"] == "adult-manual"
        assert "adult-manual" in unlocked_res.json()["message"]

        # Verify /api/queue hides 'adult-manual' when Vault is locked and shows it when unlocked
        monkeypatch.setattr(
            qb_mod.qb_client,
            "get_queue",
            AsyncMock(
                return_value=[
                    {
                        "hash": "0" * 40,
                        "name": "Adult.Release.2026.2160p",
                        "category": "adult-manual",
                        "state": "downloading",
                        "progress": 0.5,
                        "size": 1000,
                    },
                    {
                        "hash": "1" * 40,
                        "name": "Normal.Movie.2026.1080p",
                        "category": "Movies",
                        "state": "downloading",
                        "progress": 0.5,
                        "size": 1000,
                    },
                ]
            ),
        )
        q_unlocked = await client.get("/api/queue")
        assert q_unlocked.status_code == 200
        assert len(q_unlocked.json()) == 2

        await client.post("/api/vault/lock")
        q_locked = await client.get("/api/queue")
        assert q_locked.status_code == 200
        assert [item["category"] for item in q_locked.json()] == ["Movies"]


@pytest.mark.asyncio
async def test_games_grab_goes_straight_to_qbittorrent_games_category_never_radarr(monkeypatch):
    from backend.app.services import qbittorrent as qb_mod

    add_mock = AsyncMock(return_value=(True, None, 200))
    monkeypatch.setattr(qb_mod.qb_client, "add_torrent_with_status", add_mock)
    payload = {
        "title": "Some.Game.Repack-GRP",
        "category": "PC/Games",
        "indexer": "MockGames",
        "magnet_url": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
    }
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login", json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD}
        )
        assert login.status_code == 200
        quick = await client.post("/api/grab/quick", json=payload)
        assert quick.status_code == 200
        assert add_mock.await_args.kwargs["category"] == "Games"
        # The arr path must refuse games rather than hand them to Radarr.
        arr = await client.post("/api/grab/arr", json={**payload, "target": "radarr"})
    assert arr.status_code == 400


def test_push_decision_reads_rejections_from_a_200_body():
    from backend.app.services.arr_client import _push_decision

    def resp(code, body):
        return MagicMock(status_code=code, json=lambda: body)

    # v3: HTTP 200 but rejected, with plain-string rejections
    ok, reason = _push_decision(
        resp(200, [{"approved": False, "rejected": True, "rejections": ["Existing file meets cutoff"]}])
    )
    assert ok is False and reason == "Existing file meets cutoff"
    # v5: rejections live under `decision`, as objects
    ok, reason = _push_decision(
        resp(200, [{"decision": {"approved": False, "rejections": [{"message": "Not monitored"}]}}])
    )
    assert ok is False and reason == "Not monitored"
    # Accepted, and temporarily rejected (delay profile: grabbed later)
    assert _push_decision(resp(200, [{"approved": True, "rejections": []}])) == (True, None)
    assert _push_decision(resp(200, [{"approved": False, "temporarilyRejected": True}])) == (True, None)
    # 400 "Unable to parse" validation error
    ok, reason = _push_decision(resp(400, [{"propertyName": "Title", "errorMessage": "Unable to parse"}]))
    assert ok is False and reason == "Unable to parse"
    # Body that is not JSON: trust the status code
    bad = MagicMock(status_code=200)
    bad.json.side_effect = ValueError("no json")
    assert _push_decision(bad) == (True, None)


@pytest.mark.asyncio
async def test_arr_grab_reports_rejected_push_instead_of_claiming_success(monkeypatch):
    from backend.app.routers import grab as grab_router

    monkeypatch.setattr(grab_router.sonarr_client, "api_key", "test-sonarr-key")
    monkeypatch.setattr(settings, "PROWLARR_ARR_URL", "http://10.20.30.40:9696")
    fake_client = MagicMock()
    monkeypatch.setattr("backend.app.services.arr_client.get_search_client", lambda: fake_client)

    in_library = [{"title": "Dexter: Resurrection", "tvdbId": 1, "id": 7, "monitored": False}]
    new_series = [{"title": "Dexter: Resurrection", "tvdbId": 1, "id": 0}]
    rejected = MagicMock(
        status_code=200,
        json=lambda: [{"approved": False, "rejections": ["Episode file already imported"]}],
    )
    payload = {
        "title": "Dexter.Resurrection.S02E08.1080p.WEB.H264-GRP",
        "category": "TV Shows",
        "indexer": "MockTV",
        "download_url": "http://seedbox-tunnel:9696/prowlarr/10/download?apikey=x",
        "size": 5000,
    }

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
        )
        assert login.status_code == 200

        # Already in the library (even unmonitored): push only, and a rejection is an error.
        fake_client.get = AsyncMock(return_value=MagicMock(status_code=200, json=lambda: in_library))
        fake_client.post = AsyncMock(return_value=rejected)
        res = await client.post("/api/grab/arr", json=payload)
        assert res.status_code == 502
        assert "Episode file already imported" in res.json()["detail"]
        assert len(fake_client.post.call_args_list) == 1
        assert fake_client.post.call_args_list[0].args[0].endswith("/api/v3/release/push")

        # New series: it is added, and the message says the release was not taken.
        fake_client.get = AsyncMock(return_value=MagicMock(status_code=200, json=lambda: new_series))
        fake_client.post = AsyncMock(side_effect=[MagicMock(status_code=201, text="{}"), rejected])
        res = await client.post("/api/grab/arr", json=payload)
        assert res.status_code == 200
        assert "did not take this release (Episode file already imported)" in res.json()["message"]


@pytest.mark.asyncio
async def test_quick_grab_tv_uses_shows_category(monkeypatch):
    from backend.app.services import qbittorrent as qb_mod

    add_mock = AsyncMock(return_value=(True, None, 200))
    monkeypatch.setattr(qb_mod.qb_client, "add_torrent_with_status", add_mock)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        res = await client.post(
            "/api/grab/quick",
            json={
                "title": "Sample.Show.S01E01.2160p.WEB-DL",
                "category": "TV Shows",
                "indexer": "MockTracker",
                "magnet_url": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
            },
        )
        assert res.status_code == 200
        assert add_mock.await_args.kwargs["category"] == "shows"
        assert "'shows'" in res.json()["message"]


def test_prowlarr_origin_picker_and_rewriter():
    from backend.app.services.arr_client import _pick_prowlarr_origin_from_indexers, _rewrite_url_origin

    indexers = [
        {"fields": [{"name": "baseUrl", "value": "http://other-host:8080/prowlarr/1/"}]},
        {"fields": [{"name": "baseUrl", "value": "http://10.20.30.40:15094/wrong/2/"}]},
        {"fields": [{"name": "baseUrl", "value": "http://10.20.30.40:15094/prowlarr/12/"}]},
        {"fields": [{"name": "baseUrl", "value": "http://10.20.30.40:15094/prowlarr/3/"}]},
        {"fields": [{"name": "baseUrl", "value": "http://10.99.0.1:15094/prowlarr/9/"}]},
        "malformed",
    ]
    assert (
        _pick_prowlarr_origin_from_indexers(indexers, "http://seedbox-tunnel:15094/prowlarr")
        == "http://10.20.30.40:15094"
    )
    assert _pick_prowlarr_origin_from_indexers([], "http://seedbox-tunnel:15094/prowlarr") is None
    assert (
        _rewrite_url_origin(
            "http://seedbox-tunnel:15094/prowlarr/12/download?apikey=abc&link=xyz#frag",
            "http://10.20.30.40:15094",
        )
        == "http://10.20.30.40:15094/prowlarr/12/download?apikey=abc&link=xyz#frag"
    )


@pytest.mark.asyncio
async def test_push_release_auto_discovers_prowlarr_origin_and_caches(monkeypatch):
    from backend.app.services.arr_client import ArrClient

    monkeypatch.setattr(settings, "PROWLARR_URL", "http://seedbox-tunnel:15094/prowlarr")
    monkeypatch.setattr(settings, "PROWLARR_ARR_URL", "")
    client_obj = ArrClient("Radarr", base_url="http://seedbox-tunnel:7878/radarr", api_key="test-key")

    fake_http = MagicMock()
    fake_http.get = AsyncMock(
        return_value=MagicMock(
            status_code=200,
            json=lambda: [
                {"fields": [{"name": "baseUrl", "value": "http://10.20.30.40:15094/prowlarr/12/"}]},
            ],
        )
    )
    fake_http.post = AsyncMock(return_value=MagicMock(status_code=200, json=lambda: [{"approved": True}]))
    monkeypatch.setattr("backend.app.services.arr_client.get_search_client", lambda: fake_http)

    tunnel_url = "http://seedbox-tunnel:15094/prowlarr/12/download?apikey=secret&link=tok"
    ok1, reason1 = await client_obj.push_release_with_reason("Hokum.2026.2160p", tunnel_url)
    ok2, reason2 = await client_obj.push_release_with_reason("Hokum.2026.2160p", tunnel_url)

    assert (ok1, reason1) == (True, None)
    assert (ok2, reason2) == (True, None)
    assert fake_http.get.call_count == 1
    assert fake_http.get.call_args.args[0].endswith("/api/v3/indexer")
    pushed = fake_http.post.call_args_list[0].kwargs["json"]["downloadUrl"]
    assert pushed == "http://10.20.30.40:15094/prowlarr/12/download?apikey=secret&link=tok"


@pytest.mark.asyncio
async def test_push_release_refuses_unresolved_tunnel_host(monkeypatch):
    from backend.app.services.arr_client import ArrClient

    monkeypatch.setattr(settings, "PROWLARR_URL", "http://seedbox-tunnel:15094/prowlarr")
    monkeypatch.setattr(settings, "PROWLARR_ARR_URL", "")
    client_obj = ArrClient("Radarr", base_url="http://seedbox-tunnel:7878/radarr", api_key="test-key")

    fake_http = MagicMock()
    fake_http.get = AsyncMock(return_value=MagicMock(status_code=200, json=lambda: []))
    fake_http.post = AsyncMock()
    monkeypatch.setattr("backend.app.services.arr_client.get_search_client", lambda: fake_http)

    ok, reason = await client_obj.push_release_with_reason(
        "Hokum.2026.2160p",
        "http://seedbox-tunnel:15094/prowlarr/12/download?apikey=secret&link=tok",
    )
    assert ok is False
    assert reason and "PROWLARR_ARR_URL" in reason
    assert fake_http.post.call_count == 0


@pytest.mark.asyncio
async def test_add_and_monitor_triggers_fallback_search_only_when_push_fails(monkeypatch):
    from backend.app.services.arr_client import ArrClient

    monkeypatch.setattr(settings, "PROWLARR_URL", "http://seedbox-tunnel:15094/prowlarr")
    monkeypatch.setattr(settings, "PROWLARR_ARR_URL", "http://10.20.30.40:15094")
    client_obj = ArrClient("Radarr", base_url="http://seedbox-tunnel:7878/radarr", api_key="test-key")

    fake_http = MagicMock()
    fake_http.get = AsyncMock(
        return_value=MagicMock(
            status_code=200,
            json=lambda: [{"title": "Hokum", "year": 2026, "tmdbId": 1430077, "titleSlug": "hokum", "id": 0}],
        )
    )
    fake_http.post = AsyncMock(
        side_effect=[
            MagicMock(status_code=201, text={id: 42}, json=lambda: {"id": 42}),
            MagicMock(status_code=200, json=lambda: [{"approved": False, "rejections": ["Rejected by profile"]}]),
            MagicMock(status_code=201, text="{}", json=lambda: {}),
        ]
    )
    monkeypatch.setattr("backend.app.services.arr_client.get_search_client", lambda: fake_http)

    ok, msg = await client_obj.add_and_monitor(
        title="Hokum.2026.2160p.AMZN.WEB-DL.DDP5.1.HDR.H.265-BYNDR",
        year=2026,
        download_url="http://seedbox-tunnel:15094/prowlarr/12/download?apikey=x",
    )
    assert ok is True
    assert "did not take this release" in msg
    assert fake_http.post.call_args_list[0].kwargs["json"]["addOptions"]["searchForMovie"] is False
    assert fake_http.post.call_args_list[1].args[0].endswith("/api/v3/release/push")
    assert fake_http.post.call_args_list[2].args[0].endswith("/api/v3/command")
    assert fake_http.post.call_args_list[2].kwargs["json"] == {"name": "MoviesSearch", "movieIds": [42]}
