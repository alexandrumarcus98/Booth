"""Append-only security audit trail.

``audit_event`` writes each row in its own short-lived DB session so that:

* events on failure paths survive the request session being rolled back when the
  route raises ``HTTPException``;
* routes without a ``get_db`` dependency (queue, maintenance) can still audit;
* an audit write failure is logged and never breaks the request.

Never pass secrets (passwords, PINs, API keys, tokens, setting values) or release /
media titles into ``detail``; use ``title_sha`` for titles.
"""

from __future__ import annotations

import hashlib
import logging
import time

from fastapi import Request

from backend.app.database import AsyncSessionLocal
from backend.app.models import AuditLog

logger = logging.getLogger("muuvies.audit")

_MAX_VALUE_LEN = 120


def _clean_value(value: object) -> str:
    text = ("true" if value else "false") if isinstance(value, bool) else str(value)
    cleaned = "".join("_" if (ch.isspace() or ch == "=") else ch for ch in text)
    return cleaned[:_MAX_VALUE_LEN]


def audit_detail(**fields: object) -> str:
    """Build a ``key=value`` detail string; ``None`` values are skipped."""
    return " ".join(f"{key}={_clean_value(val)}" for key, val in fields.items() if val is not None)


# (key, window index) pairs already audited; bounds DB writes during floods (single worker).
_window_seen: set[tuple[str, int]] = set()
_WINDOW_SEEN_MAX = 4096


def first_in_window(key: str, window_seconds: int = 300) -> bool:
    """True only for the first call per ``key`` in each ``window_seconds`` bucket."""
    bucket = int(time.time()) // max(1, int(window_seconds))
    marker = (key, bucket)
    if marker in _window_seen:
        return False
    if len(_window_seen) >= _WINDOW_SEEN_MAX:
        _window_seen.clear()
    _window_seen.add(marker)
    return True


def title_sha(title: str) -> str:
    """Stable, non-reversible 16-hex fingerprint for a release/media title."""
    return hashlib.sha256((title or "").encode("utf-8")).hexdigest()[:16]


async def audit_event(
    event: str,
    *,
    request: Request | None = None,
    username: str | None = None,
    user_id: int | None = None,
    detail: str = "",
    is_adult: bool = False,
) -> None:
    """Persist one audit row in an independent session. Never raises."""
    try:
        ip_address: str | None = None
        if request is not None:
            from backend.app.security import get_client_ip

            ip_address = get_client_ip(request)
        async with AsyncSessionLocal() as db:
            db.add(
                AuditLog(
                    user_id=user_id,
                    username=username,
                    event=event,
                    detail=detail,
                    ip_address=ip_address,
                    is_adult=is_adult,
                )
            )
            await db.commit()
    except Exception as exc:
        # Never name Vault events in logs (they reach Sentry breadcrumbs and container logs).
        logger.warning("audit write failed for event %s: %s", "[adult]" if is_adult else event, type(exc).__name__)
