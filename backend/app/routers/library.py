from fastapi import Depends, Query

from backend.app.routers._access import user_router
from backend.app.schemas import LibraryOverviewResponse
from backend.app.security import check_vault_unlocked, get_current_session
from backend.app.services.library_mirror import attach_adult_preview_tokens
from backend.app.services.library_view import load_library

router = user_router(prefix="/api/library", tags=["Media Library"])


@router.get("", response_model=LibraryOverviewResponse)
async def get_library_overview(
    refresh: bool = Query(False, description="Force a live *arr mirror sync and qBittorrent refresh."),
    session: dict = Depends(get_current_session),
):
    """Serve *arr library inventory merged with direct qBittorrent adult/movie/TV torrents."""
    vault_unlocked = check_vault_unlocked(session)
    merged = await load_library(vault_unlocked=vault_unlocked, refresh=refresh)
    return await attach_adult_preview_tokens(merged, session=session, vault_unlocked=vault_unlocked)
