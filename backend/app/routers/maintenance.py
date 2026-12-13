"""Maintenance Watchdog, Prowlarr Health Triage, and Blacklist/Re-Search Router."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, Query, Request
from pydantic import BaseModel

from backend.app.ai_assistant import ai_assistant
from backend.app.routers._access import user_router
from backend.app.security import (
    check_vault_unlocked,
    get_current_session,
    require_admin,
)
from backend.app.services.arr_blacklist import (
    _SERVICE_CLIENTS,
    BlacklistResearchRequest,
    perform_blacklist_research,
)
from backend.app.services.audit import audit_detail, audit_event
from backend.app.services.watchdog import collect_maintenance_status

__all__ = ["_SERVICE_CLIENTS", "BlacklistResearchRequest", "router"]

router = user_router(prefix="/api/maintenance", tags=["Maintenance & Watchdog"])


class AiTriageRequest(BaseModel):
    refresh: bool = False
    report: dict[str, Any] | None = None


def _redact_maintenance_for_non_admin(report: dict[str, Any]) -> dict[str, Any]:
    """Strip internal filesystem paths and tracker announce URLs for non-admin callers."""
    redacted = dict(report)
    redacted["stalled_torrents"] = [{**t, "tracker": ""} for t in (report.get("stalled_torrents") or [])]
    redacted["heavy_files"] = [{**hf, "file_path": ""} for hf in (report.get("heavy_files") or [])]
    redacted["duplicates"] = [
        {
            **grp,
            "items": [{**it, "file_path": ""} for it in (grp.get("items") or [])],
        }
        for grp in (report.get("duplicates") or [])
    ]
    return redacted


@router.get("/status")
async def get_maintenance_status(
    refresh: bool = Query(False),
    vault: bool | None = Query(None),  # Hint only; session state is authoritative
    session: dict = Depends(get_current_session),
) -> dict[str, Any]:
    """Return cached (120s TTL) or fresh watchdog, indexer, and duplicate audit snapshot."""
    vault_unlocked = check_vault_unlocked(session)
    report = await collect_maintenance_status(
        vault_unlocked=vault_unlocked,
        force_refresh=refresh,
    )
    if session.get("role") != "admin":
        return _redact_maintenance_for_non_admin(report)
    return report


@router.post("/blacklist-research")
async def blacklist_and_research_queue_item(
    payload: BlacklistResearchRequest,
    request: Request,
    session: dict = Depends(require_admin),
) -> dict[str, Any]:
    """Remove & blocklist a broken *arr queue entry and trigger an immediate replacement search."""
    return await perform_blacklist_research(
        payload=payload,
        vault_unlocked=check_vault_unlocked(session),
        actor=session.get("sub") or None,
        request=request,
    )


@router.post("/ai-triage")
async def run_ai_maintenance_triage(
    request: Request,
    payload: AiTriageRequest | None = None,
    session: dict = Depends(get_current_session),
) -> dict[str, Any]:
    """On-demand AI diagnostic explanation & action plan over current maintenance alerts."""
    vault_unlocked = check_vault_unlocked(session)
    req = payload or AiTriageRequest()
    await audit_event(
        "ai_triage",
        request=request,
        username=session.get("sub") or None,
        detail=audit_detail(refresh=bool(req.refresh), report_supplied=req.report is not None),
    )
    report = (
        req.report
        if req.report is not None
        else await collect_maintenance_status(
            vault_unlocked=vault_unlocked,
            force_refresh=req.refresh,
        )
    )
    return await ai_assistant.diagnose_maintenance_issues(report)
