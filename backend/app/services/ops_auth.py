"""Loopback bearer-token authentication for the machine-to-machine /api/ops/v1 API."""

from __future__ import annotations

import hashlib
import hmac

from fastapi import HTTPException, Request, status

from backend.app.config import settings

# Any of these headers indicates the request traversed a reverse proxy (e.g. Caddy).
_PROXY_HEADERS: tuple[str, ...] = (
    "x-forwarded-for",
    "x-real-ip",
    "forwarded",
    "via",
)


def _sha256_digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


def require_ops_token(request: Request) -> None:
    """Enforce loopback-only bearer authentication for /api/ops/v1/*.

    Returns 404 (never 401/403) when the token is unset, any reverse-proxy header
    is present, or the bearer token is missing or invalid so the surface is never
    advertised.
    """
    expected = (settings.OPS_API_TOKEN or "").strip()
    if not expected:
        raise _not_found()

    if any(header in request.headers for header in _PROXY_HEADERS):
        raise _not_found()

    auth_header = request.headers.get("authorization") or ""
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise _not_found()

    presented = parts[1].strip()
    if not presented:
        raise _not_found()

    if not hmac.compare_digest(_sha256_digest(presented), _sha256_digest(expected)):
        raise _not_found()

    request.state.log_user = "ops-agent"
