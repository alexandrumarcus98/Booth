"""OpenSubtitles.com REST client: search subtitles and fetch them as WebVTT.

Facts used (from the OpenSubtitles REST API as wrapped by the `opensubtitlescom` library; the official docs are a
JS-only site, so confirm on first real use): base URL `https://api.opensubtitles.com/api/v1`; every request sends
`Api-Key` and a `User-Agent`; `POST /login` {username,password} returns `token` and `user.allowed_downloads`;
`GET /subtitles` takes sorted lowercase query params (tmdb_id, query, season_number, episode_number, languages,
year); `POST /download` {file_id} returns a short-lived `link` and `remaining` downloads (HTTP 406 when over quota).

Adult titles must never reach this module: the router refuses them before any call. Secrets are never logged.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from backend.app.config import settings
from backend.app.services.http_clients import get_search_client
from backend.app.services.subtitles import _decode_subtitle, srt_to_vtt

logger = logging.getLogger("muuvies.opensubtitles")

_BASE_URL = "https://api.opensubtitles.com/api/v1"
_USER_AGENT = "Booth v1.0"
_SEARCH_TTL_SECONDS = 600
_SEARCH_CACHE_MAX = 200


class OpenSubtitlesDisabled(Exception):
    """No API key/credentials configured."""


class OpenSubtitlesQuota(Exception):
    """The account's download allowance is used up (resets about every 24 hours)."""


class OpenSubtitlesError(Exception):
    """Upstream failure (network, 5xx, bad payload)."""


@dataclass(frozen=True)
class SubtitleHit:
    file_id: int
    language: str
    release: str
    downloads: int
    hearing_impaired: bool
    ai_translated: bool
    fps: float | None


_token: str | None = None
_base_url: str = _BASE_URL
_remaining: int | None = None
_login_lock: asyncio.Lock | None = None
_search_cache: dict[tuple[Any, ...], tuple[float, list[SubtitleHit]]] = {}


def reset_state() -> None:
    global _token, _base_url, _remaining, _login_lock
    _token = None
    _base_url = _BASE_URL
    _remaining = None
    _login_lock = None
    _search_cache.clear()


def is_configured() -> bool:
    return bool(settings.OPENSUBTITLES_API_KEY and settings.OPENSUBTITLES_USERNAME and settings.OPENSUBTITLES_PASSWORD)


def _require_configured() -> None:
    if not is_configured():
        raise OpenSubtitlesDisabled("OpenSubtitles is not configured")


def _headers(*, auth: bool = False) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Api-Key": settings.OPENSUBTITLES_API_KEY,
        "User-Agent": _USER_AGENT,
    }
    if auth and _token:
        headers["Authorization"] = f"Bearer {_token}"
    return headers


async def _login(*, force: bool = False) -> None:
    global _token, _base_url, _remaining, _login_lock
    if _token and not force:
        return
    if _login_lock is None:
        _login_lock = asyncio.Lock()
    async with _login_lock:
        if _token and not force:
            return
        try:
            resp = await get_search_client().post(
                f"{_BASE_URL}/login",
                headers={**_headers(), "Content-Type": "application/json"},
                json={"username": settings.OPENSUBTITLES_USERNAME, "password": settings.OPENSUBTITLES_PASSWORD},
            )
        except httpx.HTTPError as exc:
            raise OpenSubtitlesError("login failed") from exc
        if resp.status_code != 200:
            raise OpenSubtitlesError(f"login failed ({resp.status_code})")
        try:
            data = resp.json()
            _token = str(data["token"])
        except (ValueError, KeyError, TypeError) as exc:
            raise OpenSubtitlesError("login returned an unexpected payload") from exc
        allowed = (data.get("user") or {}).get("allowed_downloads")
        _remaining = int(allowed) if isinstance(allowed, int) else None
        host = str(data.get("base_url") or "").strip()
        _base_url = f"https://{host}/api/v1" if host and "/" not in host else _BASE_URL


