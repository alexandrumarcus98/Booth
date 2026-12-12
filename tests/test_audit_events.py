"""Audit trail coverage: every security-relevant action writes an audit_logs row."""

from __future__ import annotations

import time
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, init_db
from backend.app.main import app
from backend.app.models import AuditLog, User
from backend.app.routers.auth._shared import set_reset_token, set_verification_token
from backend.app.security import create_session_token, hash_secret, login_limiter

PASSWORD = "Corr3ct-Horse-Battery"  # noqa: S105 - test fixture


@pytest.fixture(autouse=True)
async def _db_ready():
    await init_db()
    login_limiter.reset("127.0.0.1")
    yield
    login_limiter.reset("127.0.0.1")


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _cookie(token: str) -> dict[str, str]:
    return {"Cookie": f"{settings.COOKIE_NAME}={token}"}


async def _make_user(
    *,
    role: str = "user",
    is_active: bool = True,
    vault_pin: str | None = None,
    verified: bool = True,
) -> User:
    name = f"aud_{uuid.uuid4().hex[:10]}"
    async with AsyncSessionLocal() as db:
        user = User(
            username=name,
            email=f"{name}@example.com",
            password_hash=hash_secret(PASSWORD),
            role=role,
            is_active=is_active,
            token_version=1,
            vault_pin_hash=hash_secret(vault_pin) if vault_pin else "",
        )
        if verified:
            from backend.app.models import utcnow

            user.email_verified_at = utcnow()
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


async def _rows(event: str, username: str | None = None) -> list[AuditLog]:
    async with AsyncSessionLocal() as db:
        stmt = select(AuditLog).where(AuditLog.event == event)
        if username is not None:
            stmt = stmt.where(AuditLog.username == username)
        return list((await db.execute(stmt.order_by(AuditLog.id))).scalars().all())


async def _all_rows() -> list[AuditLog]:
    async with AsyncSessionLocal() as db:
        return list((await db.execute(select(AuditLog))).scalars().all())


def _row_text(row: AuditLog) -> str:
    return " ".join(str(v) for v in (row.username, row.event, row.detail, row.ip_address))


# --- login / logout -------------------------------------------------------


@pytest.mark.asyncio
async def test_login_success_audited():
    user = await _make_user()
    async with _client() as client:
        r = await client.post("/api/auth/login", json={"username": user.username, "password": PASSWORD})
    assert r.status_code == 200
    rows = await _rows("login_success", user.username)
    assert len(rows) == 1
    assert rows[0].user_id == user.id
    assert rows[0].ip_address
    assert "method=password" in rows[0].detail


@pytest.mark.asyncio
async def test_login_failure_known_user_records_username():
    user = await _make_user()
    async with _client() as client:
        r = await client.post("/api/auth/login", json={"username": user.username, "password": "wrong-pass"})
    assert r.status_code == 401
    rows = await _rows("login_failed", user.username)
    assert len(rows) == 1
    assert "reason=bad_credentials" in rows[0].detail
    assert rows[0].ip_address


@pytest.mark.asyncio
async def test_login_failure_unknown_user_hides_identifier():
    secret_ident = f"hunter2-secret-{uuid.uuid4().hex[:6]}"
    async with _client() as client:
        r = await client.post("/api/auth/login", json={"username": secret_ident, "password": "whatever1"})
    assert r.status_code == 401
    rows = [row for row in await _rows("login_failed") if row.username is None]
    assert any("ident=unknown" in row.detail and "reason=bad_credentials" in row.detail for row in rows)
    assert not any(secret_ident in _row_text(row) for row in await _all_rows())


@pytest.mark.asyncio
async def test_login_suspended_audited():
    user = await _make_user(is_active=False)
    async with _client() as client:
        r = await client.post("/api/auth/login", json={"username": user.username, "password": PASSWORD})
    assert r.status_code == 403
    rows = await _rows("login_failed", user.username)
    assert len(rows) == 1
    assert "reason=suspended" in rows[0].detail


