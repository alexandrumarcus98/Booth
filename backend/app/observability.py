"""Optional Sentry error and latency observability with strict privacy scrubbing."""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration

from backend.app.services.adult_preview import get_preview_privacy_hosts

logger = logging.getLogger("muuvies.observability")

_request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")


def get_request_id() -> str:
    """Return the active HTTP request ID for the current async context."""
    return _request_id_ctx.get()


def set_request_id(request_id: str) -> Any:
    """Bind ``request_id`` into the current async context and return the reset token."""
    return _request_id_ctx.set(request_id)


def reset_request_id(token: Any) -> None:
    """Restore the previous request ID context value."""
    _request_id_ctx.reset(token)


class JsonLogFormatter(logging.Formatter):
    """Render log records as single-line JSON with active request_id."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": get_request_id(),
            "message": record.getMessage(),
        }
        http = getattr(record, "http", None)
        if isinstance(http, dict):
            payload["http"] = http
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_structured_logging(level: int = logging.INFO) -> None:
    """Attach JsonLogFormatter to root stream handlers without clobbering pytest caplog."""
    root = logging.getLogger()
    if root.level == logging.NOTSET or root.level > level:
        root.setLevel(level)

    formatter = JsonLogFormatter()
    stream_handlers = [
        h for h in root.handlers if isinstance(h, logging.StreamHandler) and type(h).__name__ != "LogCaptureHandler"
    ]
    if not stream_handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        root.addHandler(handler)
    else:
        for handler in stream_handlers:
            handler.setFormatter(formatter)

    # Keep httpx/httpcore at WARNING so upstream Adult Vault URLs are never logged at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


_SENSITIVE_HEADERS = frozenset(
    {
        "cookie",
        "set-cookie",
        "authorization",
        "x-api-key",
        "x-vault-pin",
        "x-csrftoken",
    }
)

_SENSITIVE_FIELD_FRAGMENTS = (
    "api_key",
    "apikey",
    "password",
    "secret",
    "token",
    "vault_pin",
    "pin",
    "cookie",
    "fernet",
    "sentry_dsn",
    "dsn",
)


def _is_vault_or_adult_payload(raw_value: Any) -> bool:
    """Detect whether text/mapping references Adult Vault routes, adult categories, or preview hosts."""
    if raw_value is None:
        return False
    if isinstance(raw_value, str):
        lowered = raw_value.lower()
        if "/api/vault" in lowered:
            return True
        if '"category": "adult"' in lowered or '"category":"adult"' in lowered:
            return True
        if "category=adult" in lowered:
            return True
        return any(host in lowered for host in get_preview_privacy_hosts())
    if isinstance(raw_value, dict):
        cat = str(raw_value.get("category", "")).strip().lower()
        if cat == "adult":
            return True
        return any(_is_vault_or_adult_payload(v) for v in raw_value.values())
    if isinstance(raw_value, (list, tuple)):
        return any(_is_vault_or_adult_payload(item) for item in raw_value)
    return False


def _scrub_mapping(obj: Any) -> Any:
    """Recursively redact secrets and cookies inside Sentry event dictionaries."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            key_lower = str(k).lower()
            if key_lower in _SENSITIVE_HEADERS or any(frag in key_lower for frag in _SENSITIVE_FIELD_FRAGMENTS):
                cleaned[k] = "[Filtered]"
            else:
                cleaned[k] = _scrub_mapping(v)
        return cleaned
    if isinstance(obj, list):
        return [_scrub_mapping(item) for item in obj]
    return obj


def scrub_sentry_event(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Strip PII, session cookies, decrypted secrets, and drop Adult Vault events."""
    req = event.get("request")
    if isinstance(req, dict):
        url = str(req.get("url", ""))
        query_string = str(req.get("query_string", ""))
        data = req.get("data")
        if (
            _is_vault_or_adult_payload(url)
            or _is_vault_or_adult_payload(query_string)
            or _is_vault_or_adult_payload(data)
        ):
            return None

        req.pop("cookies", None)
        headers = req.get("headers")
        if isinstance(headers, dict):
            req["headers"] = {
                k: ("[Filtered]" if str(k).lower() in _SENSITIVE_HEADERS else v) for k, v in headers.items()
            }
        if data is not None:
            if isinstance(data, str):
                try:
                    parsed = json.loads(data)
                    if _is_vault_or_adult_payload(parsed):
                        return None
                    req["data"] = json.dumps(_scrub_mapping(parsed))
                except Exception as exc:
                    logging.getLogger("muuvies.observability").debug("Sentry data scrub parse skipped: %s", exc)
            else:
                req["data"] = _scrub_mapping(data)

    transaction = str(event.get("transaction", ""))
    if _is_vault_or_adult_payload(transaction):
        return None

    # Scrub breadcrumbs (drop vault/adult/preview-host breadcrumbs, redact headers)
    breadcrumbs = event.get("breadcrumbs")
    if isinstance(breadcrumbs, dict) and isinstance(breadcrumbs.get("values"), list):
        filtered_crumbs = []
        for crumb in breadcrumbs["values"]:
            if not isinstance(crumb, dict):
                continue
            crumb_data = crumb.get("data")
            if _is_vault_or_adult_payload(crumb):
                continue
            if isinstance(crumb_data, dict):
                crumb = {**crumb, "data": _scrub_mapping(crumb_data)}
            filtered_crumbs.append(crumb)
        breadcrumbs["values"] = filtered_crumbs

    for section in ("extra", "contexts", "tags"):
        if isinstance(event.get(section), dict):
            event[section] = _scrub_mapping(event[section])

    # Strip frame-local variables from exception tracebacks so background Adult/Whisparr errors never leak titles/paths.
    exc_section = event.get("exception")
    if isinstance(exc_section, dict) and isinstance(exc_section.get("values"), list):
        for exc_val in exc_section["values"]:
            if not isinstance(exc_val, dict):
                continue
            st = exc_val.get("stacktrace")
            if isinstance(st, dict) and isinstance(st.get("frames"), list):
                for frame in st["frames"]:
                    if isinstance(frame, dict):
                        frame.pop("vars", None)

    return event


def scrub_sentry_transaction(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Apply identical Vault & PII scrubbing to Sentry performance transactions."""
    return scrub_sentry_event(event, hint)


def init_sentry(dsn: str | None) -> bool:
    """Initialize Sentry FastAPI SDK if a non-empty DSN is provided; otherwise no-op."""
    cleaned_dsn = (dsn or "").strip()
    if not cleaned_dsn:
        return False

    from sentry_sdk.consts import DEFAULT_OPTIONS

    init_kwargs: dict[str, Any] = {
        "dsn": cleaned_dsn,
        "traces_sample_rate": 0.2,
        "before_send": scrub_sentry_event,
        "integrations": [
            StarletteIntegration(),
            FastApiIntegration(),
        ],
    }
    if "send_default_pii" in DEFAULT_OPTIONS and "data_collection" not in DEFAULT_OPTIONS:
        init_kwargs["send_default_pii"] = False
    if "include_local_variables" in DEFAULT_OPTIONS:
        init_kwargs["include_local_variables"] = False
    if "before_send_transaction" in DEFAULT_OPTIONS:
        init_kwargs["before_send_transaction"] = scrub_sentry_transaction
    elif "before_send_span" in DEFAULT_OPTIONS:
        init_kwargs["before_send_span"] = scrub_sentry_transaction

    sentry_sdk.init(**init_kwargs)
    logger.info("Sentry observability initialized (traces_sample_rate=0.2)")
    return True
