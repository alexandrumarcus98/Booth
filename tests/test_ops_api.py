"""Tests for the loopback-only, vault-locked /api/ops/v1 machine-to-machine API."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, init_db
from backend.app.main import app
from backend.app.models import AuditLog, User, UserPasskey
from backend.app.security import create_session_token, hash_secret
from backend.app.services import http_clients
from backend.app.services.cache import queue_cache, telemetry_cache
from backend.app.services.ops_snapshot import map_qb_state, mask_email
from backend.app.services.qbittorrent import qb_client
from backend.app.services.watchdog import clear_watchdog_cache

_OPS_SECRET = "test-ops-token-value"  # noqa: S105 - test fixture
_VISIBLE_HASH = "0123456789abcdef" * 2 + "01234567"
_ADULT_HASH = "fedcba9876543210" * 4
_MISSING_HASH = "a" * 40


@pytest.fixture(autouse=True)
async def _ops_test_isolation(monkeypatch):
    await init_db()
    await http_clients.close_http_clients()
    queue_cache.clear()
    telemetry_cache.clear()
    clear_watchdog_cache()
    monkeypatch.setattr(settings, "OPS_API_TOKEN", "")
    monkeypatch.setattr(settings, "QBITTORRENT_URL", "http://127.0.0.1:18080")
    monkeypatch.setattr(settings, "PROWLARR_URL", "http://127.0.0.1:19696")
    monkeypatch.setattr(settings, "PROWLARR_API_KEY", "sentinel-prowlarr-key-xyz")
    monkeypatch.setattr(settings, "RADARR_URL", "http://127.0.0.1:17878")
    monkeypatch.setattr(settings, "RADARR_API_KEY", "sentinel-radarr-key-xyz")
    monkeypatch.setattr(settings, "SONARR_URL", "http://127.0.0.1:18989")
    monkeypatch.setattr(settings, "SONARR_API_KEY", "sentinel-sonarr-key-xyz")
    monkeypatch.setattr(settings, "WHISPARR_URL", "http://127.0.0.1:16969")
    monkeypatch.setattr(settings, "WHISPARR_API_KEY", "sentinel-whisparr-key-xyz")
    monkeypatch.setattr(settings, "CROSS_SEED_URL", "http://127.0.0.1:12468")
    monkeypatch.setattr(settings, "CROSS_SEED_API_KEY", "sentinel-cross-seed-key-xyz")
    monkeypatch.setattr(settings, "SEEDBOX_HOST", "sentinel-seedbox.example.invalid")
    yield
    await http_clients.close_http_clients()
    queue_cache.clear()
    telemetry_cache.clear()
    clear_watchdog_cache()


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1")


def _auth_headers(token: str = _OPS_SECRET) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _mock_upstream_snapshot(
    mock: respx.MockRouter,
    *,
    torrents: list[dict[str, Any]] | None = None,
    transfer_info: dict[str, Any] | None = None,
    free_disk: int = 250 * 1024**3,
    radarr_queue: list[dict[str, Any]] | None = None,
    sonarr_queue: list[dict[str, Any]] | None = None,
    whisparr_queue: list[dict[str, Any]] | None = None,
) -> None:
    q_items = torrents if torrents is not None else []
    t_info = transfer_info or {"dl_info_speed": 0, "up_info_speed": 0}

    mock.get("http://127.0.0.1:18080/api/v2/app/version").mock(return_value=httpx.Response(200, text="v5.0.3"))
    mock.get("http://127.0.0.1:18080/api/v2/transfer/info").mock(return_value=httpx.Response(200, json=t_info))
    mock.get("http://127.0.0.1:18080/api/v2/sync/maindata").mock(
        return_value=httpx.Response(200, json={"server_state": {"free_space_on_disk": free_disk}})
    )
    mock.get("http://127.0.0.1:18080/api/v2/torrents/info").mock(return_value=httpx.Response(200, json=q_items))

    mock.get("http://127.0.0.1:19696/api/v1/system/status").mock(
        return_value=httpx.Response(200, json={"version": "1.30.0"})
    )
    mock.get("http://127.0.0.1:19696/api/v1/indexer").mock(return_value=httpx.Response(200, json=[]))
    mock.get("http://127.0.0.1:19696/api/v1/indexerstatus").mock(return_value=httpx.Response(200, json=[]))
    mock.get("http://127.0.0.1:19696/api/v1/health").mock(return_value=httpx.Response(200, json=[]))

    mock.get("http://127.0.0.1:17878/api/v3/system/status").mock(
        return_value=httpx.Response(200, json={"version": "5.14.0"})
    )
    mock.get("http://127.0.0.1:17878/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": radarr_queue or []})
    )

    mock.get("http://127.0.0.1:18989/api/v3/system/status").mock(
        return_value=httpx.Response(200, json={"version": "4.0.11"})
    )
    mock.get("http://127.0.0.1:18989/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": sonarr_queue or []})
    )

    mock.get("http://127.0.0.1:16969/api/v3/system/status").mock(
        return_value=httpx.Response(200, json={"version": "2.0.0"})
    )
    mock.get("http://127.0.0.1:16969/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": whisparr_queue or []})
    )

    mock.get("http://127.0.0.1:12468/api/ping").mock(return_value=httpx.Response(200, text="ok"))


# --- Task 1: Token-gated loopback router -----------------------------------


@pytest.mark.asyncio
async def test_ops_auth_unset_token_returns_404_even_with_bearer():
    async with _client() as client:
        res = await client.get("/api/ops/v1/snapshot", headers=_auth_headers())
    assert res.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("header_name", "header_value"),
    [
        ("X-Forwarded-For", "203.0.113.5"),
        ("X-Real-IP", "203.0.113.5"),
        ("Forwarded", "for=203.0.113.5;proto=https"),
        ("Via", "1.1 caddy"),
    ],
)
async def test_ops_auth_rejects_proxy_headers_with_404(monkeypatch, header_name, header_value):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    headers = {**_auth_headers(), header_name: header_value}
    async with _client() as client:
        res = await client.get("/api/ops/v1/snapshot", headers=headers)
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_ops_auth_rejects_missing_and_wrong_bearer_with_404(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    async with _client() as client:
        assert (await client.get("/api/ops/v1/snapshot")).status_code == 404
        assert (await client.get("/api/ops/v1/snapshot", headers=_auth_headers("wrong-token"))).status_code == 404
        basic_res = await client.get("/api/ops/v1/snapshot", headers={"Authorization": f"Basic {_OPS_SECRET}"})
        assert basic_res.status_code == 404
        # Unauthenticated POST with invalid body must still 404, not 422
        assert (await client.post("/api/ops/v1/queue/action", json={})).status_code == 404


@pytest.mark.asyncio
async def test_ops_auth_rejects_admin_session_cookie_alone(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    admin_tok = create_session_token(settings.ADMIN_USERNAME, role="admin", vault_unlocked=True)
    async with _client() as client:
        res = await client.get(
            "/api/ops/v1/snapshot",
            headers={"Cookie": f"{settings.COOKIE_NAME}={admin_tok}"},
        )
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_ops_auth_valid_bearer_returns_200_and_never_logs_token(monkeypatch, caplog):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    with respx.mock(assert_all_called=False) as mock:
        _mock_upstream_snapshot(mock)
        with caplog.at_level(logging.DEBUG):
            async with _client() as client:
                ok_res = await client.get("/api/ops/v1/snapshot", headers=_auth_headers())
                bad_res = await client.get("/api/ops/v1/snapshot", headers=_auth_headers("bad-" + _OPS_SECRET))
    assert ok_res.status_code == 200
    assert bad_res.status_code == 404
    for record in caplog.records:
        assert _OPS_SECRET not in record.getMessage()
        assert _OPS_SECRET not in repr(getattr(record, "http", ""))


# --- Task 2: GET /api/ops/v1/snapshot --------------------------------------


def test_mask_email_and_state_mapping_helpers():
    assert mask_email("alex@example.com") == "a***@e***.com"
    assert mask_email("admin@gmail.com") == "a***@g***.com"
    assert mask_email("user@sub.example.co.uk") == "u***@s***.uk"
    assert mask_email("") == ""

    assert map_qb_state("downloading", 0.5) == "downloading"
    assert map_qb_state("forcedDL", 0.2) == "downloading"
    assert map_qb_state("uploading", 1.0) == "seeding"
    assert map_qb_state("stalledUP", 1.0) == "seeding"
    assert map_qb_state("stoppedUP", 1.0) == "completed"
    assert map_qb_state("pausedUP", 1.0) == "completed"
    assert map_qb_state("pausedDL", 0.4) == "paused"
    assert map_qb_state("stoppedDL", 0.4) == "paused"
    assert map_qb_state("stalledDL", 0.4) == "stalled"
    assert map_qb_state("queuedDL", 0.0) == "queued"
    assert map_qb_state("missingFiles", 0.3) == "error"


@pytest.mark.asyncio
async def test_ops_snapshot_strips_adult_items_counts_and_speeds(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)

    torrents = [
        {
            "hash": _VISIBLE_HASH,
            "name": "Public.Movie.2026.2160p.mkv",
            "category": "Movies",
            "state": "downloading",
            "progress": 0.45,
            "size": 10_000_000,
            "dlspeed": 1_200_000,
            "upspeed": 50_000,
            "ratio": 0.25,
            "eta": 120,
            "num_seeds": 15,
            "num_leechs": 3,
        },
        {
            "hash": "b" * 40,
            "name": "Completed.Show.2026.1080p.mkv",
            "category": "TV Shows",
            "state": "stoppedUP",
            "progress": 1.0,
            "size": 5_000_000,
            "dlspeed": 0,
            "upspeed": 0,
            "ratio": 2.1,
            "eta": 8640000,
            "num_seeds": 4,
            "num_leechs": 0,
        },
        {
            "hash": _ADULT_HASH,
            "name": "Hidden.Vault.Release.XXX.2160p.mp4",
            "category": "adult",
            "state": "downloading",
            "progress": 0.8,
            "size": 9_000_000,
            "dlspeed": 9_500_000,
            "upspeed": 4_000_000,
            "ratio": 1.0,
            "eta": 30,
            "num_seeds": 8,
            "num_leechs": 2,
        },
    ]

    # /transfer/info includes the adult speeds, so snapshot MUST ignore it and sum filtered queue
    with respx.mock(assert_all_called=False) as mock:
        _mock_upstream_snapshot(
            mock,
            torrents=torrents,
            transfer_info={"dl_info_speed": 10_700_000, "up_info_speed": 4_050_000},
            free_disk=512 * 1024**3,
        )
        async with _client() as client:
            res = await client.get("/api/ops/v1/snapshot", headers=_auth_headers())

    assert res.status_code == 200, res.text
    body = res.json()

    assert [q["hash"] for q in body["queue"]] == [_VISIBLE_HASH, "b" * 40]
    assert body["queue"][0]["state"] == "downloading"
    assert body["queue"][1]["state"] == "completed"
    assert body["active_torrents"] == 1
    assert body["transfer"] == {"down_bps": 1_200_000, "up_bps": 50_000}
    assert body["free_disk_bytes"] == 512 * 1024**3
    assert "Hidden.Vault.Release" not in res.text
    assert _ADULT_HASH not in res.text

    service_names = {s["name"] for s in body["services"]}
    assert "Whisparr" not in service_names
    assert {"qBittorrent", "Prowlarr", "Radarr", "Sonarr", "cross-seed"} <= service_names
    for svc in body["services"]:
        assert set(svc.keys()) == {"name", "connected", "latency_ms", "version"}


@pytest.mark.asyncio
async def test_ops_snapshot_excludes_whisparr_from_maintenance_and_masks_users(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)

    # Create a test user with a specific email and 2 passkeys
    uname = f"alex_{uuid.uuid4().hex[:6]}"
    async with AsyncSessionLocal() as db:
        user = User(
            username=uname,
            email="alex@example.com",
            password_hash=hash_secret("test-password-123"),
            role="user",
            is_active=True,
        )
        db.add(user)
        await db.flush()
        db.add(
            UserPasskey(
                user_id=user.id,
                credential_id=f"cred-1-{uname}",
                public_key="pk-1",
                device_name="Laptop",
            )
        )
        db.add(
            UserPasskey(
                user_id=user.id,
                credential_id=f"cred-2-{uname}",
                public_key="pk-2",
                device_name="Phone",
            )
        )
        await db.commit()

    radarr_queue = [
        {
            "id": 12,
            "movieId": 501,
            "title": "Dune.Part.Two.2024.Broken",
            "trackedDownloadStatus": "warning",
            "trackedDownloadState": "importPending",
            "statusMessages": [{"title": "Import", "messages": ["Sample file missing"]}],
            "size": 4 * 1024**3,
        }
    ]
    whisparr_queue = [
        {
            "id": 99,
            "movieId": 777,
            "title": "Secret.Whisparr.Scene",
            "trackedDownloadStatus": "error",
            "trackedDownloadState": "importBlocked",
            "statusMessages": [{"title": "Import", "messages": ["Blocked adult import"]}],
            "size": 2 * 1024**3,
        }
    ]

    # Also verify defensive stripping even if collect_maintenance_status returns a whisparr warning
    with respx.mock(assert_all_called=False) as mock:
        _mock_upstream_snapshot(
            mock,
            radarr_queue=radarr_queue,
            whisparr_queue=whisparr_queue,
        )
        async with _client() as client:
            res = await client.get("/api/ops/v1/snapshot", headers=_auth_headers())

    assert res.status_code == 200, res.text
    body = res.json()

    maint = body["maintenance"]
    assert maint["arr_warnings"] == 1
    assert len(maint["items"]) == 1
    assert maint["items"][0]["id"] == "radarr:12"
    assert maint["items"][0]["source"] == "radarr"
    assert "Sample file missing" in maint["items"][0]["message"]
    assert "whisparr" not in res.text.lower()
    assert "Secret.Whisparr.Scene" not in res.text

    matched_user = next((u for u in body["users"] if u["username"] == uname), None)
    assert matched_user is not None
    assert matched_user == {
        "username": uname,
        "role": "user",
        "email_masked": "a***@e***.com",
        "passkeys": 2,
        "active": True,
    }
    assert "alex@example.com" not in res.text

    # Sentinel infra & secret values must never leak into the snapshot response
    for sentinel in (
        settings.SEEDBOX_HOST,
        settings.PROWLARR_URL,
        settings.RADARR_URL,
        settings.SONARR_URL,
        settings.WHISPARR_URL,
        settings.QBITTORRENT_URL,
        settings.CROSS_SEED_URL,
        settings.PROWLARR_API_KEY,
        settings.RADARR_API_KEY,
        settings.SONARR_API_KEY,
        settings.WHISPARR_API_KEY,
        settings.CROSS_SEED_API_KEY,
        _OPS_SECRET,
    ):
        assert sentinel not in res.text, f"Leaked sentinel value into ops snapshot: {sentinel}"


@pytest.mark.asyncio
async def test_ops_snapshot_defensively_strips_injected_whisparr_warning(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    monkeypatch.setattr(
        "backend.app.services.ops_snapshot.collect_maintenance_status",
        AsyncMock(
            return_value={
                "disk_free_bytes": 100,
                "stalled_torrents": [
                    {"hash": _ADULT_HASH, "name": "Vault.XXX.mp4", "category": "adult"},
                    {"hash": _VISIBLE_HASH, "name": "Normal.Movie.mkv", "category": "Movies"},
                ],
                "arr_warnings": [
                    {
                        "service": "whisparr",
                        "queue_id": 5,
                        "title": "Adult.Scene",
                        "messages": ["Import failed"],
                    },
                    {
                        "service": "sonarr",
                        "queue_id": 34,
                        "title": "Show.S01E01",
                        "messages": ["Missing audio track"],
                    },
                ],
                "duplicates": [
                    {"normalized_title": "adult dup", "items": [{"service": "whisparr"}]},
                    {"normalized_title": "normal dup", "items": [{"service": "radarr"}]},
                ],
            }
        ),
    )

    with respx.mock(assert_all_called=False) as mock:
        _mock_upstream_snapshot(mock)
        async with _client() as client:
            res = await client.get("/api/ops/v1/snapshot", headers=_auth_headers())

    assert res.status_code == 200
    maint = res.json()["maintenance"]
    assert maint["stalled"] == 1
    assert maint["arr_warnings"] == 1
    assert maint["duplicates"] == 1
    assert [it["id"] for it in maint["items"]] == ["sonarr:34"]


@pytest.mark.asyncio
async def test_ops_snapshot_caps_queue_at_100_and_maintenance_at_20(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)

    torrents = [
        {
            "hash": f"{i:040x}",
            "name": f"Release.{i:03d}.1080p.mkv",
            "category": "Movies",
            "state": "downloading" if i < 3 else "stalledUP",
            "progress": 0.5 if i < 3 else 1.0,
            "size": 1024 * (i + 1),
            "dlspeed": 100 if i < 3 else 0,
            "upspeed": 10,
            "ratio": 1.0,
            "eta": 60,
            "num_seeds": 5,
            "num_leechs": 1,
        }
        for i in range(150)
    ]
    radarr_queue = [
        {
            "id": i + 1,
            "movieId": 1000 + i,
            "title": f"Broken.Movie.{i + 1}",
            "trackedDownloadStatus": "warning",
            "trackedDownloadState": "importPending",
            "statusMessages": [{"title": "Import", "messages": ["Needs manual import"]}],
            "size": 1024,
        }
        for i in range(25)
    ]

    with respx.mock(assert_all_called=False) as mock:
        _mock_upstream_snapshot(mock, torrents=torrents, radarr_queue=radarr_queue)
        async with _client() as client:
            res = await client.get("/api/ops/v1/snapshot", headers=_auth_headers())

    assert res.status_code == 200
    body = res.json()
    assert len(body["queue"]) == 100
    assert body["transfer"]["down_bps"] == 300
    assert body["transfer"]["up_bps"] == 1500
    assert body["maintenance"]["arr_warnings"] == 25
    assert len(body["maintenance"]["items"]) == 20


# --- Task 3: Ops forwarding routes & shared services -----------------------


async def _audit_rows(event: str, username: str) -> list[AuditLog]:
    async with AsyncSessionLocal() as db:
        stmt = (
            select(AuditLog).where(AuditLog.event == event, AuditLog.username == username).order_by(AuditLog.id.asc())
        )
        return list((await db.execute(stmt)).scalars().all())


@pytest.mark.asyncio
async def test_ops_queue_action_pause_calls_qb_and_writes_audit(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    sample_queue = [
        {"hash": _VISIBLE_HASH, "name": "Public.Movie.2026.1080p", "category": "Movies", "state": "downloading"},
        {"hash": _ADULT_HASH, "name": "Hidden.Release", "category": "adult", "state": "uploading"},
    ]
    monkeypatch.setattr(qb_client, "get_queue", AsyncMock(return_value=sample_queue))
    control_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(qb_client, "control_torrents", control_mock)

    before = len(await _audit_rows("queue_action", "ops-agent"))
    async with _client() as client:
        res = await client.post(
            "/api/ops/v1/queue/action",
            headers=_auth_headers(),
            json={"hashes": [_VISIBLE_HASH], "action": "pause"},
        )

    assert res.status_code == 200, res.text
    assert res.json() == {"success": True, "action": "pause", "count": 1}
    control_mock.assert_awaited_once_with(action="pause", hashes=[_VISIBLE_HASH], delete_files=False)

    rows = await _audit_rows("queue_action", "ops-agent")
    assert len(rows) == before + 1
    latest = rows[-1]
    assert latest.username == "ops-agent"
    assert latest.is_adult is False
    assert "action=pause" in latest.detail
    assert "delete_files=false" in latest.detail
    assert "ok=true" in latest.detail


@pytest.mark.asyncio
async def test_ops_queue_action_rejects_adult_missing_and_delete(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    sample_queue = [
        {"hash": _VISIBLE_HASH, "name": "Public.Movie.2026.1080p", "category": "Movies", "state": "downloading"},
        {"hash": _ADULT_HASH, "name": "Hidden.Release", "category": "adult", "state": "uploading"},
    ]
    monkeypatch.setattr(qb_client, "get_queue", AsyncMock(return_value=sample_queue))
    control_mock = AsyncMock(return_value=True)
    monkeypatch.setattr(qb_client, "control_torrents", control_mock)

    async with _client() as client:
        # Adult hash -> 404, no qB call
        adult_res = await client.post(
            "/api/ops/v1/queue/action",
            headers=_auth_headers(),
            json={"hashes": [_ADULT_HASH], "action": "pause"},
        )
        assert adult_res.status_code == 404

        # Disappeared / missing hash -> 404, no qB call
        missing_res = await client.post(
            "/api/ops/v1/queue/action",
            headers=_auth_headers(),
            json={"hashes": [_MISSING_HASH], "action": "resume"},
        )
        assert missing_res.status_code == 404

        # Unsupported action ("delete") -> 422, no qB call
        delete_res = await client.post(
            "/api/ops/v1/queue/action",
            headers=_auth_headers(),
            json={"hashes": [_VISIBLE_HASH], "action": "delete"},
        )
        assert delete_res.status_code == 422

        # Multiple hashes -> 422, no qB call
        multi_res = await client.post(
            "/api/ops/v1/queue/action",
            headers=_auth_headers(),
            json={"hashes": [_VISIBLE_HASH, _MISSING_HASH], "action": "pause"},
        )
        assert multi_res.status_code == 422

    control_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_ops_blacklist_research_rejects_whisparr_and_invalid_targets(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    async with _client() as client:
        whisparr_res = await client.post(
            "/api/ops/v1/maintenance/blacklist-research",
            headers=_auth_headers(),
            json={"target": "whisparr:5"},
        )
        assert whisparr_res.status_code == 404

        for bad_target in ("radarr:0", "radarr:abc", "prowlarr:12", "invalid"):
            bad_res = await client.post(
                "/api/ops/v1/maintenance/blacklist-research",
                headers=_auth_headers(),
                json={"target": bad_target},
            )
            assert bad_res.status_code == 422, f"Expected 422 for {bad_target!r}, got {bad_res.status_code}"


@pytest.mark.asyncio
async def test_ops_blacklist_research_radarr_calls_blocklist_and_search_via_respx(monkeypatch):
    monkeypatch.setattr(settings, "OPS_API_TOKEN", _OPS_SECRET)
    before = len(await _audit_rows("blacklist_research", "ops-agent"))

    with respx.mock(assert_all_called=True) as mock:
        queue_route = mock.get("http://127.0.0.1:17878/api/v3/queue").mock(
            return_value=httpx.Response(200, json={"records": [{"id": 12, "movieId": 501}]})
        )
        delete_route = mock.delete("http://127.0.0.1:17878/api/v3/queue/12").mock(
            return_value=httpx.Response(200, json={})
        )
        command_route = mock.post("http://127.0.0.1:17878/api/v3/command").mock(
            return_value=httpx.Response(201, json={"id": 88, "name": "MoviesSearch"})
        )

        async with _client() as client:
            res = await client.post(
                "/api/ops/v1/maintenance/blacklist-research",
                headers=_auth_headers(),
                json={"target": "radarr:12"},
            )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["service"] == "radarr"
    assert body["queue_id"] == 12
    assert body["blocklisted"] is True
    assert body["search_triggered"] is True

    assert queue_route.called
    assert delete_route.called
    del_req = delete_route.calls[0].request
    assert del_req.url.params.get("removeFromClient") == "true"
    assert del_req.url.params.get("blocklist") == "true"

    assert command_route.called
    cmd_payload = json.loads(command_route.calls[0].request.content.decode("utf-8"))
    assert cmd_payload == {"name": "MoviesSearch", "movieIds": [501]}

    rows = await _audit_rows("blacklist_research", "ops-agent")
    assert len(rows) == before + 1
    latest = rows[-1]
    assert latest.username == "ops-agent"
    assert latest.is_adult is False
    assert "service=radarr" in latest.detail
    assert "queue_id=12" in latest.detail
    assert "ok=true" in latest.detail