@pytest.mark.asyncio
async def test_login_rate_limited_audited(monkeypatch):
    monkeypatch.setattr(login_limiter, "is_rate_limited", lambda _ip: (True, 42))
    async with _client() as client:
        r = await client.post("/api/auth/login", json={"username": "someone", "password": "x" * 8})
    assert r.status_code == 429
    rows = await _rows("login_failed")
    assert any("reason=rate_limited" in row.detail for row in rows)
    assert not any("someone" in _row_text(row) for row in rows)


@pytest.mark.asyncio
async def test_login_rate_limited_flood_audited_once_per_window(monkeypatch):
    from backend.app.services import audit as audit_mod

    audit_mod._window_seen.clear()
    monkeypatch.setattr(login_limiter, "is_rate_limited", lambda _ip: (True, 42))
    before = len([r for r in await _rows("login_failed") if "reason=rate_limited" in r.detail])
    async with _client() as client:
        for _ in range(5):
            r = await client.post("/api/auth/login", json={"username": "flood", "password": "x" * 8})
            assert r.status_code == 429
    after = len([r for r in await _rows("login_failed") if "reason=rate_limited" in r.detail])
    assert after - before == 1


@pytest.mark.asyncio
async def test_vault_pin_rate_limited_audited_once_per_window(monkeypatch):
    from backend.app.routers import vault as vault_router
    from backend.app.services import audit as audit_mod

    audit_mod._window_seen.clear()
    user = await _make_user(vault_pin="864209")
    token = create_session_token(user.username, role="user", ver=1)
    monkeypatch.setattr(vault_router.vault_limiter, "is_rate_limited", lambda _key: (True, 42))
    async with _client() as client:
        for _ in range(4):
            r = await client.post("/api/vault/unlock", json={"pin": "000000"}, headers=_cookie(token))
            assert r.status_code == 429
    rows = [r for r in await _rows("vault_unlock_failed", user.username) if "reason=rate_limited" in r.detail]
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_logout_audited():
    user = await _make_user()
    token = create_session_token(user.username, role="user", ver=1)
    async with _client() as client:
        r = await client.post("/api/auth/logout", headers=_cookie(token))
    assert r.status_code == 200
    rows = await _rows("logout", user.username)
    assert len(rows) == 1
    assert rows[0].user_id == user.id


# --- register / verify / reset ---------------------------------------------


@pytest.mark.asyncio
async def test_register_audited():
    name = f"reg_{uuid.uuid4().hex[:10]}"
    async with _client() as client:
        r = await client.post(
            "/api/auth/register",
            json={"username": name, "email": f"{name}@example.com", "password": PASSWORD},
        )
    assert r.status_code == 200, r.text
    rows = await _rows("register", name)
    assert len(rows) == 1
    assert "role=user" in rows[0].detail
    assert "verify_required=false" in rows[0].detail
    assert rows[0].user_id is not None


@pytest.mark.asyncio
async def test_register_bad_invite_audited(monkeypatch):
    monkeypatch.setattr(settings, "REGISTRATION_INVITE_CODE", "letmein-code")
    name = f"reg_{uuid.uuid4().hex[:10]}"
    async with _client() as client:
        r = await client.post(
            "/api/auth/register",
            json={"username": name, "email": f"{name}@example.com", "password": PASSWORD, "invite_code": "nope-code"},
        )
    assert r.status_code == 403
    rows = await _rows("register_failed")
    assert any("reason=bad_invite" in row.detail for row in rows)
    assert not any("nope-code" in _row_text(row) or "letmein-code" in _row_text(row) for row in await _all_rows())


@pytest.mark.asyncio
async def test_verify_email_audited():
    user = await _make_user(verified=False)
    async with AsyncSessionLocal() as db:
        db_user = await db.get(User, user.id)
        assert db_user is not None
        raw = set_verification_token(db_user)
        await db.commit()
    async with _client() as client:
        r = await client.post("/api/auth/verify-email", json={"token": raw})
    assert r.status_code == 200, r.text
    rows = await _rows("email_verified", user.username)
    assert len(rows) == 1
    assert raw not in _row_text(rows[0])


