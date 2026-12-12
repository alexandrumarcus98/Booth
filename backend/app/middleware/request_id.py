"""Pure ASGI middleware attaching X-Request-ID and emitting structured HTTP request logs."""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.config import settings
from backend.app.observability import reset_request_id, set_request_id

_http_logger = logging.getLogger("muuvies.http")
_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _extract_or_create_request_id(scope: Scope) -> str:
    for raw_name, raw_val in scope.get("headers") or ():
        if raw_name.lower() == b"x-request-id":
            candidate = raw_val.decode("latin-1").strip()
            if _SAFE_REQ_ID_RE.fullmatch(candidate):
                return candidate
            break
    return uuid.uuid4().hex[:16]


def _scrub_log_path(path: str) -> str:
    if path.startswith("/api/vault/x/"):
        return "/api/vault/x/[REDACTED]"
    if path.startswith("/api/adult-preview/"):
        return "/api/adult-preview/[REDACTED]"
    if path.startswith("/api/stream/file/"):
        return "/api/stream/file/[REDACTED]"
    if path.startswith("/api/stream/hls/"):
        return "/api/stream/hls/[REDACTED]"
    if path.startswith("/api/stream/subtitles/"):
        return "/api/stream/subtitles/[REDACTED]"
    return path


# Endpoints the frontend polls every few seconds: successes are sampled, errors always logged.
_QUIET_ROUTES = frozenset(
    {
        ("GET", "/api/telemetry"),
        ("GET", "/api/queue"),
        ("GET", "/api/vault/status"),
        ("POST", "/api/playback/progress"),
    }
)
_quiet_counter = 0


def _route_template(scope: Scope) -> str:
    """Matched route template (e.g. /api/stream/file/{token}); scrubbed raw path when unmatched.

    Since FastAPI 0.16x, routes inside an included router keep their own (prefix-less)
    ``path_format`` in ``scope["route"]``. Recover the literal router prefix by finding where
    the route's own regex matches the tail of the request path; the prefix is scrubbed too.
    """
    path = str(scope.get("path") or "/")
    route = scope.get("route")
    template = getattr(route, "path_format", None)
    regex = getattr(route, "path_regex", None)
    if not isinstance(template, str) or not template or regex is None:
        return _scrub_log_path(path)
    for i, ch in enumerate(path):
        if ch == "/" and regex.match(path[i:]):
            return _scrub_log_path(path[:i]) + template if i else template
    return _scrub_log_path(path)


def _should_log(method: str, route: str, status_code: int) -> bool:
    global _quiet_counter
    if status_code >= 400 or (method, route) not in _QUIET_ROUTES:
        return True
    sample = int(settings.REQUEST_LOG_SAMPLE_QUIET or 0)
    if sample <= 0:
        return False
    _quiet_counter += 1
    return _quiet_counter % sample == 0


class RequestIDMiddleware:
    """Propagate/generate X-Request-ID, bind ContextVar, and log request completion once."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        req_id = _extract_or_create_request_id(scope)
        token = set_request_id(req_id)
        # Shared dict so auth dependencies can record the user via request.state.log_user.
        scope.setdefault("state", {})
        start = time.perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = [(k, v) for k, v in (message.get("headers") or []) if k.lower() != b"x-request-id"]
                headers.append((b"x-request-id", req_id.encode("ascii")))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            method = str(scope.get("method") or "GET")
            route = _route_template(scope)
            if _should_log(method, route, status_code):
                state = scope.get("state")
                user = state.get("log_user") if isinstance(state, dict) else None
                _http_logger.info(
                    "%s %s -> %d (%.2fms)",
                    method,
                    route,
                    status_code,
                    duration_ms,
                    extra={
                        "http": {
                            "method": method,
                            "route": route,
                            "status": status_code,
                            "duration_ms": float(duration_ms),
                            "user": user,
                        }
                    },
                )
            reset_request_id(token)
