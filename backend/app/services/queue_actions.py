"""Shared qBittorrent queue-action service used by both admin and loopback ops routes."""

from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException, Request, status

from backend.app.services.audit import audit_detail, audit_event
from backend.app.services.cache import queue_cache, telemetry_cache
from backend.app.services.qbittorrent import qb_client
from backend.app.services.upstream_types import QBitTorrentInfo
from backend.app.services.vault_rules import is_adult_torrent

_TORRENT_HASH_RE = re.compile(r"\A(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


async def get_visible_torrents(*, vault_unlocked: bool) -> list[QBitTorrentInfo]:
    """Return queue entries visible for the caller's vault state."""
    raw_torrents = await qb_client.get_queue(filter_status="all")
    if vault_unlocked:
        return raw_torrents
    return [t for t in raw_torrents if not is_adult_torrent(t)]


async def perform_queue_action(
    *,
    action: str,
    hashes: list[str],
    delete_files: bool,
    vault_unlocked: bool,
    actor: str | None,
    request: Request,
) -> dict[str, Any]:
    """Validate hashes, enforce vault visibility, control qBittorrent, audit, and clear caches."""
    if not hashes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No torrent hashes provided",
        )

    dedup_hashes = list(dict.fromkeys(hashes))
    if any(h.lower() == "all" or not _TORRENT_HASH_RE.fullmatch(h) for h in dedup_hashes):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid torrent hash; expected 40- or 64-character lowercase hex.",
        )

    visible_torrents = await get_visible_torrents(vault_unlocked=vault_unlocked)
    visible_hashes = {str(t.get("hash", "")).lower() for t in visible_torrents if t.get("hash")}
    if any(h not in visible_hashes for h in dedup_hashes):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more torrents not found in queue",
        )

    success = await qb_client.control_torrents(
        action=action,
        hashes=dedup_hashes,
        delete_files=delete_files,
    )

    acted = set(dedup_hashes)
    await audit_event(
        "queue_action",
        request=request,
        username=actor,
        detail=audit_detail(
            action=action,
            count=len(dedup_hashes),
            delete_files=bool(delete_files),
            ok=bool(success),
        ),
        is_adult=any(is_adult_torrent(t) for t in visible_torrents if str(t.get("hash", "")).lower() in acted),
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to execute '{action}' on selected torrents",
        )

    queue_cache.clear()
    telemetry_cache.clear()
    return {"success": True, "action": action, "count": len(dedup_hashes)}