@pytest.mark.asyncio
async def test_password_reset_requested_does_not_change_response(monkeypatch):
    from backend.app.routers import auth as auth_pkg

    sent: list[str] = []

    async def _fake_send(email: str, url: str) -> None:
        sent.append(email)

    monkeypatch.setattr(auth_pkg, "send_password_reset_email", _fake_send)
    user = await _make_user()
    unknown = f"nobody_{uuid.uuid4().hex[:8]}@example.com"
    async with _client() as client:
        r_known = await client.post("/api/auth/forgot-password", json={"email": user.email})
        r_unknown = await client.post("/api/auth/forgot-password", json={"email": unknown})
    assert r_known.status_code == r_unknown.status_code == 200
    assert r_known.json() == r_unknown.json()
    assert sent == [user.email]
    assert len(await _rows("password_reset_requested", user.username)) == 1
    assert not any(unknown in _row_text(row) for row in await _all_rows())


@pytest.mark.asyncio
async def test_password_reset_audited_without_secrets():
    user = await _make_user()
    async with AsyncSessionLocal() as db:
        db_user = await db.get(User, user.id)
        assert db_user is not None
        raw = set_reset_token(db_user)
        await db.commit()
    new_password = "Brand-New-Passw0rd"  # noqa: S105 - test fixture
    async with _client() as client:
        r = await client.post("/api/auth/reset-password", json={"token": raw, "new_password": new_password})
        r_again = await client.post("/api/auth/reset-password", json={"token": raw, "new_password": new_password})
    assert r.status_code == 200, r.text
    assert r_again.status_code == 400
    assert len(await _rows("password_reset", user.username)) == 1
    failed = await _rows("password_reset_failed")
    assert any("reason=invalid_token" in row.detail for row in failed)
    for row in await _all_rows():
        text = _row_text(row)
        assert raw not in text
        assert new_password not in text
        assert PASSWORD not in text


# --- vault ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_vault_unlock_pin_audited_as_adult():
    user = await _make_user(vault_pin="864209")
    token = create_session_token(user.username, role="user", ver=1)
    async with _client() as client:
        bad = await client.post("/api/vault/unlock", json={"pin": "000000"}, headers=_cookie(token))
        good = await client.post("/api/vault/unlock", json={"pin": "864209"}, headers=_cookie(token))
    assert bad.status_code == 403
    assert good.status_code == 200
    failed = await _rows("vault_unlock_failed", user.username)
    ok = await _rows("vault_unlock_pin", user.username)
    assert len(failed) == 1 and "method=pin" in failed[0].detail
    assert len(ok) == 1
    assert failed[0].is_adult is True and ok[0].is_adult is True
    for row in failed + ok:
        assert "864209" not in _row_text(row) and "000000" not in _row_text(row)


@pytest.mark.asyncio
async def test_vault_lock_audited_as_adult():
    user = await _make_user(vault_pin="864209")
    token = create_session_token(
        user.username, role="user", vault_unlocked=True, vault_exp=int(time.time()) + 600, ver=1
    )
    async with _client() as client:
        r = await client.post("/api/vault/lock", headers=_cookie(token))
    assert r.status_code == 200
    rows = await _rows("vault_lock", user.username)
    assert len(rows) == 1
    assert rows[0].is_adult is True


@pytest.mark.asyncio
async def test_vault_expired_recorded_once():
    user = await _make_user(vault_pin="864209")
    token = create_session_token(user.username, role="user", vault_unlocked=True, vault_exp=int(time.time()) - 5, ver=1)
    async with _client() as client:
        for _ in range(3):
            r = await client.get("/api/vault/status", headers=_cookie(token))
            assert r.status_code == 200
            assert r.json()["unlocked"] is False
    rows = await _rows("vault_expired", user.username)
    assert len(rows) == 1
    assert rows[0].is_adult is True


# --- admin / operations -----------------------------------------------------

from unittest.mock import AsyncMock  # noqa: E402

from backend.app.services.audit import title_sha  # noqa: E402

MOVIE_HASH = "a" * 40
ADULT_HASH = "b" * 40


async def _admin_headers(*, vault_unlocked: bool = False) -> dict[str, str]:
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().first()
        assert admin is not None
        ver = int(admin.token_version or 1)
    token = create_session_token(
        settings.ADMIN_USERNAME,
        role="admin",
        vault_unlocked=vault_unlocked,
        vault_exp=int(time.time()) + 600 if vault_unlocked else None,
        ver=ver,
    )
    return _cookie(token)


