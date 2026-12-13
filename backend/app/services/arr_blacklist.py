"""Shared *arr queue blacklist & replacement search service for admin and ops routes."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.app.services.arr_client import (
    ArrClient,
    radarr_client,
    sonarr_client,
    whisparr_client,
)
from backend.app.services.audit import audit_detail, audit_event
from backend.app.services.watchdog import clear_watchdog_cache

_SERVICE_CLIENTS: dict[str, ArrClient] = {
    "radarr": radarr_client,
    "sonarr": sonarr_client,
    "whisparr": whisparr_client,
}


class BlacklistResearchRequest(BaseModel):
    service: str = Field(..., min_length=3, max_length=20)
    queue_id: int = Field(..., ge=1)
    remove_from_client: bool = True
    blocklist: bool = True
    search_again: bool = True
    media_id: int | None = None
    episode_ids: list[int] | None = None


async def perform_blacklist_research(
    *,
    payload: BlacklistResearchRequest,
    vault_unlocked: bool,
    actor: str | None,
    request: Request,
) -> dict[str, Any]:
    """Remove & blocklist a broken *arr queue entry and trigger an immediate replacement search."""
    svc = payload.service.strip().lower()
    if svc not in _SERVICE_CLIENTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported service; expected radarr, sonarr, or whisparr.",
        )
    if svc == "whisparr" and not vault_unlocked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not Found",
        )

    client = _SERVICE_CLIENTS[svc]
    media_id = payload.media_id
    episode_ids = list(payload.episode_ids or [])

    if payload.search_again and media_id is None and not episode_ids:
        queue_items = await client.get_queue()
        matched = next(
            (q for q in queue_items if int(q.get("id") or 0) == int(payload.queue_id)),
            None,
        )
        if matched:
            raw_media_id = matched.get("movieId") if matched.get("movieId") is not None else matched.get("seriesId")
            if raw_media_id is not None:
                media_id = int(raw_media_id)
            if matched.get("episodeId") is not None:
                episode_ids = [int(matched["episodeId"])]

    deleted_ok, del_err = await client.delete_queue_item(
        queue_id=payload.queue_id,
        remove_from_client=payload.remove_from_client,
        blocklist=payload.blocklist,
    )
    await audit_event(
        "blacklist_research",
        request=request,
        username=actor,
        detail=audit_detail(
            service=svc,
            queue_id=payload.queue_id,
            blocklist=bool(payload.blocklist),
            search_again=bool(payload.search_again),
            ok=bool(deleted_ok),
        ),
        is_adult=svc == "whisparr",
    )
    if not deleted_ok:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=del_err or "Failed deleting *arr queue entry.",
        )

    search_triggered = False
    search_msg: str | None = None
    if payload.search_again:
        search_triggered, search_msg = await client.trigger_search(
            media_id=int(media_id) if media_id is not None else None,
            episode_ids=episode_ids or None,
        )

    clear_watchdog_cache()
    return {
        "ok": True,
        "service": svc,
        "queue_id": payload.queue_id,
        "blocklisted": payload.blocklist,
        "search_triggered": search_triggered,
        "message": search_msg or f"Blocklisted queue #{payload.queue_id} on {svc} and triggered replacement search.",
    }
