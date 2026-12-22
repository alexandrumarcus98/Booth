from fastapi import Depends, HTTPException, Request, status

from backend.app.routers._access import user_router
from backend.app.schemas import QueueActionRequest, QueueActionResponse, TorrentQueueItem
from backend.app.security import (
    check_vault_unlocked,
    get_current_session,
    require_admin,
)
from backend.app.services.qbittorrent import (
    format_bytes,
    format_eta,
    format_speed,
    qb_client,
)
from backend.app.services.queue_actions import (
    _TORRENT_HASH_RE,
    get_visible_torrents,
    perform_queue_action,
)
from backend.app.services.queue_safety import queue_warnings
from backend.app.services.upstream_types import QBitTorrentInfo

__all__ = ["_TORRENT_HASH_RE", "qb_client", "router"]

router = user_router(prefix="/api/queue", tags=["Download Queue"])


async def _get_visible_torrents(session: dict) -> list[QBitTorrentInfo]:
    """Return queue entries visible to the caller, hiding adult items while locked."""
    return await get_visible_torrents(vault_unlocked=check_vault_unlocked(session))


@router.get("", response_model=list[TorrentQueueItem])
async def get_download_queue(
    session: dict = Depends(get_current_session),
):
    visible_torrents = await _get_visible_torrents(session)
    warnings = await queue_warnings(visible_torrents)

    items = []
    for t in visible_torrents:
        category = t.get("category", "") or "default"

        size = t.get("size", 0)
        progress = round(t.get("progress", 0.0) * 100.0, 1)
        dl_speed = t.get("dlspeed", 0)
        up_speed = t.get("upspeed", 0)
        eta = t.get("eta", 8640000)

        items.append(
            TorrentQueueItem(
                hash=t.get("hash", ""),
                name=t.get("name", "Unknown"),
                size=size,
                size_formatted=format_bytes(size),
                progress=progress,
                download_speed=dl_speed,
                upload_speed=up_speed,
                download_speed_formatted=format_speed(dl_speed),
                upload_speed_formatted=format_speed(up_speed),
                eta_seconds=eta,
                eta_formatted=format_eta(eta),
                state=t.get("state", "paused"),
                category=category,
                seeds=t.get("num_seeds", 0),
                peers=t.get("num_leechs", 0),
                streaming=bool(t.get("seq_dl")) and bool(t.get("f_l_piece_prio")),
                file_warning=warnings.get(t.get("hash", "")),
            )
        )

    return items


@router.post("/action", response_model=QueueActionResponse)
async def queue_action(
    payload: QueueActionRequest,
    request: Request,
    session: dict = Depends(require_admin),
):
    if payload.action == "delete" and payload.delete_files and session.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Deleting torrent data files from disk requires administrator privileges.",
        )

    return await perform_queue_action(
        action=payload.action,
        hashes=payload.hashes,
        delete_files=payload.delete_files,
        vault_unlocked=check_vault_unlocked(session),
        actor=session.get("sub") or None,
        request=request,
    )
