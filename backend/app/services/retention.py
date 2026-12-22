"""Daily pruning of audit_logs and search_logs past their retention window."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import delete

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal
from backend.app.models import AuditLog, SearchLog, utcnow
from backend.app.services.release_cache import prune_release_cache

logger = logging.getLogger("muuvies.retention")


async def prune_old_logs(now: datetime | None = None) -> dict[str, int]:
    """Delete rows older than *_RETENTION_DAYS (0 disables that table) and prune release_cache."""
    current = now or utcnow()
    counts = {"audit_logs": 0, "search_logs": 0, "release_cache": 0}
    windows = (
        ("audit_logs", AuditLog, int(settings.AUDIT_LOG_RETENTION_DAYS or 0)),
        ("search_logs", SearchLog, int(settings.SEARCH_LOG_RETENTION_DAYS or 0)),
    )
    async with AsyncSessionLocal() as db:
        for name, model, days in windows:
            if days <= 0:
                continue
            cutoff = current - timedelta(days=days)
            result = await db.execute(delete(model).where(model.created_at < cutoff))
            counts[name] = int(getattr(result, "rowcount", 0) or 0)
        await db.commit()
    counts["release_cache"] = await prune_release_cache(now=current)
    logger.info(
        "log retention pruned audit_logs=%d search_logs=%d release_cache=%d",
        counts["audit_logs"],
        counts["search_logs"],
        counts["release_cache"],
    )
    return counts


async def run_retention_loop(interval_seconds: int = 86400) -> None:
    """Supervised daily retention loop (first run 5 minutes after startup)."""
    from backend.app.services.loop_supervisor import supervise_loop

    await supervise_loop(
        "log_retention",
        prune_old_logs,
        interval_seconds=max(3600, int(interval_seconds)),
        initial_delay_seconds=300.0,
    )
