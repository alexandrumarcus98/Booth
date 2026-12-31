"""Admin password persistence, account-neutral auth responses, and guarded torrent downloads."""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.app import security
from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, init_db
from backend.app.main import app
from backend.app.models import User, utcnow
from backend.app.security import create_session_token, hash_secret, verify_secret
from backend.app.services.qbittorrent import QBittorrentClient

TORRENT = b"d8:announce23:http://tracker.example/4:infod4:name4:testee"


@pytest_asyncio.fixture(autouse=True)
async def _setup_db():
    await init_db()


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _make_user(*, verified: bool = True) -> User:
    uid = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as db:
        user = User(
            username=f"acct_{uid}",
            email=f"acct_{uid}@example.com",
            password_hash=hash_secret("Correct-Horse-99"),
            role="user",
            is_active=True,
            vault_pin_hash="",
            email_verified_at=utcnow() if verified else None,
        )
        db.add(user)
        await db.commit()
        return user


@pytest_asyncio.fixture
async def admin_password_restored():
    """Put the shared test admin's password and token version back afterwards."""
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().one()
        saved = (admin.password_hash, admin.token_version)
    yield
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().one()
        admin.password_hash, admin.token_version = saved
        await db.commit()
    security._user_token_version_floors.pop(settings.ADMIN_USERNAME, None)


async def _admin() -> User:
    async with AsyncSessionLocal() as db:
        return (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().one()


# --- admin password ---------------------------------------------------------


@pytest.mark.asyncio
async def test_restart_keeps_an_admin_password_changed_in_the_app(admin_password_restored):
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().one()
        admin.password_hash = hash_secret("Changed-In-App-99")
        await db.commit()

    await init_db()

    stored = (await _admin()).password_hash
    assert verify_secret("Changed-In-App-99", stored)
    assert not verify_secret(settings.ADMIN_PASSWORD, stored)


@pytest.mark.asyncio
async def test_recovery_command_sets_password_and_ends_sessions(admin_password_restored):
    from backend.scripts.reset_admin_password import reset_admin_password

    before = await _admin()
    old_cookie = create_session_token(before.username, role="admin", ver=before.token_version)

    await reset_admin_password("Recovered-Pass-99")

    after = await _admin()
    assert verify_secret("Recovered-Pass-99", after.password_hash)
    assert after.token_version == before.token_version + 1
    async with _client() as client:
        me = await client.get("/api/auth/me", headers={"Cookie": f"{settings.COOKIE_NAME}={old_cookie}"})
    assert me.status_code == 401


@pytest.mark.asyncio
async def test_recovery_command_rejects_a_short_password(admin_password_restored):
    from backend.scripts.reset_admin_password import reset_admin_password

    before = (await _admin()).password_hash
    with pytest.raises(ValueError, match="8 characters"):
        await reset_admin_password("short")
    assert (await _admin()).password_hash == before


# --- account-neutral responses ----------------------------------------------


@pytest.mark.asyncio
async def test_login_does_one_password_check_whether_or_not_the_account_exists(monkeypatch):
    user = await _make_user()
    checks: list[str] = []
    real_hasher = security._hasher

    class _CountingHasher:
        def hash(self, secret: str) -> str:
            return real_hasher.hash(secret)

        def verify(self, secret_hash: str, secret: str) -> bool:
            checks.append(secret_hash)
            return real_hasher.verify(secret_hash, secret)

    monkeypatch.setattr(security, "_hasher", _CountingHasher())
    security.login_limiter.attempts.clear()
    try:
        async with _client() as client:
            known = await client.post("/api/auth/login", json={"username": user.username, "password": "wrong-pass"})
            known_checks = len(checks)
            unknown = await client.post(
                "/api/auth/login", json={"username": f"nobody_{uuid.uuid4().hex[:8]}", "password": "wrong-pass"}
            )
    finally:
        security.login_limiter.attempts.clear()

    assert known.status_code == unknown.status_code == 401
    assert known.json() == unknown.json()
    assert known_checks == 1
    assert len(checks) - known_checks == 1
    # Same Argon2 cost settings, so the two checks take the same time.
    assert checks[0].split("$")[:4] == checks[1].split("$")[:4]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "sender", "verified"),
    [
        ("/api/auth/forgot-password", "send_password_reset_email", True),
        ("/api/auth/resend-verification", "send_verification_email", False),
    ],
)
async def test_account_emails_are_sent_after_the_response(monkeypatch, path, sender, verified):
    from backend.app.routers import auth as auth_pkg

    user = await _make_user(verified=verified)
    order: list[str] = []

    async def _fake_send(email: str, url: str) -> bool:
        order.append(f"email:{email}")
        return True

    monkeypatch.setattr(auth_pkg, sender, _fake_send)

    async def _recording_app(scope, receive, send):
        async def _send(message):
            if message["type"] == "http.response.body" and not message.get("more_body"):
                order.append("response")
            await send(message)

        await app(scope, receive, _send)

    async with AsyncClient(transport=ASGITransport(app=_recording_app), base_url="http://test") as client:
        res = await client.post(path, json={"email": user.email})

    assert res.status_code == 200
    assert order == ["response", f"email:{user.email}"]