async def _latest(event: str) -> AuditLog:
    rows = await _rows(event)
    assert rows, f"no {event} rows"
    return rows[-1]


@pytest.mark.asyncio
async def test_settings_audit_records_key_names_only(monkeypatch):
    monkeypatch.setattr(settings, "PROWLARR_API_KEY", settings.PROWLARR_API_KEY)
    secret = f"sk-test-{uuid.uuid4().hex[:8]}"
    async with _client() as client:
        r = await client.post("/api/settings", json={"prowlarr_api_key": secret}, headers=await _admin_headers())
    assert r.status_code == 200, r.text
    row = await _latest("settings_updated")
    assert row.username == settings.ADMIN_USERNAME
    assert "keys=prowlarr_api_key" in row.detail
    assert not any(secret in _row_text(r) for r in await _all_rows())


@pytest.mark.asyncio
async def test_settings_audit_vault_keys_flagged_adult(monkeypatch):
    monkeypatch.setattr(settings, "PROWLARR_API_KEY", settings.PROWLARR_API_KEY)
    monkeypatch.setattr(settings, "WHISPARR_API_KEY", settings.WHISPARR_API_KEY)
    async with _client() as client:
        r = await client.post(
            "/api/settings",
            json={"prowlarr_api_key": "pk-x-1", "whisparr_api_key": "wk-x-1"},
            headers=await _admin_headers(),
        )
        locked = await client.get(
            "/api/admin/audit", params={"event": "settings_updated", "limit": 200}, headers=await _admin_headers()
        )
    assert r.status_code == 200, r.text
    row = await _latest("settings_updated")
    assert "whisparr_api_key" in row.detail
    assert row.is_adult is True
    assert all("whisparr" not in item["detail"] for item in locked.json()["items"])


def _queue_sample() -> list[dict]:
    return [
        {"hash": MOVIE_HASH, "name": "Public.Movie.2026", "category": "Movies", "state": "downloading"},
        {"hash": ADULT_HASH, "name": "Hidden.Release", "category": "adult", "state": "uploading"},
    ]


@pytest.mark.asyncio
async def test_queue_action_audit(monkeypatch):
    from backend.app.routers import queue as queue_router

    monkeypatch.setattr(queue_router.qb_client, "get_queue", AsyncMock(return_value=_queue_sample()))
    monkeypatch.setattr(queue_router.qb_client, "control_torrents", AsyncMock(return_value=True))
    async with _client() as client:
        r = await client.post(
            "/api/queue/action", json={"hashes": [MOVIE_HASH], "action": "pause"}, headers=await _admin_headers()
        )
    assert r.status_code == 200, r.text
    row = await _latest("queue_action")
    assert "action=pause" in row.detail and "count=1" in row.detail and "delete_files=false" in row.detail
    assert "ok=true" in row.detail
    assert row.is_adult is False
    assert "Public.Movie" not in _row_text(row)


@pytest.mark.asyncio
async def test_queue_action_on_adult_torrent_flagged(monkeypatch):
    from backend.app.routers import queue as queue_router

    monkeypatch.setattr(queue_router.qb_client, "get_queue", AsyncMock(return_value=_queue_sample()))
    monkeypatch.setattr(queue_router.qb_client, "control_torrents", AsyncMock(return_value=False))
    async with _client() as client:
        r = await client.post(
            "/api/queue/action",
            json={"hashes": [ADULT_HASH], "action": "resume"},
            headers=await _admin_headers(vault_unlocked=True),
        )
    assert r.status_code == 502
    row = await _latest("queue_action")
    assert row.is_adult is True
    assert "ok=false" in row.detail and "action=resume" in row.detail


@pytest.mark.asyncio
async def test_blacklist_research_audit(monkeypatch):
    from backend.app.routers import maintenance as maint

    client_mock = maint._SERVICE_CLIENTS["radarr"]
    monkeypatch.setattr(client_mock, "get_queue", AsyncMock(return_value=[{"id": 77, "movieId": 501}]))
    monkeypatch.setattr(client_mock, "delete_queue_item", AsyncMock(return_value=(True, None)))
    monkeypatch.setattr(client_mock, "trigger_search", AsyncMock(return_value=(True, "queued")))
    async with _client() as client:
        r = await client.post(
            "/api/maintenance/blacklist-research",
            json={"service": "radarr", "queue_id": 77},
            headers=await _admin_headers(),
        )
    assert r.status_code == 200, r.text
    row = await _latest("blacklist_research")
    for part in ("service=radarr", "queue_id=77", "blocklist=true", "search_again=true", "ok=true"):
        assert part in row.detail
    assert row.is_adult is False


