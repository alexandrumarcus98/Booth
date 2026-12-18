"""OpenSubtitles search and WebVTT download for signed-in users.

Adult titles never reach the upstream: a search needs a library/torrent ``item_id`` that the server itself resolves
(adult items 404, locked or not), the query text must belong to that item, and a download needs a signed token that
only such a search hands out. Nothing here trusts a client-supplied "adult" flag.
"""

from __future__ import annotations

import logging
import posixpath
import re
import time
import unicodedata

from fastapi import Depends, HTTPException, Query, Response, status

from backend.app.config import settings
from backend.app.routers._access import user_router
from backend.app.schemas import (
    LibrarySubtitleOut,
    LibrarySubtitleSaveIn,
    LibrarySubtitlesResponse,
    SubtitleHitOut,
    SubtitleSearchResponse,
)
from backend.app.security import get_current_session
from backend.app.services import opensubtitles as osub
from backend.app.services import subtitle_store as store
from backend.app.services.search_scoring import matches_adult_marker
from backend.app.services.streaming import resolve_media_item
from backend.app.services.subtitles import srt_to_vtt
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


# --- Library items: per-file subtitle choice, saved on the server ------------------------------------------------

_LIBRARY_ID_RE = re.compile(r"\A(?:radarr|sonarr):\d{1,9}\Z")
# (username, day) -> new upstream downloads triggered today. In-memory, single worker; resets on restart.
_user_downloads: dict[tuple[str, int], int] = {}


async def _library_item(item_id: str) -> tuple[str, str, str]:
    """Resolve a Radarr/Sonarr item on the server: (canonical key, title, file name). Adult/unknown -> 404."""
    if not _LIBRARY_ID_RE.fullmatch(item_id):
        raise _not_found()
    try:
        item = await resolve_media_item(item_id, vault_unlocked=False)
    except HTTPException as exc:
        raise _not_found() from exc
    title = str(item.get("title") or "")
    if item.get("is_adult") or matches_adult_marker(title):
        raise _not_found()
    file_path = str(item.get("file_path") or "")
    name = posixpath.basename(file_path.replace("\\", "/")) if posixpath.splitext(file_path)[1] else ""
    return str(item["id"]), title, name


def _is_admin(session: dict) -> bool:
    return session.get("role") == "admin"


