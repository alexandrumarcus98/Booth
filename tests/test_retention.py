"""Retention: audit_logs and search_logs older than the configured window are pruned."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, init_db
from backend.app.models import AuditLog, SearchLog, utcnow
from backend.app.services.retention import prune_old_logs


async def _seed(tag: str, *, audit_ages: list[int], search_ages: list[int]) -> None:
    now = utcnow()
    async with AsyncSessionLocal() as db:
        for days in audit_ages:
            db.add(
                AuditLog(
                    event="retention_test", username=tag, detail=f"age={days}", created_at=now - timedelta(days=days)
                )
            )
        for days in search_ages:
            db.add(SearchLog(query=f"{tag} age={days}", created_at=now - timedelta(days=days)))
        await db.commit()


async def _remaining(tag: str) -> tuple[list[str], list[str]]:
    async with AsyncSessionLocal() as db:
        audits = (await db.execute(select(AuditLog.detail).where(AuditLog.username == tag))).scalars().all()
        searches = (await db.execute(select(SearchLog.query).where(SearchLog.query.like(f"{tag}%")))).scalars().all()
    return sorted(audits), sorted(searches)


@pytest.mark.asyncio
async def test_prune_old_logs_deletes_only_expired(monkeypatch):
    await init_db()
    monkeypatch.setattr(settings, "AUDIT_LOG_RETENTION_DAYS", 365)
    monkeypatch.setattr(settings, "SEARCH_LOG_RETENTION_DAYS", 90)
    tag = f"ret_{uuid.uuid4().hex[:8]}"
    await _seed(tag, audit_ages=[400, 10], search_ages=[100, 10])

    counts = await prune_old_logs()

    audits, searches = await _remaining(tag)
    assert audits == ["age=10"]
    assert searches == [f"{tag} age=10"]
    assert counts["audit_logs"] >= 1
    assert counts["search_logs"] >= 1


@pytest.mark.asyncio
async def test_prune_disabled_when_zero(monkeypatch):
    await init_db()
    monkeypatch.setattr(settings, "AUDIT_LOG_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "SEARCH_LOG_RETENTION_DAYS", 0)
    tag = f"ret_{uuid.uuid4().hex[:8]}"
    await _seed(tag, audit_ages=[4000], search_ages=[4000])

    counts = await prune_old_logs()

    audits, searches = await _remaining(tag)
    assert audits == ["age=4000"]
    assert searches == [f"{tag} age=4000"]
    assert counts["audit_logs"] == 0
    assert counts["search_logs"] == 0
    assert "release_cache" in counts