@pytest.mark.asyncio
async def test_ai_triage_audit(monkeypatch):
    from backend.app.ai_assistant import ai_assistant

    monkeypatch.setattr(ai_assistant, "_dispatch_llm_providers", AsyncMock(return_value=None))
    report = {
        "issue_count": 0,
        "disk_free_formatted": "400.0 GB",
        "low_disk_space": False,
        "stalled_torrents": [],
        "arr_warnings": [],
        "indexer_issues": [],
        "duplicates": [],
        "heavy_files": [],
        "reclaimable_gb": 0.0,
        "seeding_locked_gb": 0.0,
    }
    async with _client() as client:
        r = await client.post("/api/maintenance/ai-triage", json={"report": report}, headers=await _admin_headers())
    assert r.status_code == 200, r.text
    row = await _latest("ai_triage")
    assert row.username == settings.ADMIN_USERNAME
    assert "refresh=false" in row.detail


def _magnet(info_hash: str) -> str:
    return f"magnet:?xt=urn:btih:{info_hash}&dn=x"


@pytest.mark.asyncio
async def test_grab_audit_hashes_title(monkeypatch):
    from backend.app.routers import grab as grab_router

    monkeypatch.setattr(grab_router.qb_client, "add_torrent_with_status", AsyncMock(return_value=(True, None, 200)))
    monkeypatch.setattr(grab_router.cross_seed_client, "trigger_search", AsyncMock(return_value=None))
    title = f"Some.Movie.2024.{uuid.uuid4().hex[:6]}"
    async with _client() as client:
        r = await client.post(
            "/api/grab/quick",
            json={"title": title, "magnet_url": _magnet(MOVIE_HASH), "category": "Movies", "indexer": "Pub"},
            headers=await _admin_headers(),
        )
    assert r.status_code == 200, r.text
    row = await _latest("grab")
    assert f"title_sha={title_sha(title)}" in row.detail
    assert "target=qbittorrent" in row.detail and "category=Movies" in row.detail and "ok=true" in row.detail
    assert row.is_adult is False
    assert not any(title in _row_text(r) for r in await _all_rows())


@pytest.mark.asyncio
async def test_adult_grab_audit_flagged(monkeypatch):
    from backend.app.routers import grab as grab_router

    monkeypatch.setattr(grab_router.qb_client, "add_torrent_with_status", AsyncMock(return_value=(True, None, 200)))
    title = f"Adult.Release.{uuid.uuid4().hex[:6]}"
    async with _client() as client:
        r = await client.post(
            "/api/grab/quick",
            json={"title": title, "magnet_url": _magnet(ADULT_HASH), "category": "XXX", "indexer": "Pub"},
            headers=await _admin_headers(vault_unlocked=True),
        )
    assert r.status_code == 200, r.text
    row = await _latest("grab")
    assert row.is_adult is True
    assert "category=adult-manual" in row.detail
    assert not any(title in _row_text(r) for r in await _all_rows())


@pytest.mark.asyncio
async def test_arr_grab_audit(monkeypatch):
    from backend.app.routers import grab as grab_router

    monkeypatch.setattr(grab_router.radarr_client, "add_and_monitor", AsyncMock(return_value=(True, "added")))
    title = f"Arr.Movie.{uuid.uuid4().hex[:6]}"
    async with _client() as client:
        r = await client.post(
            "/api/grab/arr",
            json={"title": title, "magnet_url": _magnet(MOVIE_HASH), "category": "Movies", "indexer": "Pub"},
            headers=await _admin_headers(),
        )
    assert r.status_code == 200, r.text
    row = await _latest("grab")
    assert "target=radarr" in row.detail and f"title_sha={title_sha(title)}" in row.detail
