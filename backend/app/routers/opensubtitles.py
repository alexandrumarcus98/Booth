"""OpenSubtitles search and WebVTT download for signed-in users. Adult titles never reach the upstream."""

from __future__ import annotations

import logging
import re

from fastapi import HTTPException, Query, Response, status

from backend.app.routers._access import user_router
from backend.app.schemas import SubtitleHitOut, SubtitleSearchResponse
from backend.app.services import opensubtitles as osub
from backend.app.services.search_scoring import matches_adult_marker

logger = logging.getLogger("muuvies.opensubtitles")
router = user_router(prefix="/api/subtitles", tags=["Subtitles"])

_LANG_RE = re.compile(r"\A[a-z]{2}(?:-[a-z]{2,4})?(?:,[a-z]{2}(?:-[a-z]{2,4})?){0,4}\Z")


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


@router.get("/search", response_model=SubtitleSearchResponse)
async def search_subtitles(
    tmdb_id: int | None = Query(None, ge=1),
    q: str | None = Query(None, min_length=1, max_length=200),
    season: int | None = Query(None, ge=0, le=99),
    episode: int | None = Query(None, ge=0, le=999),
    year: int | None = Query(None, ge=1888, le=2100),
    lang: str = Query("en", max_length=40),
    adult: bool = Query(False),
):
    # Adult is refused before anything else: no upstream call, and the same 404 as a locked vault.
    if adult or (q is not None and matches_adult_marker(q)):
        raise _not_found()
    if tmdb_id is None and not q:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="tmdb_id or q is required")
    languages = lang.strip().lower()
    if not _LANG_RE.fullmatch(languages):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid language list")
    if not osub.is_configured():
        return SubtitleSearchResponse(enabled=False, hits=[])
    try:
        hits = await osub.search_subtitles(
            tmdb_id=tmdb_id, query=q, season=season, episode=episode, languages=languages, year=year
        )
    except osub.OpenSubtitlesDisabled:
        return SubtitleSearchResponse(enabled=False, hits=[])
    except osub.OpenSubtitlesError as exc:
        logger.warning("OpenSubtitles search failed: %s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Subtitle search unavailable") from exc
    return SubtitleSearchResponse(
        enabled=True,
        hits=[
            SubtitleHitOut(
                file_id=h.file_id,
                language=h.language,
                release=h.release,
                downloads=h.downloads,
                hearing_impaired=h.hearing_impaired,
                ai_translated=h.ai_translated,
                fps=h.fps,
                url=f"/api/subtitles/file/{h.file_id}.vtt",
            )
            for h in hits
        ],
    )


@router.get("/file/{file_id}.vtt")
async def get_subtitle_file(file_id: int, adult: bool = Query(False)):
    if adult or file_id < 1:
        raise _not_found()
    try:
        vtt = await osub.download_vtt(file_id)
    except osub.OpenSubtitlesDisabled as exc:
        raise _not_found() from exc
    except osub.OpenSubtitlesQuota as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Subtitle download limit reached"
        ) from exc
    except osub.OpenSubtitlesError as exc:
        logger.warning("OpenSubtitles download failed: %s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Subtitle unavailable") from exc
    return Response(
        content=vtt,
        media_type="text/vtt; charset=utf-8",
        headers={"Cache-Control": "private, max-age=3600"},
    )