def _daily_left(session: dict) -> int | None:
    if _is_admin(session):
        return None
    day = int(time.time() // 86400)
    used = _user_downloads.get((str(session.get("sub") or ""), day), 0)
    return max(0, settings.SUBTITLE_USER_DAILY_LIMIT - used)


def _row(raw: dict, *, saved: bool, key: str, file_name: str, token: str | None = None) -> LibrarySubtitleOut:
    fid = int(raw["file_id"])
    base = f"/api/subtitles/library/{key}/file/{fid}"
    return LibrarySubtitleOut(
        file_id=fid,
        language=str(raw.get("language") or ""),
        release=str(raw.get("release") or ""),
        fps=raw.get("fps"),
        match=store.match_percent(file_name, str(raw.get("release") or "")) if file_name else 0,
        saved=saved,
        token=token,
        srt_url=f"{base}.srt" if saved else None,
        vtt_url=f"{base}.vtt" if saved else None,
    )


@router.get("/library/{item_id}", response_model=LibrarySubtitlesResponse)
async def library_subtitles(
    item_id: str,
    season: int | None = Query(None, ge=0, le=99),
    episode: int | None = Query(None, ge=0, le=999),
    year: int | None = Query(None, ge=1888, le=2100),
    lang: str = Query("en", max_length=40),
    loose: bool = Query(False),
    session: dict = Depends(get_current_session),
):
    key, title, file_name = await _library_item(item_id)
    languages = lang.strip().lower()
    if not _LANG_RE.fullmatch(languages):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid language list")
    saved_rows = [r for r in await store.list_saved(key) if r["language"] in languages.split(",")]
    saved = [_row(r, saved=True, key=key, file_name=file_name) for r in saved_rows]
    saved_ids = {r.file_id for r in saved}
    resp = LibrarySubtitlesResponse(
        enabled=osub.is_configured(), file_name=file_name, saved=saved, daily_left=_daily_left(session)
    )
    if not resp.enabled:
        return resp
    is_show = key.startswith("sonarr:")
    if is_show and season is None and (se := store.episode_from_name(file_name)):
        season, episode = se
    resp.season, resp.episode = (season, episode) if is_show else (None, None)
    try:
        found = await osub.search_subtitles(
            tmdb_id=None,
            query=title,
            season=season if is_show else None,
            episode=episode if is_show and season is not None else None,
            languages=languages,
            year=year,
            kind="episode" if is_show else "movie",
        )
    except osub.OpenSubtitlesDisabled:
        resp.enabled = False
        return resp
    except osub.OpenSubtitlesError as exc:
        logger.warning("OpenSubtitles library search failed: %s", type(exc).__name__)
        resp.online_error = True
        return resp
    rows = [
        _row(
            {"file_id": h.file_id, "language": h.language, "release": h.release, "fps": h.fps},
            saved=False,
            key=key,
            file_name=file_name,
            token=osub.sign_file(h.file_id),
        )
        for h in found
        if h.file_id not in saved_ids
    ]
    if not loose:
        kept = [r for r in rows if store.title_in_release(title, r.release)]
        resp.hidden = len(rows) - len(kept)
        rows = kept
    rows.sort(key=lambda r: r.match, reverse=True)
    resp.hits = rows[:15]
    return resp


@router.post("/library/{item_id}/save", response_model=LibrarySubtitleOut)
async def save_library_subtitle(
    item_id: str,
    body: LibrarySubtitleSaveIn,
    session: dict = Depends(get_current_session),
):
    key, _title, file_name = await _library_item(item_id)
    if not osub.verify_file(body.file_id, body.token):
        raise _not_found()
    raw = {"file_id": body.file_id, "language": body.language, "release": body.release, "fps": body.fps}
    if store.have_file(body.file_id):
        # Already on disk (saved for another item or earlier): link it, no upstream download.
        srt = store.read_srt(body.file_id)
        if srt is not None:
            await store.save(key, body.file_id, body.language, body.release, body.fps, srt)
            return _row(raw, saved=True, key=key, file_name=file_name)
    left = _daily_left(session)
    if left is not None and left <= 0:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Daily subtitle limit reached")
    try:
        srt = await osub.download_srt(body.file_id)
    except osub.OpenSubtitlesDisabled as exc:
        raise _not_found() from exc
    except osub.OpenSubtitlesQuota as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Subtitle download limit reached"
        ) from exc
    except osub.OpenSubtitlesError as exc:
        logger.warning("OpenSubtitles download failed: %s", type(exc).__name__)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Subtitle unavailable") from exc
    await store.save(key, body.file_id, body.language, body.release, body.fps, srt)
    if left is not None:
        day = int(time.time() // 86400)
        user_key = (str(session.get("sub") or ""), day)
        for stale in [k for k in _user_downloads if k[1] != day]:
            del _user_downloads[stale]
        _user_downloads[user_key] = _user_downloads.get(user_key, 0) + 1
    return _row(raw, saved=True, key=key, file_name=file_name)


async def _saved_srt(item_id: str, file_id: int) -> str:
    key, _title, _name = await _library_item(item_id)
    if file_id < 1 or not await store.is_saved(key, file_id):
        raise _not_found()
    srt = store.read_srt(file_id)
    if srt is None:
        raise _not_found()
    return srt


@router.get("/library/{item_id}/file/{file_id}.srt")
async def library_subtitle_srt(item_id: str, file_id: int):
    srt = await _saved_srt(item_id, file_id)
    return Response(
        content=srt,
        media_type="application/x-subrip; charset=utf-8",
        headers={
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": f'attachment; filename="subtitle-{file_id}.srt"',
        },
    )


@router.get("/library/{item_id}/file/{file_id}.vtt")
async def library_subtitle_vtt(item_id: str, file_id: int):
    srt = await _saved_srt(item_id, file_id)
    return Response(
        content=srt_to_vtt(srt),
        media_type="text/vtt; charset=utf-8",
        headers={"Cache-Control": "private, max-age=3600"},
    )
