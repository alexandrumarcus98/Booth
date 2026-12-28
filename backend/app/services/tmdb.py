"""TMDB movie/TV metadata & still-frame preview lookup (non-adult only, cached in memory)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any

from backend.app.config import settings
from backend.app.services.http_clients import get_search_client
from backend.app.services.search_scoring import matches_adult_marker
from backend.app.services.vault_rules import is_adult_category, is_adult_release_name

logger = logging.getLogger("muuvies.tmdb")

_TMDB_BASE = "https://api.themoviedb.org/3"
_TMDB_IMAGE_ROOT = "https://image.tmdb.org/t/p"
_IMAGE_FILE_RE = re.compile(r"^[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)$", re.IGNORECASE)
ALLOWED_IMAGE_SIZES = frozenset({"w342", "w780", "w1280"})

MAX_PREVIEW_FRAMES = 5
PREVIEW_CACHE_TTL_SECONDS = 24 * 3600
NEGATIVE_CACHE_TTL_SECONDS = 30 * 60
MAX_PREVIEW_CACHE_ENTRIES = 500
IMAGE_CACHE_TTL_SECONDS = 24 * 3600
MAX_IMAGE_CACHE_BYTES = 16 * 1024 * 1024
MAX_CONCURRENT_TMDB = 4

RATE_LIMIT_MAX_REQUESTS = 60
RATE_LIMIT_WINDOW_SECONDS = 300
MAX_RATE_LIMIT_SESSIONS = 512

# Scene/release noise patterns for extracting a clean movie or TV show title.
_EXT_RE = re.compile(r"\.(?:mkv|mp4|avi|mov|m4v|ts|wmv|iso|webm)$", re.IGNORECASE)
_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_SEASON_EP_RE = re.compile(
    r"\b(?:s\d{1,2}(?:\s*e\d{1,3}(?:[-\u2013e]\d{1,3})*)?|season\s*\d{1,2}|complete\s+series|ep\.?\s*\d{1,3})\b.*$",
    re.IGNORECASE,
)
_NOISE_TAIL_RE = re.compile(
    r"\b(?:2160p|1080p|720p|576p|480p|360p|4k|uhd|fhd|sd|hdr10\+?|hdr|dv|dovi|dolby\s*vision|"
    r"remux|blu-?ray|bdrip|brrip|web-?dl|webdl|webrip|web|hdtv|dvdrip|hdcam|camrip|telesync|"
    r"x264|x265|h\.?264|h\.?265|hevc|av1|xvid|divx|10bit|8bit|60fps|"
    r"atmos|truehd|dts-?hd|dtshd|dts|ddp?\d(?:\.\d)?|eac-?3|ac3|aac|flac|opus|"
    r"amzn|nf|dsnp|atvp|hmax|pcok|hulu|repack|proper|extended|unrated|remastered|"
    r"directors\.?cut|theatrical|imax|multi|dual|hybrid|internal|limited|uncut)\b.*$",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_SEP_RE = re.compile(r"[._]+")
_SPACE_RE = re.compile(r"\s+")
_PARENS_EMPTY_RE = re.compile(r"\(\s*\)")
_CLEAN_ALNUM_RE = re.compile(r"[^a-z0-9]+")


class TmdbRateLimitError(Exception):
    """Per-session TMDB preview lookup rate limit exceeded."""


class TmdbLookupError(Exception):
    """TMDB could not answer, so the title is neither found nor known to be missing."""


@dataclass(frozen=True)
class ParsedMediaQuery:
    title: str
    year: int | None
    kind: str  # "movie" | "tv" | "multi"


@dataclass(frozen=True)
class TitleLookup:
    tmdb_id: int
    title: str
    year: int
    runtime_min: int
    director: str
    overview: str
    poster: str
    backdrop: str


# In-memory caches & limits (never persisted).
_preview_cache: OrderedDict[tuple[str, str, int], tuple[float, dict[str, Any] | None]] = OrderedDict()
_image_cache: OrderedDict[tuple[str, str], tuple[float, str, bytes]] = OrderedDict()
_image_cache_bytes = 0
_rate_limit_windows: OrderedDict[str, deque[float]] = OrderedDict()
_tmdb_semaphore: asyncio.Semaphore | None = None
_tmdb_semaphore_loop: asyncio.AbstractEventLoop | None = None


def clear_tmdb_caches() -> None:
    """Clear all in-memory TMDB preview/image caches and rate-limit windows (for tests)."""
    global _image_cache_bytes, _tmdb_semaphore, _tmdb_semaphore_loop
    _preview_cache.clear()
    _image_cache.clear()
    _image_cache_bytes = 0
    _rate_limit_windows.clear()
    _tmdb_semaphore = None
    _tmdb_semaphore_loop = None


def _get_tmdb_semaphore() -> asyncio.Semaphore:
    global _tmdb_semaphore, _tmdb_semaphore_loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _tmdb_semaphore is None or _tmdb_semaphore_loop is not loop or (loop is not None and loop.is_closed()):
        _tmdb_semaphore = asyncio.Semaphore(MAX_CONCURRENT_TMDB)
        _tmdb_semaphore_loop = loop
    return _tmdb_semaphore


def enforce_tmdb_rate_limit(session_key: str) -> None:
    now = time.monotonic()
    key = session_key or "_anon"
    window = _rate_limit_windows.get(key)
    if window is None:
        if len(_rate_limit_windows) >= MAX_RATE_LIMIT_SESSIONS:
            _rate_limit_windows.popitem(last=False)
        window = deque()
        _rate_limit_windows[key] = window
    else:
        _rate_limit_windows.move_to_end(key)

    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    while window and window[0] <= cutoff:
        window.popleft()

    if len(window) >= RATE_LIMIT_MAX_REQUESTS:
        raise TmdbRateLimitError("Too many media preview requests. Try again shortly.")
    window.append(now)


def _tmdb_auth(key: str) -> tuple[dict[str, str], dict[str, str]]:
    """Support both TMDB v4 Read Access Token (JWT) and v3 API Key."""
    token = key.strip()
    if "." in token:
        return {"Authorization": f"Bearer {token}", "Accept": "application/json"}, {}
    return {"Accept": "application/json"}, {"api_key": token}


def is_blocked_adult_query(title: str, category: str = "") -> bool:
    """Return True if a title or category belongs to Adult Vault and must never be sent to TMDB."""
    if is_adult_category(category):
        return True
    return is_adult_release_name(title) or matches_adult_marker(title or "")


def _normalize_match_str(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    ascii_low = decomposed.encode("ascii", "ignore").decode("ascii").lower()
    return _CLEAN_ALNUM_RE.sub(" ", ascii_low).strip()


def parse_release_query(raw_title: str, category: str = "all") -> ParsedMediaQuery:
    """Parse a raw scene release name or user search query into (title, year, kind)."""
    text = (raw_title or "").strip()
    if not text:
        return ParsedMediaQuery(title="", year=None, kind="multi")

    text = _EXT_RE.sub("", text)
    text = _BRACKET_RE.sub(" ", text)
    text = _SEP_RE.sub(" ", text)

    cat_low = (category or "").strip().lower()
    has_season_marker = bool(_SEASON_EP_RE.search(text))
    if has_season_marker:
        text = _SEASON_EP_RE.sub("", text)

    text = _NOISE_TAIL_RE.sub("", text)

    # Extract year only when it is not the entire title (keeps "1917", "2001 A Space Odyssey").
    year: int | None = None
    year_matches = list(_YEAR_RE.finditer(text))
    for match in reversed(year_matches):
        before = text[: match.start()].strip(" -\u2013:()")
        if before:
            year = int(match.group(1))
            text = before
            break

    text = _PARENS_EMPTY_RE.sub(" ", text)
    text = text.strip(" -\u2013_:()\"'")
    text = _SPACE_RE.sub(" ", text).strip()

    if has_season_marker or cat_low in {
        "tv",
        "tv shows",
        "tv series",
        "series",
        "shows",
    }:
        kind = "tv"
    elif cat_low in {"movie", "movies", "film"}:
        kind = "movie"
    else:
        kind = "multi"

    return ParsedMediaQuery(title=text, year=year, kind=kind)


def _get_cached_preview(
    cache_key: tuple[str, str, int],
) -> tuple[bool, dict[str, Any] | None]:
    entry = _preview_cache.get(cache_key)
    if entry is None:
        return False, None
    expires_at, payload = entry
    if expires_at <= time.monotonic():
        _preview_cache.pop(cache_key, None)
        return False, None
    _preview_cache.move_to_end(cache_key)
    return True, (dict(payload) if payload is not None else None)


def _set_cached_preview(cache_key: tuple[str, str, int], payload: dict[str, Any] | None) -> None:
    ttl = PREVIEW_CACHE_TTL_SECONDS if payload is not None else NEGATIVE_CACHE_TTL_SECONDS
    _preview_cache[cache_key] = (
        time.monotonic() + ttl,
        dict(payload) if payload is not None else None,
    )
    _preview_cache.move_to_end(cache_key)
    while len(_preview_cache) > MAX_PREVIEW_CACHE_ENTRIES:
        _preview_cache.popitem(last=False)


def _get_cached_image(cache_key: tuple[str, str]) -> tuple[bytes, str] | None:
    global _image_cache_bytes
    entry = _image_cache.get(cache_key)
    if entry is None:
        return None
    expires_at, mime, data = entry
    if expires_at <= time.monotonic():
        _image_cache.pop(cache_key, None)
        _image_cache_bytes = max(0, _image_cache_bytes - len(data))
        return None
    _image_cache.move_to_end(cache_key)
    return data, mime


def _set_cached_image(cache_key: tuple[str, str], data: bytes, mime: str) -> None:
    global _image_cache_bytes
    size = len(data)
    if size > MAX_IMAGE_CACHE_BYTES:
        return
    old = _image_cache.pop(cache_key, None)
    if old is not None:
        _image_cache_bytes = max(0, _image_cache_bytes - len(old[2]))
    while _image_cache and (_image_cache_bytes + size > MAX_IMAGE_CACHE_BYTES):
        _, (_, _, evicted) = _image_cache.popitem(last=False)
        _image_cache_bytes = max(0, _image_cache_bytes - len(evicted))
    _image_cache[cache_key] = (time.monotonic() + IMAGE_CACHE_TTL_SECONDS, mime, data)
    _image_cache_bytes += size


def _pick_best_tmdb_candidate(
    results: list[dict[str, Any]],
    parsed: ParsedMediaQuery,
) -> dict[str, Any] | None:
    wanted_norm = _normalize_match_str(parsed.title)
    best: dict[str, Any] | None = None
    best_score: tuple[int, int, float] = (-1, -1, -1.0)

    for item in results:
        if not isinstance(item, dict):
            continue
        if item.get("adult"):
            continue
        media_type = str(item.get("media_type") or (parsed.kind if parsed.kind in ("movie", "tv") else "")).lower()
        if media_type not in ("movie", "tv"):
            continue
        cand_title = str(item.get("title") or item.get("name") or "").strip()
        if not cand_title:
            continue
        cand_norm = _normalize_match_str(cand_title)
        orig_norm = _normalize_match_str(str(item.get("original_title") or item.get("original_name") or ""))

        if cand_norm == wanted_norm or (orig_norm and orig_norm == wanted_norm):
            title_rank = 3
        elif wanted_norm and (cand_norm.startswith(wanted_norm) or wanted_norm in cand_norm):
            title_rank = 2
        else:
            title_rank = 1

        date_str = str(item.get("release_date") or item.get("first_air_date") or "")
        cand_year = int(date_str[:4]) if len(date_str) >= 4 and date_str[:4].isdigit() else None
        if parsed.year and cand_year:
            year_rank = 2 if cand_year == parsed.year else (1 if abs(cand_year - parsed.year) <= 1 else 0)
        else:
            year_rank = 1

        pop = float(item.get("popularity") or 0.0) + min(50.0, float(item.get("vote_count") or 0.0) * 0.05)
        score = (title_rank, year_rank, pop)
        if score > best_score:
            best_score = score
            best = dict(item)
            best["_resolved_media_type"] = media_type

    return best


def _clean_tmdb_filename(raw_path: str | None) -> str | None:
    if not raw_path:
        return None
    name = str(raw_path).strip().lstrip("/")
    if not _IMAGE_FILE_RE.fullmatch(name):
        return None
    return name


async def _search_tmdb(
    parsed: ParsedMediaQuery,
    headers: dict[str, str],
    base_params: dict[str, str],
    *,
    include_year: bool = True,
    raise_on_error: bool = False,
) -> list[dict[str, Any]]:
    client = get_search_client()
    sem = _get_tmdb_semaphore()
    if parsed.kind == "movie":
        endpoint = f"{_TMDB_BASE}/search/movie"
        params = {
            **base_params,
            "query": parsed.title,
            "include_adult": "false",
            "language": "en-US",
        }
        if include_year and parsed.year:
            params["year"] = str(parsed.year)
    elif parsed.kind == "tv":
        endpoint = f"{_TMDB_BASE}/search/tv"
        params = {
            **base_params,
            "query": parsed.title,
            "include_adult": "false",
            "language": "en-US",
        }
        if include_year and parsed.year:
            params["first_air_date_year"] = str(parsed.year)
    else:
        endpoint = f"{_TMDB_BASE}/search/multi"
        params = {
            **base_params,
            "query": parsed.title,
            "include_adult": "false",
            "language": "en-US",
        }

    async with sem:
        resp = await client.get(endpoint, headers=headers, params=params, timeout=5.0)
    if resp.status_code != 200:
        logger.debug("TMDB search HTTP %s for kind=%s", resp.status_code, parsed.kind)
        if raise_on_error:
            raise TmdbLookupError(f"TMDB search returned HTTP {resp.status_code}")
        return []
    data = resp.json()
    return data.get("results") or [] if isinstance(data, dict) else []


async def _fetch_tmdb_backdrops(
    media_type: str,
    tmdb_id: int,
    primary_backdrop: str | None,
    headers: dict[str, str],
    base_params: dict[str, str],
) -> list[str]:
    frames: list[str] = []
    seen: set[str] = set()
    if primary_backdrop:
        frames.append(primary_backdrop)
        seen.add(primary_backdrop)

    try:
        client = get_search_client()
        sem = _get_tmdb_semaphore()
        async with sem:
            resp = await client.get(
                f"{_TMDB_BASE}/{media_type}/{tmdb_id}/images",
                headers=headers,
                params={**base_params, "include_image_language": "en,null"},
                timeout=5.0,
            )
        if resp.status_code == 200:
            data = resp.json()
            backdrops = data.get("backdrops") if isinstance(data, dict) else []
            if isinstance(backdrops, list):
                ranked = sorted(
                    (b for b in backdrops if isinstance(b, dict)),
                    key=lambda b: (
                        float(b.get("vote_average") or 0.0),
                        int(b.get("vote_count") or 0),
                        int(b.get("width") or 0),
                    ),
                    reverse=True,
                )
                for b in ranked:
                    fname = _clean_tmdb_filename(b.get("file_path"))
                    if fname and fname not in seen:
                        seen.add(fname)
                        frames.append(fname)
                        if len(frames) >= MAX_PREVIEW_FRAMES:
                            break
    except Exception as exc:
        logger.debug(
            "TMDB images fetch failed for %s/%s: %s",
            media_type,
            tmdb_id,
            type(exc).__name__,
        )

    return frames[:MAX_PREVIEW_FRAMES]


async def lookup_media_preview(title: str, category: str = "all") -> dict[str, Any] | None:
    """Resolve TMDB metadata and up to 5 still-frame filenames for a non-adult movie/TV query."""
    key = (settings.TMDB_READ_ONLY_API_KEY or "").strip()
    if not key or is_blocked_adult_query(title, category):
        return None

    parsed = parse_release_query(title, category)
    if len(parsed.title) < 2:
        return None

    cache_key = (parsed.kind, parsed.title.lower(), parsed.year or 0)
    hit, cached_val = _get_cached_preview(cache_key)
    if hit:
        return cached_val

    headers, base_params = _tmdb_auth(key)
    try:
        results = await _search_tmdb(parsed, headers, base_params, include_year=True)
        if not results and parsed.year and parsed.kind in ("movie", "tv"):
            results = await _search_tmdb(parsed, headers, base_params, include_year=False)
    except Exception as exc:
        logger.debug("TMDB search failed: %s", type(exc).__name__)
        return None

    best = _pick_best_tmdb_candidate(results, parsed)
    if best is None:
        _set_cached_preview(cache_key, None)
        return None

    media_type = str(best["_resolved_media_type"])
    tmdb_id = int(best["id"])
    matched_title = str(best.get("title") or best.get("name") or parsed.title).strip()
    date_str = str(best.get("release_date") or best.get("first_air_date") or "")
    matched_year = date_str[:4] if len(date_str) >= 4 and date_str[:4].isdigit() else None
    raw_rating = best.get("vote_average")
    rating = round(float(raw_rating), 1) if isinstance(raw_rating, (int, float)) and raw_rating > 0 else None
    overview = str(best.get("overview") or "").strip()
    if len(overview) > 280:
        overview = overview[:277].rstrip() + "…"

    poster_file = _clean_tmdb_filename(best.get("poster_path"))
    primary_backdrop = _clean_tmdb_filename(best.get("backdrop_path"))
    frames = await _fetch_tmdb_backdrops(media_type, tmdb_id, primary_backdrop, headers, base_params)

    payload: dict[str, Any] = {
        "tmdb_id": tmdb_id,
        "media_type": media_type,
        "title": matched_title,
        "year": matched_year,
        "rating": rating,
        "overview": overview,
        "poster": poster_file,
        "frames": frames,
    }
    _set_cached_preview(cache_key, payload)
    return payload


async def lookup_show_poster(title: str, year: int | None = None) -> str | None:
    """Return a TMDB poster filename for a TV show by title (and optional first-air year), or None."""
    key = (settings.TMDB_READ_ONLY_API_KEY or "").strip()
    clean = title.strip()
    if not key or len(clean) < 2 or is_blocked_adult_query(clean, "tv"):
        return None
    parsed = ParsedMediaQuery(title=clean, year=year or None, kind="tv")
    headers, base_params = _tmdb_auth(key)
    try:
        results = await _search_tmdb(parsed, headers, base_params, include_year=True)
        if not results and parsed.year:
            results = await _search_tmdb(parsed, headers, base_params, include_year=False)
    except Exception as exc:
        logger.debug("TMDB show poster search failed: %s", type(exc).__name__)
        return None
    best = _pick_best_tmdb_candidate(results, parsed)
    return _clean_tmdb_filename(best.get("poster_path")) if best else None


def _item_year(item: dict[str, Any], kind: str) -> int:
    field = "first_air_date" if kind == "tv" else "release_date"
    raw = str(item.get(field) or "")[:4]
    return int(raw) if raw.isdigit() else 0


def _exact_matches(results: list[dict[str, Any]], wanted: str, year: int, kind: str) -> list[dict[str, Any]]:
    title_field = "name" if kind == "tv" else "title"
    orig_field = "original_name" if kind == "tv" else "original_title"
    out: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict) or item.get("adult"):
            continue
        names = {
            _normalize_match_str(str(item.get(title_field) or "")),
            _normalize_match_str(str(item.get(orig_field) or "")),
        }
        if wanted not in names:
            continue
        if year and abs(_item_year(item, kind) - year) > 1:
            continue
        out.append(item)
    return out


def _join_directors(crew: Any) -> str:
    if not isinstance(crew, list):
        return ""
    names: list[str] = []
    seen: set[str] = set()
    for member in crew:
        if not isinstance(member, dict) or member.get("job") != "Director":
            continue
        name = str(member.get("name") or "").strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return f"{', '.join(names[:-1])} and {names[-1]}"


async def _fetch_title_details(
    kind: str,
    tmdb_id: int,
    headers: dict[str, str],
    base_params: dict[str, str],
) -> dict[str, Any] | None:
    params = {**base_params, "language": "en-US"}
    if kind == "movie":
        params["append_to_response"] = "credits"
    client = get_search_client()
    sem = _get_tmdb_semaphore()
    try:
        async with sem:
            resp = await client.get(f"{_TMDB_BASE}/{kind}/{tmdb_id}", headers=headers, params=params, timeout=5.0)
    except Exception as exc:
        raise TmdbLookupError(type(exc).__name__) from exc
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise TmdbLookupError(f"TMDB details returned HTTP {resp.status_code}")
    try:
        data = resp.json()
    except Exception as exc:
        raise TmdbLookupError(type(exc).__name__) from exc
    return data if isinstance(data, dict) else None


async def lookup_title_facts(
    kind: str,
    title: str,
    year: int = 0,
    tmdb_id: int = 0,
) -> TitleLookup | None:
    """Look up full TMDB facts for a non-adult movie or TV show.

    Returns None when TMDB has no confident match (or the title is blocked/adult).
    Raises TmdbLookupError when TMDB cannot answer.
    """
    if kind not in ("movie", "tv"):
        return None
    key = (settings.TMDB_READ_ONLY_API_KEY or "").strip()
    if not key:
        raise TmdbLookupError("TMDB key is not configured")
    clean = (title or "").strip()
    wanted = _normalize_match_str(clean)
    if is_blocked_adult_query(clean, "tv" if kind == "tv" else "movies"):
        return None

    headers, base_params = _tmdb_auth(key)
    resolved_id = int(tmdb_id or 0)
    if resolved_id <= 0:
        if len(clean) < 2 or not wanted:
            return None
        if kind == "movie" and not year:
            return None
        parsed = ParsedMediaQuery(title=clean, year=year or None, kind=kind)
        attempts = (True, False) if year else (False,)
        best: dict[str, Any] | None = None
        for include_year in attempts:
            try:
                results = await _search_tmdb(
                    parsed, headers, base_params, include_year=include_year, raise_on_error=True
                )
            except TmdbLookupError:
                raise
            except Exception as exc:
                raise TmdbLookupError(type(exc).__name__) from exc
            matches = _exact_matches(results, wanted, year, kind)
            if not matches:
                continue
            if not year and len(matches) != 1:
                return None
            best = max(matches, key=lambda i: (_item_year(i, kind) == year, float(i.get("popularity") or 0.0)))
            break
        if best is None:
            return None
        resolved_id = int(best.get("id") or 0)
    if resolved_id <= 0:
        return None

    details = await _fetch_title_details(kind, resolved_id, headers, base_params)
    if details is None or details.get("adult"):
        return None

    res_title = str(details.get("name" if kind == "tv" else "title") or clean).strip()
    raw_runtime = details.get("runtime")
    runtime_min = (
        0 if kind == "tv" or not isinstance(raw_runtime, (int, float)) or raw_runtime <= 0 else int(raw_runtime)
    )
    director = "" if kind == "tv" else _join_directors((details.get("credits") or {}).get("crew"))
    return TitleLookup(
        tmdb_id=resolved_id,
        title=res_title,
        year=_item_year(details, kind),
        runtime_min=runtime_min,
        director=director,
        overview=str(details.get("overview") or "").strip(),
        poster=_clean_tmdb_filename(details.get("poster_path")) or "",
        backdrop=_clean_tmdb_filename(details.get("backdrop_path")) or "",
    )


async def lookup_movie_poster(title: str, year: int) -> str | None:
    """Return a TMDB poster filename for a movie, or None when TMDB has no confident match.

    Needs the same normalised title and a release year within one year: a missing poster is
    better than a wrong one. Raises TmdbLookupError when TMDB can't answer, so callers never
    remember an outage as "not found".
    """
    key = (settings.TMDB_READ_ONLY_API_KEY or "").strip()
    if not key:
        raise TmdbLookupError("TMDB key is not configured")
    clean = title.strip()
    wanted = _normalize_match_str(clean)
    if len(clean) < 2 or not wanted or not year or is_blocked_adult_query(clean, "movies"):
        return None
    parsed = ParsedMediaQuery(title=clean, year=year, kind="movie")
    headers, base_params = _tmdb_auth(key)
    for include_year in (True, False):
        try:
            results = await _search_tmdb(parsed, headers, base_params, include_year=include_year, raise_on_error=True)
        except TmdbLookupError:
            raise
        except Exception as exc:
            raise TmdbLookupError(type(exc).__name__) from exc
        matches = [
            item
            for item in _exact_matches(results, wanted, year, "movie")
            if _clean_tmdb_filename(item.get("poster_path"))
        ]
        if matches:
            best = max(matches, key=lambda i: (_item_year(i, "movie") == year, float(i.get("popularity") or 0.0)))
            return _clean_tmdb_filename(best.get("poster_path"))
    return None


def is_valid_tmdb_filename(filename: str) -> bool:
    return bool(_IMAGE_FILE_RE.fullmatch((filename or "").strip()))


async def fetch_tmdb_image(filename: str, size: str = "w780") -> tuple[bytes, str] | None:
    """Fetch and cache a TMDB poster/backdrop image via same-origin proxy."""
    clean_file = (filename or "").strip()
    clean_size = (size or "w780").strip()
    if not is_valid_tmdb_filename(clean_file) or clean_size not in ALLOWED_IMAGE_SIZES:
        return None

    cache_key = (clean_size, clean_file)
    cached = _get_cached_image(cache_key)
    if cached is not None:
        return cached

    try:
        client = get_search_client()
        sem = _get_tmdb_semaphore()
        async with sem:
            resp = await client.get(f"{_TMDB_IMAGE_ROOT}/{clean_size}/{clean_file}", timeout=8.0)
        content_type = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
        if resp.status_code != 200 or not content_type.startswith("image/"):
            return None
        data = resp.content
        if not data:
            return None
        _set_cached_image(cache_key, data, content_type)
        return data, content_type
    except Exception:
        return None
