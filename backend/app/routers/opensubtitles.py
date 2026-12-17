"""OpenSubtitles search and WebVTT download for signed-in users.

Adult titles never reach the upstream: a search needs a library/torrent ``item_id`` that the server itself resolves
(adult items 404, locked or not), the query text must belong to that item, and a download needs a signed token that
only such a search hands out. Nothing here trusts a client-supplied "adult" flag.
"""

from __future__ import annotations

import logging
import re
import unicodedata

from fastapi import HTTPException, Query, Response, status

from backend.app.routers._access import user_router
from backend.app.schemas import SubtitleHitOut, SubtitleSearchResponse
from backend.app.services import opensubtitles as osub
from backend.app.services.search_scoring import matches_adult_marker
from backend.app.services.streaming import resolve_media_item
from backend.app.services.tmdb import is_blocked_adult_query, lookup_media_preview

logger = logging.getLogger("muuvies.opensubtitles")
router = user_router(prefix="/api/subtitles", tags=["Subtitles"])

_LANG_RE = re.compile(r"\A[a-z]{2}(?:-[a-z]{2,4})?(?:,[a-z]{2}(?:-[a-z]{2,4})?){0,4}\Z")


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


def _norm(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", folded.lower())


async def _verified_tmdb_title(q: str) -> tuple[str, int | None]:
    """Accept a title that is not in the library only when TMDB resolves it as a non-adult movie/show.

    ``lookup_media_preview`` already refuses adult queries and adult TMDB entries, so the server (not a client flag)
    decides. Returns the matched title and, for movies, its TMDB id for an exact subtitle lookup.
    """
    if matches_adult_marker(q) or is_blocked_adult_query(q):
        raise _not_found()
    preview = await lookup_media_preview(q, "all")
    if not preview:
        raise _not_found()
    title = str(preview.get("title") or "")
    nq, nt = _norm(q), _norm(title)
    if not nq or not nt or matches_adult_marker(title) or (nq not in nt and nt not in nq):
        raise _not_found()
    tmdb_id = preview.get("tmdb_id")
    is_movie = preview.get("media_type") == "movie"
    return title, int(tmdb_id) if is_movie and isinstance(tmdb_id, int) else None


async def _verified_non_adult_title(item_id: str, q: str) -> str:
    """Resolve the item on the server; 404 when unknown, adult, or when ``q`` is not part of its title."""
    try:
        item = await resolve_media_item(item_id, vault_unlocked=False, title_hint=q)
    except HTTPException as exc:
        raise _not_found() from exc
    title = str(item.get("title") or "")
    if item.get("is_adult") or matches_adult_marker(title) or matches_adult_marker(q):
        raise _not_found()
    nq = _norm(q)
    if not nq or nq not in _norm(title):
        raise _not_found()
    return title


@router.get("/search", response_model=SubtitleSearchResponse)
async def search_subtitles(
    item_id: str = Query(..., min_length=1, max_length=300),
    q: str = Query(..., min_length=1, max_length=200),
    season: int | None = Query(None, ge=0, le=99),
    episode: int | None = Query(None, ge=0, le=999),
    year: int | None = Query(None, ge=1888, le=2100),
    lang: str = Query("en", max_length=40),
):
    # The server decides what is adult: no upstream call and a plain 404 unless the item resolves as non-adult.
    tmdb_id: int | None = None
    if item_id.startswith("search:"):
        _, tmdb_id = await _verified_tmdb_title(q)
    else:
        await _verified_non_adult_title(item_id, q)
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
                url=f"/api/subtitles/file/{h.file_id}.vtt?t={osub.sign_file(h.file_id)}",
            )
            for h in hits
        ],
    )


@router.get("/file/{file_id}.vtt")
async def get_subtitle_file(file_id: int, t: str = Query("", max_length=120)):
    if file_id < 1 or not osub.verify_file(file_id, t):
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


@router.get("/file/{file_id}.srt")
async def get_subtitle_file_srt(file_id: int, t: str = Query("", max_length=120)):
    if file_id < 1 or not osub.verify_file(file_id, t):
        raise _not_found()
    try:
        srt = await osub.download_srt(file_id)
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
        content=srt,
        media_type="application/x-subrip; charset=utf-8",
        headers={
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": f'attachment; filename="subtitle-{file_id}.srt"',
        },
    )
