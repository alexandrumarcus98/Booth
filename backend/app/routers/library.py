from fastapi import Depends

from backend.app.routers._access import user_router
from backend.app.schemas import LibraryOverviewResponse
from backend.app.security import check_vault_unlocked, get_current_session
from backend.app.services.library_mirror import (
    attach_adult_preview_tokens,
    get_library_overview_from_mirror,
    merge_qbit_torrents_into_library,
)
from backend.app.services.qbittorrent import qb_client

router = user_router(prefix="/api/library", tags=["Media Library"])


@router.get("", response_model=LibraryOverviewResponse)
async def get_library_overview(
    session: dict = Depends(get_current_session),
):
    """Serve *arr library inventory merged with direct qBittorrent adult/movie torrents."""
    vault_unlocked = check_vault_unlocked(session)
    overview = await get_library_overview_from_mirror(vault_unlocked=vault_unlocked)
    torrents = await qb_client.get_queue(filter_status="all")
    merged = merge_qbit_torrents_into_library(overview, torrents, vault_unlocked=vault_unlocked)
    return await attach_adult_preview_tokens(merged, session=session, vault_unlocked=vault_unlocked)
