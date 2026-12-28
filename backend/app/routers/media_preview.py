"""Authenticated TMDB movie/TV preview metadata & same-origin still-frame proxy (non-adult only)."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Query, Response, status

from backend.app.routers._access import user_router
from backend.app.security import get_current_session
from backend.app.services.tmdb import (
    ALLOWED_IMAGE_SIZES,
    TmdbRateLimitError,
    enforce_tmdb_rate_limit,
    fetch_tmdb_image,
    is_blocked_adult_query,
    is_valid_tmdb_filename,
    lookup_media_preview,
)

router = user_router(prefix="/api/media", tags=["Media Preview"])


@router.get("/preview")
async def get_media_preview(
    response: Response,
    title: str = Query(..., min_length=1, max_length=300),
    category: str = Query("all", max_length=32),
    session: dict = Depends(get_current_session),
) -> dict[str, Any]:
    """Return cached TMDB metadata and up to 5 still-frame filenames for a non-adult movie/TV title."""
    session_key = str(session.get("sub") or "")
    try:
        enforce_tmdb_rate_limit(session_key)
    except TmdbRateLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc

    response.headers["Cache-Control"] = "private, max-age=300"
    if is_blocked_adult_query(title, category):
        return {"found": False, "preview": None}

    preview = await lookup_media_preview(title=title, category=category)
    return {"found": preview is not None, "preview": preview}


@router.get("/preview/img/{filename}")
async def get_media_preview_image(
    filename: str,
    size: str = Query("w780"),
) -> Response:
    """Same-origin authenticated proxy for TMDB posters (w342) and still backdrops (w780, w1280)."""
    if not is_valid_tmdb_filename(filename) or size not in ALLOWED_IMAGE_SIZES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    result = await fetch_tmdb_image(filename=filename, size=size)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    data, media_type = result
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )
