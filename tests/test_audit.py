"""Unit tests for the audit service (backend/app/services/audit.py)."""

from __future__ import annotations

import logging
import re

import pytest
from sqlalchemy import select

from backend.app.database import AsyncSessionLocal, init_db
from backend.app.models import AuditLog
from backend.app.services import audit
from backend.app.services.audit import audit_detail, audit_event, title_sha


def test_audit_detail_sanitises_values():
    assert audit_detail(a="x y", b="k=v", c=None, d="z" * 200) == "a=x_y b=k_v d=" + "z" * 120


def test_audit_detail_flattens_newlines_and_bools():
    assert audit_detail(reason="bad\ncreds", ok=False) == "reason=bad_creds ok=false"


def test_title_sha_is_stable_16_hex():
    first = title_sha("Some.Movie.2024.1080p")
    assert re.fullmatch(r"[0-9a-f]{16}", first)
    assert title_sha("Some.Movie.2024.1080p") == first
    assert title_sha("Other.Movie") != first


@pytest.mark.asyncio
async def test_audit_event_writes_row():
    await init_db()
    await audit_event("unit_test_write", username="u1", user_id=None, detail="a=1", is_adult=True)
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(AuditLog).where(AuditLog.event == "unit_test_write"))).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.username == "u1"
    assert row.detail == "a=1"
    assert row.is_adult is True


@pytest.mark.asyncio
async def test_audit_event_swallows_db_errors(monkeypatch, caplog):
    class _BrokenSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def add(self, _obj):
            pass

        async def commit(self):
            raise RuntimeError("database is locked")

    monkeypatch.setattr(audit, "AsyncSessionLocal", lambda: _BrokenSession())
    with caplog.at_level(logging.WARNING, logger="muuvies.audit"):
        result = await audit_event("unit_test_broken")
    assert result is None
    assert any("unit_test_broken" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_audit_failure_log_hides_adult_event_names(monkeypatch, caplog):
    class _BrokenSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def add(self, _obj):
            pass

        async def commit(self):
            raise RuntimeError("database is locked")

    monkeypatch.setattr(audit, "AsyncSessionLocal", lambda: _BrokenSession())
    with caplog.at_level(logging.WARNING, logger="muuvies.audit"):
        await audit_event("vault_expired", username="someone", is_adult=True)
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "audit write failed" in messages
    assert "vault" not in messages.lower()
    assert "someone" not in messages
