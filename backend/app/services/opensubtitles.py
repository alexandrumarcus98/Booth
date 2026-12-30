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
import hashlib
import hmac
import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from backend.app.config import settings
from backend.app.services.http_clients import get_search_client
from backend.app.services.subtitles import _decode_subtitle, srt_to_vtt
from backend.app.services.url_safety import validate_download_url

logger = logging.getLogger("muuvies.opensubtitles")

_BASE_URL = "https://api.opensubtitles.com/api/v1"
_USER_AGENT = "Booth v1.0"
_SEARCH_TTL_SECONDS = 600
_SEARCH_CACHE_MAX = 200
_QUOTA_BACKOFF_SECONDS = 3600
_MAX_REDIRECTS = 3
# Only OpenSubtitles' own API hosts may receive the API key and bearer token.
_API_HOST_RE = re.compile(r"\A(?:[a-z0-9-]+\.)+opensubtitles\.com\Z")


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
_quota_until: float = 0.0
_login_lock: asyncio.Lock | None = None
_search_cache: dict[tuple[Any, ...], tuple[float, list[SubtitleHit]]] = {}


def reset_state() -> None:
    global _token, _base_url, _remaining, _quota_until, _login_lock
    _token = None
    _base_url = _BASE_URL
    _remaining = None
    _quota_until = 0.0
    _login_lock = None
    _search_cache.clear()
    _srt_cache.clear()


_FILE_TOKEN_TTL_SECONDS = 4 * 3600


def sign_file(file_id: int, *, now: float | None = None) -> str:
    """Token proving a search for a server-verified, non-adult item returned this file id."""
    exp = int((time.time() if now is None else now) + _FILE_TOKEN_TTL_SECONDS)
    mac = hmac.new(settings.SECRET_KEY.encode(), f"osub:{int(file_id)}:{exp}".encode(), hashlib.sha256)
    return f"{exp}.{mac.hexdigest()[:32]}"


def verify_file(file_id: int, token: str, *, now: float | None = None) -> bool:
    try:
        exp_s, sig = token.split(".", 1)
        exp = int(exp_s)
    except ValueError:
        return False
    if exp < (time.time() if now is None else now):
        return False
    mac = hmac.new(settings.SECRET_KEY.encode(), f"osub:{int(file_id)}:{exp}".encode(), hashlib.sha256)
    return hmac.compare_digest(mac.hexdigest()[:32], sig)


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
                follow_redirects=False,  # never forward the API key or password to a redirect target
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
        host = str(data.get("base_url") or "").strip().lower()
        _base_url = f"https://{host}/api/v1" if _API_HOST_RE.fullmatch(host) else _BASE_URL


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
    kind: str | None = None,
) -> list[SubtitleHit]:
    _require_configured()
    params: dict[str, str] = {"languages": languages.strip().lower()}
    if kind in ("movie", "episode"):
        params["type"] = kind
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

    url = f"{_base_url}/subtitles"
    req_params: dict[str, str] | None = params
    resp: httpx.Response | None = None
    try:
        for _ in range(_MAX_REDIRECTS + 1):
            resp = await get_search_client().get(url, headers=_headers(), params=req_params, follow_redirects=False)
            if resp.status_code not in (301, 302, 303, 307, 308):
                break
            location = resp.headers.get("location")
            if not location:
                raise OpenSubtitlesError(f"search redirect without location ({resp.status_code})")
            next_url = urljoin(url, location)
            parsed = urlparse(next_url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme != "https" or parsed.port not in (None, 443) or not _API_HOST_RE.fullmatch(host):
                logger.warning("Blocked OpenSubtitles search redirect to unexpected host")
                raise OpenSubtitlesError("search redirect host not allowed")
            url = next_url
            req_params = None  # Location already carries the canonical query string
        else:
            raise OpenSubtitlesError("search redirected too many times")
    except httpx.HTTPError as exc:
        raise OpenSubtitlesError("search failed") from exc
    if resp is None or resp.status_code != 200:
        logger.warning("OpenSubtitles search returned HTTP %s", resp.status_code if resp else "none")
        raise OpenSubtitlesError(f"search failed ({resp.status_code if resp else 'none'})")
    try:
        hits = _parse_hits(resp.json())
    except ValueError as exc:
        raise OpenSubtitlesError("search returned invalid JSON") from exc

    if len(_search_cache) >= _SEARCH_CACHE_MAX:
        _search_cache.pop(next(iter(_search_cache)))
    _search_cache[key] = (now, hits)
    return hits


_SRT_CACHE_MAX = 32
_SRT_CACHE_TTL_SECONDS = 3600.0
_srt_cache: dict[int, tuple[float, str]] = {}


async def download_vtt(file_id: int) -> str:
    return srt_to_vtt(await download_srt(file_id))


async def download_srt(file_id: int) -> str:
    """Decoded SRT text for a file id. Cached briefly so fetching both formats costs one upstream download."""
    now = time.monotonic()
    cached = _srt_cache.get(int(file_id))
    if cached and now - cached[0] < _SRT_CACHE_TTL_SECONDS:
        return cached[1]
    text = await _download_srt_upstream(file_id)
    if len(_srt_cache) >= _SRT_CACHE_MAX:
        _srt_cache.pop(next(iter(_srt_cache)))
    _srt_cache[int(file_id)] = (now, text)
    return text


async def _download_srt_upstream(file_id: int) -> str:
    global _remaining, _quota_until
    _require_configured()
    now = time.time()
    if _quota_until:
        if now < _quota_until:
            raise OpenSubtitlesQuota("download limit reached")
        # The allowance resets about daily; after the back-off, ask upstream again.
        _quota_until = 0.0
        _remaining = None
    elif _remaining is not None and _remaining <= 0:
        _quota_until = now + _QUOTA_BACKOFF_SECONDS
        raise OpenSubtitlesQuota("download limit reached")
    await _login()

    async def _post() -> httpx.Response:
        return await get_search_client().post(
            f"{_base_url}/download",
            headers={**_headers(auth=True), "Content-Type": "application/json"},
            json={"file_id": int(file_id), "sub_format": "srt"},
            follow_redirects=False,
        )

    try:
        resp = await _post()
        if resp.status_code == 401:
            await _login(force=True)
            resp = await _post()
    except httpx.HTTPError as exc:
        raise OpenSubtitlesError("download failed") from exc
    if resp.status_code in (406, 429):
        _quota_until = time.time() + _QUOTA_BACKOFF_SECONDS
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
    content = await _fetch_subtitle_file(link)
    return _decode_subtitle(content, None)


async def _fetch_subtitle_file(link: str) -> bytes:
    """Fetch the short-lived subtitle link, validating the URL and every redirect hop (no private/loopback targets)."""
    url = link
    for _ in range(_MAX_REDIRECTS + 1):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.port not in (None, 443):
            raise OpenSubtitlesError("download link is not a plain https URL")
        ok, _reason = await validate_download_url(url, allow_prowlarr=False)
        if not ok:
            raise OpenSubtitlesError("download link is not allowed")
        try:
            resp = await get_search_client().get(url, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise OpenSubtitlesError("subtitle file fetch failed") from exc
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("location")
            if not location:
                raise OpenSubtitlesError("subtitle redirect without location")
            url = urljoin(url, location)
            continue
        if resp.status_code != 200:
            raise OpenSubtitlesError(f"subtitle file fetch failed ({resp.status_code})")
        return resp.content
    raise OpenSubtitlesError("too many redirects")