def _parse_hits(payload: Any) -> list[SubtitleHit]:
    hits: list[SubtitleHit] = []
    for row in (payload or {}).get("data") or []:
        attrs = (row or {}).get("attributes") or {}
        files = attrs.get("files") or []
        if not files or not isinstance(files[0], dict) or not files[0].get("file_id"):
            continue
        fps = attrs.get("fps")
        hits.append(
            SubtitleHit(
                file_id=int(files[0]["file_id"]),
                language=str(attrs.get("language") or ""),
                release=str(attrs.get("release") or ""),
                downloads=int(attrs.get("download_count") or 0),
                hearing_impaired=bool(attrs.get("hearing_impaired")),
                ai_translated=bool(attrs.get("ai_translated")),
                fps=float(fps) if isinstance(fps, int | float) and fps else None,
            )
        )
    return hits


async def search_subtitles(
    *,
    tmdb_id: int | None,
    query: str | None,
    season: int | None,
    episode: int | None,
    languages: str,
    year: int | None = None,
) -> list[SubtitleHit]:
    _require_configured()
    params: dict[str, str] = {"languages": languages.strip().lower()}
    if tmdb_id:
        params["tmdb_id"] = str(tmdb_id)
    elif query:
        params["query"] = query.strip()
    if season is not None:
        params["season_number"] = str(season)
    if episode is not None:
        params["episode_number"] = str(episode)
    if year:
        params["year"] = str(year)
    params = dict(sorted(params.items()))

    key = tuple(params.items())
    now = time.monotonic()
    cached = _search_cache.get(key)
    if cached and now - cached[0] < _SEARCH_TTL_SECONDS:
        return cached[1]

    try:
        resp = await get_search_client().get(f"{_base_url}/subtitles", headers=_headers(), params=params)
    except httpx.HTTPError as exc:
        raise OpenSubtitlesError("search failed") from exc
    if resp.status_code != 200:
        logger.warning("OpenSubtitles search returned HTTP %s", resp.status_code)
        raise OpenSubtitlesError(f"search failed ({resp.status_code})")
    try:
        hits = _parse_hits(resp.json())
    except ValueError as exc:
        raise OpenSubtitlesError("search returned invalid JSON") from exc

    if len(_search_cache) >= _SEARCH_CACHE_MAX:
        _search_cache.pop(next(iter(_search_cache)))
    _search_cache[key] = (now, hits)
    return hits


async def download_vtt(file_id: int) -> str:
    global _remaining
    _require_configured()
    if _remaining is not None and _remaining <= 0:
        raise OpenSubtitlesQuota("download limit reached")
    await _login()

    async def _post() -> httpx.Response:
        return await get_search_client().post(
            f"{_base_url}/download",
            headers={**_headers(auth=True), "Content-Type": "application/json"},
            json={"file_id": int(file_id), "sub_format": "srt"},
        )

    try:
        resp = await _post()
        if resp.status_code == 401:
            await _login(force=True)
            resp = await _post()
    except httpx.HTTPError as exc:
        raise OpenSubtitlesError("download failed") from exc
    if resp.status_code in (406, 429):
        _remaining = 0 if resp.status_code == 406 else _remaining
        raise OpenSubtitlesQuota("download limit reached")
    if resp.status_code != 200:
        raise OpenSubtitlesError(f"download failed ({resp.status_code})")
    try:
        data = resp.json()
        link = str(data["link"])
    except (ValueError, KeyError, TypeError) as exc:
        raise OpenSubtitlesError("download returned an unexpected payload") from exc
    if isinstance(data.get("remaining"), int):
        _remaining = data["remaining"]
    if not link.startswith("https://"):
        raise OpenSubtitlesError("download link is not https")

    try:
        file_resp = await get_search_client().get(link)
    except httpx.HTTPError as exc:
        raise OpenSubtitlesError("subtitle file fetch failed") from exc
    if file_resp.status_code != 200:
        raise OpenSubtitlesError(f"subtitle file fetch failed ({file_resp.status_code})")
    return srt_to_vtt(_decode_subtitle(file_resp.content, None))
