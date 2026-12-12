import json
import logging

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app.main import app
from backend.app.observability import JsonLogFormatter, reset_request_id, set_request_id


def test_json_log_formatter_includes_request_id():
    formatter = JsonLogFormatter()
    token = set_request_id("req-abc-123")
    try:
        record = logging.LogRecord(
            name="muuvies.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello %s",
            args=("world",),
            exc_info=None,
        )
        parsed = json.loads(formatter.format(record))
        assert parsed["level"] == "INFO"
        assert parsed["logger"] == "muuvies.test"
        assert parsed["request_id"] == "req-abc-123"
        assert parsed["message"] == "hello world"
        assert "ts" in parsed
    finally:
        reset_request_id(token)


@pytest.mark.asyncio
async def test_request_id_header_generated_and_propagated():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res_auto = await client.get("/api/health")
        assert res_auto.status_code == 200
        auto_id = res_auto.headers.get("X-Request-ID")
        assert auto_id and len(auto_id) >= 8

        res_echo = await client.get("/api/health", headers={"X-Request-ID": "trace-custom-42"})
        assert res_echo.status_code == 200
        assert res_echo.headers.get("X-Request-ID") == "trace-custom-42"


def test_scrub_log_path_redacts_stream_and_vault_tokens():
    from backend.app.middleware.request_id import _scrub_log_path

    assert _scrub_log_path("/api/stream/file/secret-tok") == "/api/stream/file/[REDACTED]"
    assert _scrub_log_path("/api/stream/hls/secret-tok/index.m3u8") == "/api/stream/hls/[REDACTED]"
    assert _scrub_log_path("/api/vault/x/preview/secret-tok") == "/api/vault/x/[REDACTED]"
    assert _scrub_log_path("/api/health") == "/api/health"


# --- structured request logging (P5) ------------------------------------------


def _http_records(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "muuvies.http"]


async def _user_cookie() -> tuple[str, dict[str, str]]:
    import uuid

    from backend.app.config import settings
    from backend.app.database import AsyncSessionLocal, init_db
    from backend.app.models import User
    from backend.app.security import create_session_token, hash_secret

    await init_db()
    name = f"log_{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as db:
        db.add(
            User(
                username=name,
                email=f"{name}@example.com",
                password_hash=hash_secret("not-used-1"),
                role="user",
                is_active=True,
                token_version=1,
            )
        )
        await db.commit()
    token = create_session_token(name, role="user", ver=1)
    return name, {"Cookie": f"{settings.COOKIE_NAME}={token}"}


@pytest.mark.asyncio
async def test_request_log_uses_route_template_and_redacts(caplog):
    secret = "SECRETTOKEN1234567890"  # noqa: S105 - fake stream token
    with caplog.at_level(logging.INFO, logger="muuvies.http"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.get(f"/api/stream/file/{secret}")
            await client.get(f"/api/stream/hls/{secret}/index.m3u8")
    records = _http_records(caplog)
    assert len(records) == 2
    formatter = JsonLogFormatter()
    for record in records:
        assert secret not in record.getMessage()
        assert secret not in formatter.format(record)
        http = record.http  # type: ignore[attr-defined]
        assert secret not in json.dumps(http)
        assert "{token}" in http["route"]
        assert http["method"] == "GET"
        assert isinstance(http["status"], int)
        assert isinstance(http["duration_ms"], float)


@pytest.mark.asyncio
async def test_request_log_unmatched_route_falls_back_to_scrubbed_path(caplog):
    with caplog.at_level(logging.INFO, logger="muuvies.http"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.get("/api/vault/x/preview/SECRETTOKEN999/extra/more")
    record = _http_records(caplog)[-1]
    assert "SECRETTOKEN999" not in JsonLogFormatter().format(record)


@pytest.mark.asyncio
async def test_request_log_includes_user(caplog, monkeypatch):
    from backend.app.config import settings

    monkeypatch.setattr(settings, "REQUEST_LOG_SAMPLE_QUIET", 1)
    name, headers = await _user_cookie()
    with caplog.at_level(logging.INFO, logger="muuvies.http"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get("/api/vault/status", headers=headers)
            anon = await client.get("/api/health")
    assert r.status_code == 200 and anon.status_code == 200
    records = _http_records(caplog)
    assert records[0].http["user"] == name  # type: ignore[attr-defined]
    assert records[0].http["route"] == "/api/vault/status"  # type: ignore[attr-defined]
    assert records[1].http["user"] is None  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_quiet_endpoint_sampled(caplog, monkeypatch):
    from backend.app.config import settings

    monkeypatch.setattr(settings, "REQUEST_LOG_SAMPLE_QUIET", 0)
    _name, headers = await _user_cookie()
    with caplog.at_level(logging.INFO, logger="muuvies.http"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for _ in range(5):
                assert (await client.get("/api/vault/status", headers=headers)).status_code == 200
            assert _http_records(caplog) == []
            anon = await client.get("/api/vault/status")
            assert anon.status_code >= 400  # 401, or the vault's stealth 404
    records = _http_records(caplog)
    assert len(records) == 1
    assert records[0].http["status"] == anon.status_code  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_quiet_endpoint_sample_rate(caplog, monkeypatch):
    from backend.app.config import settings

    monkeypatch.setattr(settings, "REQUEST_LOG_SAMPLE_QUIET", 3)
    _name, headers = await _user_cookie()
    with caplog.at_level(logging.INFO, logger="muuvies.http"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for _ in range(9):
                await client.get("/api/vault/status", headers=headers)
    assert len(_http_records(caplog)) == 3


def test_json_formatter_merges_http_fields():
    record = logging.LogRecord("muuvies.http", logging.INFO, __file__, 1, "GET /x -> 200", None, None)
    record.http = {"method": "GET", "route": "/x", "status": 200, "duration_ms": 1.5, "user": "u"}
    parsed = json.loads(JsonLogFormatter().format(record))
    assert parsed["http"] == {"method": "GET", "route": "/x", "status": 200, "duration_ms": 1.5, "user": "u"}
