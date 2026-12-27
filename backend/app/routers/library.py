import asyncio

from fastapi import Depends, Query

from backend.app.routers._access import user_router
from backend.app.schemas import LibraryOverviewResponse
from backend.app.security import check_vault_unlocked, get_current_session
from backend.app.services.library_mirror import (
    attach_adult_preview_tokens,
    attach_direct_movie_posters,
    get_last_good_qbit_torrents,
    get_library_overview_from_mirror,
    merge_qbit_torrents_into_library,
    remember_qbit_torrents,
    sync_library_mirror,
)
from backend.app.services.qbittorrent import qb_client
from backend.app.services.vault_covers import attach_vault_covers

router = user_router(prefix="/api/library", tags=["Media Library"])


@router.get("", response_model=LibraryOverviewResponse)
async def get_library_overview(
    refresh: bool = Query(False, description="Force a live *arr mirror sync and qBittorrent refresh."),
    session: dict = Depends(get_current_session),
):
    """Serve *arr library inventory merged with direct qBittorrent adult/movie/TV torrents."""
    vault_unlocked = check_vault_unlocked(session)
    if refresh:
        await sync_library_mirror()
    overview = await get_library_overview_from_mirror(vault_unlocked=vault_unlocked)
    qb_ok, live_torrents = await qb_client.get_queue_with_status(filter_status="all", force_refresh=refresh)
    qbit_stale = False
    torrents: list[object] = list(live_torrents)
    if qb_ok:
        remember_qbit_torrents(live_torrents)
    else:
        cached = get_last_good_qbit_torrents()
        if cached:
            torrents = list(cached)
            qbit_stale = True
    merged = merge_qbit_torrents_into_library(
        overview,
        torrents,
        vault_unlocked=vault_unlocked,
        qbit_stale=qbit_stale,
    )
    merged = await attach_direct_movie_posters(merged)
    merged = await asyncio.to_thread(attach_vault_covers, merged, vault_unlocked)
    return await attach_adult_preview_tokens(merged, session=session, vault_unlocked=vault_unlocked)
