"""Single-title endpoint: GET /api/title/{title_id}."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.database import get_db
from backend.app.models import User
from backend.app.routers._access import user_router
from backend.app.schemas import TitleResponse
from backend.app.security import check_vault_unlocked, get_current_session
from backend.app.services.title_page import build_title

router = user_router(prefix="/api/title", tags=["Titles"])

NOT_FOUND_DETAIL = "We can't find that title."
_NO_STORE_HEADERS = {"Cache-Control": "private, no-store"}


@router.get("/{title_id}", response_model=TitleResponse)
async def get_title(
    title_id: str,
    response: Response,
    session: dict = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
):
    """Return one title's saved facts, colour, progress, and playable copies."""
    username = str(session.get("sub") or "")
    user = (await db.execute(select(User).where(User.username == username))).scalars().first()
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    title = await build_title(
        title_id,
        vault_unlocked=check_vault_unlocked(session),
        user_id=int(user.id),
        db=db,
    )
    if title is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": NOT_FOUND_DETAIL},
            headers=_NO_STORE_HEADERS,
        )
    response.headers["Cache-Control"] = "private, no-store"
    return title