@pytest.mark.asyncio
async def test_account_email_requests_are_limited_per_ip_across_addresses():
    async with _client() as client:
        codes = []
        for i in range(6):
            path = "forgot-password" if i % 2 else "resend-verification"
            res = await client.post(f"/api/auth/{path}", json={"email": f"nobody_{uuid.uuid4().hex}@example.com"})
            codes.append(res.status_code)
    assert codes == [200, 200, 200, 200, 200, 429]


# --- torrent downloads ------------------------------------------------------


@pytest_asyncio.fixture
async def loopback_server():
    """Real HTTP server on 127.0.0.1; yields (port, requests, routes)."""
    requests: list[str] = []
    routes: dict[str, bytes] = {}

    async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await reader.readline()
            if line:
                path = line.decode().split(" ")[1]
                requests.append(path)
                while (await reader.readline()).strip():
                    pass
                writer.write(routes[path])
                await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1], requests, routes
    finally:
        server.close()


def _ok(body: bytes) -> bytes:
    return b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(body) + body


@pytest.fixture
def lookup_says_public(monkeypatch):
    """The hostname check passes, as when DNS answers differently on the second lookup."""
    monkeypatch.setattr(
        "backend.app.services.qbittorrent.validate_download_url",
        AsyncMock(return_value=(True, "")),
    )


@pytest.mark.asyncio
async def test_torrent_download_refuses_an_internal_peer(loopback_server, lookup_says_public):
    port, requests, routes = loopback_server
    routes["/a.torrent"] = _ok(TORRENT)

    magnet, data, err = await QBittorrentClient()._resolve_torrent_payload(f"http://127.0.0.1:{port}/a.torrent")

    assert (magnet, data) == (None, None)
    assert err
    assert requests == []


@pytest.mark.asyncio
async def test_torrent_download_still_allows_configured_prowlarr(loopback_server, monkeypatch):
    port, requests, routes = loopback_server
    routes["/dl"] = _ok(TORRENT)
    monkeypatch.setattr(settings, "PROWLARR_URL", f"http://127.0.0.1:{port}")

    _, data, err = await QBittorrentClient()._resolve_torrent_payload(f"http://127.0.0.1:{port}/dl")

    assert err is None
    assert data == TORRENT
    assert requests == ["/dl"]


@pytest.mark.asyncio
async def test_prowlarr_redirect_to_an_internal_peer_is_refused(loopback_server, lookup_says_public, monkeypatch):
    port, requests, routes = loopback_server
    monkeypatch.setattr(settings, "PROWLARR_URL", f"http://127.0.0.1:{port}")
    # Same listener under another name, so it is no longer the Prowlarr origin.
    routes["/dl"] = (
        b"HTTP/1.1 302 Found\r\nConnection: close\r\nContent-Length: 0\r\n"
        b"Location: http://localhost:%d/internal\r\n\r\n" % port
    )
    routes["/internal"] = _ok(TORRENT)

    _, data, err = await QBittorrentClient()._resolve_torrent_payload(f"http://127.0.0.1:{port}/dl")

    assert data is None
    assert err
    assert "/internal" not in requests
