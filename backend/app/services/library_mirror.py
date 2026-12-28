"""Local SQLite FTS5 mirror of Radarr, Sonarr, and Whisparr media libraries."""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import bindparam, text

from backend.app.config import settings
from backend.app.database import engine
from backend.app.services.adult_preview import (
    is_allowed_image_url,
    is_allowed_page_url,
    resolve_effective_preview_indexer,
    supports_poster_fallback,
)
from backend.app.services.arr_client import (
    radarr_client,
    sonarr_client,
    whisparr_client,
)
from backend.app.services.qbittorrent import qb_client
from backend.app.services.search_scoring import _normalize_title
from backend.app.services.title_facts import (
    TITLE_FACTS_DDL,
    refresh_title_colours,
    refresh_title_facts,
)
from backend.app.services.tmdb import (
    TmdbLookupError,
    is_blocked_adult_query,
    lookup_movie_poster,
    lookup_show_poster,
)
from backend.app.services.vault_rules import is_adult_torrent

logger = logging.getLogger("muuvies.library_mirror")

_SCHEMA_READY = False
_SYNC_LOCK = asyncio.Lock()

# Release noise words ignored when extracting FTS5 search terms from torrent titles
_NOISE_TOKENS = frozenset(
    {
        "2160p",
        "1080p",
        "720p",
        "480p",
        "4k",
        "uhd",
        "fhd",
        "hd",
        "remux",
        "bluray",
        "bdrip",
        "brrip",
        "web",
        "webdl",
        "webrip",
        "hdtv",
        "x264",
        "x265",
        "h264",
        "h265",
        "hevc",
        "avc",
        "av1",
        "10bit",
        "hdr",
        "hdr10",
        "hdr10plus",
        "dovi",
        "dolby",
        "vision",
        "dv",
        "atmos",
        "truehd",
        "dts",
        "dtshd",
        "aac",
        "ac3",
        "eac3",
        "ddp5",
        "dd5",
        "flac",
        "proper",
        "repack",
        "extended",
        "unrated",
        "directors",
        "cut",
        "edition",
        "multi",
        "dual",
        "audio",
        "sub",
        "subs",
        "mkv",
        "mp4",
        "avi",
    }
)


async def ensure_library_mirror_schema(force: bool = False) -> None:
    """Create the library_items table and its FTS5 virtual index if missing."""
    global _SCHEMA_READY
    if _SCHEMA_READY and not force:
        return
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS library_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    service TEXT NOT NULL,
                    external_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    clean_title TEXT NOT NULL,
                    year INTEGER DEFAULT 0,
                    has_file INTEGER DEFAULT 0,
                    monitored INTEGER DEFAULT 1,
                    file_path TEXT DEFAULT '',
                    size_bytes BIGINT DEFAULT 0,
                    updated_at REAL NOT NULL,
                    UNIQUE(service, external_id)
                )
                """
            )
        )
        cols = [r[1] for r in (await conn.execute(text("PRAGMA table_info(library_items)"))).fetchall()]
        if "file_path" not in cols:
            await conn.execute(text("ALTER TABLE library_items ADD COLUMN file_path TEXT DEFAULT ''"))
        if "size_bytes" not in cols:
            await conn.execute(text("ALTER TABLE library_items ADD COLUMN size_bytes BIGINT DEFAULT 0"))
        if "poster_url" not in cols:
            await conn.execute(text("ALTER TABLE library_items ADD COLUMN poster_url TEXT DEFAULT ''"))
        if "added_at" not in cols:
            await conn.execute(text("ALTER TABLE library_items ADD COLUMN added_at REAL DEFAULT 0"))
        if "episode_count" not in cols:
            await conn.execute(text("ALTER TABLE library_items ADD COLUMN episode_count INTEGER DEFAULT 0"))
        if "tmdb_id" not in cols:
            await conn.execute(text("ALTER TABLE library_items ADD COLUMN tmdb_id INTEGER DEFAULT 0"))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_library_items_service ON library_items (service)"))
        # TMDB answers for movies downloaded without Radarr. An empty filename means "not found".
        await conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS movie_posters (
                    match_key TEXT NOT NULL,
                    year INTEGER NOT NULL,
                    filename TEXT NOT NULL DEFAULT '',
                    checked_at REAL NOT NULL,
                    PRIMARY KEY (match_key, year)
                )
                """
            )
        )
        for ddl in TITLE_FACTS_DDL:
            await conn.execute(text(ddl))
        await conn.execute(
            text(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS library_items_fts USING fts5(
                    title,
                    clean_title,
                    service UNINDEXED,
                    year UNINDEXED,
                    has_file UNINDEXED,
                    external_id UNINDEXED,
                    content='library_items',
                    content_rowid='id',
                    tokenize='unicode61 remove_diacritics 2'
                )
                """
            )
        )
        trigram_exists = (
            await conn.execute(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_items_trigram'"))
        ).first() is not None
        await conn.execute(
            text(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS library_items_trigram USING fts5(
                    title,
                    clean_title,
                    content='library_items',
                    content_rowid='id',
                    tokenize='trigram'
                )
                """
            )
        )
        if not trigram_exists:
            has_rows = (await conn.execute(text("SELECT 1 FROM library_items LIMIT 1"))).first() is not None
            if has_rows:
                await conn.execute(text("INSERT INTO library_items_trigram(library_items_trigram) VALUES('rebuild')"))
    _SCHEMA_READY = True


def reset_schema_flag() -> None:
    """Reset cached schema readiness (useful when tests recreate SQLite schemas)."""
    global _SCHEMA_READY
    _SCHEMA_READY = False


async def replace_service_library_items(service: str, items: list[dict[str, Any]]) -> int:
    """Replace all mirrored library rows for one *arr service and rebuild the FTS5 index."""
    await ensure_library_mirror_schema()
    svc = service.strip().lower()
    now = time.time()

    rows = []
    for idx, it in enumerate(items):
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        ext_id = it.get("id")
        if ext_id is None:
            ext_id = idx + 1
        clean_title = str(it.get("clean_title") or re.sub(r"[^a-zA-Z0-9]", "", title.lower()))
        size_val = it.get("size_bytes") or it.get("sizeOnDisk") or (it.get("statistics") or {}).get("sizeOnDisk") or 0
        rows.append(
            {
                "service": svc,
                "external_id": int(ext_id),
                "title": title,
                "clean_title": clean_title,
                "year": int(it.get("year") or 0),
                "has_file": 1 if it.get("has_file") else 0,
                "monitored": 1 if it.get("monitored", True) else 0,
                "file_path": str(it.get("file_path") or ""),
                "size_bytes": int(size_val or 0),
                "poster_url": str(it.get("poster_url") or ""),
                "added_at": float(it.get("added_at") or 0.0),
                "episode_count": int(it.get("episode_count") or 0),
                "tmdb_id": int(it.get("tmdb_id") or 0),
                "updated_at": now,
            }
        )

    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM library_items WHERE service = :svc"), {"svc": svc})
        if rows:
            await conn.execute(
                text(
                    """
                    INSERT OR REPLACE INTO library_items
                        (service, external_id, title, clean_title, year, has_file,
                         monitored, file_path, size_bytes, poster_url,
                         added_at, episode_count, tmdb_id, updated_at)
                    VALUES
                        (:service, :external_id, :title, :clean_title, :year, :has_file,
                         :monitored, :file_path, :size_bytes, :poster_url,
                         :added_at, :episode_count, :tmdb_id, :updated_at)
                    """
                ),
                rows,
            )
        await conn.execute(text("INSERT INTO library_items_fts(library_items_fts) VALUES('rebuild')"))
        await conn.execute(text("INSERT INTO library_items_trigram(library_items_trigram) VALUES('rebuild')"))
    return len(rows)


async def update_library_item_file_path(service: str, external_id: int, file_path: str) -> None:
    """Persist an on-demand resolved media file_path back into library_items."""
    await ensure_library_mirror_schema()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE library_items SET file_path = :fp, has_file = 1, updated_at = :ts "
                "WHERE service = :svc AND external_id = :ext"
            ),
            {
                "fp": file_path,
                "ts": time.time(),
                "svc": service.strip().lower(),
                "ext": int(external_id),
            },
        )


_MAX_SHOW_POSTER_LOOKUPS = 20


async def _fill_show_posters(items: list[dict[str, Any]]) -> None:
    """Give Sonarr shows a same-origin TMDB poster URL.

    Sonarr images point at TVDB, so resolve posters through TMDB by title. Posters found on
    earlier syncs are reused from the mirror; at most a few new lookups run per sync.
    """
    missing = [it for it in items if not it.get("poster_url") and it.get("id") is not None]
    if not missing:
        return
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT external_id, poster_url FROM library_items WHERE service = 'sonarr' AND poster_url != ''")
        )
        known = {int(r[0]): str(r[1]) for r in rows}
    lookups = 0
    for it in missing:
        cached = known.get(int(it["id"]))
        if cached:
            it["poster_url"] = cached
            continue
        if lookups >= _MAX_SHOW_POSTER_LOOKUPS:
            break
        lookups += 1
        filename = await lookup_show_poster(str(it.get("title") or ""), int(it.get("year") or 0) or None)
        if filename:
            it["poster_url"] = f"/api/media/preview/img/{filename}?size=w342"


async def sync_library_mirror() -> dict[str, int]:
    """Fetch Radarr, Sonarr, and Whisparr libraries concurrently and mirror them into SQLite."""
    await ensure_library_mirror_schema()
    async with _SYNC_LOCK:
        results = await asyncio.gather(
            radarr_client.fetch_library_titles_with_status(),
            sonarr_client.fetch_library_titles_with_status(),
            whisparr_client.fetch_library_titles_with_status(),
            return_exceptions=True,
        )
        counts: dict[str, int] = {}
        for svc_name, res in zip(("radarr", "sonarr", "whisparr"), results, strict=True):
            if isinstance(res, tuple):
                ok, items = res
                if ok:
                    if svc_name == "sonarr":
                        await _fill_show_posters(items)
                    counts[svc_name] = await replace_service_library_items(svc_name, items)
        return counts


def _extract_fts_tokens(texts: Sequence[str], max_tokens: int = 16) -> list[str]:
    """Extract clean alphanumeric search tokens suitable for safe FTS5 MATCH expressions."""
    tokens: list[str] = []
    seen = set()
    for raw in texts:
        if not raw:
            continue
        for tok in re.findall(r"[a-zA-Z0-9]{2,}", str(raw).lower()):
            if tok in _NOISE_TOKENS or tok in seen:
                continue
            if re.fullmatch(r"(19|20)\d{2}", tok) and len(tokens) >= 6:
                # Years help disambiguate less than title words if lots of tokens exist; keep only if short
                continue
            seen.add(tok)
            tokens.append(tok)
            if len(tokens) >= max_tokens:
                return tokens
    return tokens


async def query_library_fts(
    query_terms: Sequence[str] | str,
    vault_unlocked: bool = False,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Query the local SQLite FTS5 library mirror in <2ms without network round-trips."""
    await ensure_library_mirror_schema()

    terms_seq = [query_terms] if isinstance(query_terms, str) else list(query_terms)
    tokens = _extract_fts_tokens(terms_seq)
    if not tokens:
        return []

    fts_expr = " OR ".join(f'"{tok}"*' for tok in tokens)
    allowed_services = ["radarr", "sonarr", "whisparr"] if vault_unlocked else ["radarr", "sonarr"]

    sql = text(
        """
        SELECT l.service, l.external_id, l.title, l.clean_title, l.year, l.has_file, l.monitored
        FROM library_items_fts f
        JOIN library_items l ON l.id = f.rowid
        WHERE library_items_fts MATCH :fts_expr
          AND l.service IN :services
        ORDER BY bm25(library_items_fts)
        LIMIT :limit
        """
    ).bindparams(bindparam("services", expanding=True))

    try:
        async with engine.connect() as conn:
            res = await conn.execute(
                sql,
                {"fts_expr": fts_expr, "services": allowed_services, "limit": int(limit)},
            )
            rows = res.fetchall()
    except Exception as exc:
        logger.debug("FTS5 mirror query skipped or failed: %s", exc)
        return []

    return [
        {
            "service": row[0],
            "id": row[1],
            "title": row[2],
            "clean_title": row[3],
            "year": row[4],
            "has_file": bool(row[5]),
            "monitored": bool(row[6]),
        }
        for row in rows
    ]


async def get_library_overview_from_mirror(
    vault_unlocked: bool = False,
) -> dict[str, Any]:
    """Return Radarr/Sonarr/(Whisparr) items from the local SQLite mirror (<2ms)."""
    await ensure_library_mirror_schema()
    allowed_services = ["radarr", "sonarr", "whisparr"] if vault_unlocked else ["radarr", "sonarr"]
    mirror_sql = text(
        """
        SELECT service, external_id, title, clean_title, year, has_file, monitored,
               poster_url, added_at, episode_count, tmdb_id
        FROM library_items
        WHERE service IN :services
        ORDER BY title ASC
        """
    ).bindparams(bindparam("services", expanding=True))

    async with engine.connect() as conn:
        res = await conn.execute(mirror_sql, {"services": allowed_services})
        rows = res.fetchall()

    # Cold-start convenience: if mirror is empty on first request, try one live sync
    if not rows:
        counts = await sync_library_mirror()
        if any(counts.values()):
            async with engine.connect() as conn:
                res = await conn.execute(mirror_sql, {"services": allowed_services})
                rows = res.fetchall()

    movies: list[dict[str, Any]] = []
    shows: list[dict[str, Any]] = []
    adult: list[dict[str, Any]] = []

    for (
        svc,
        ext_id,
        title,
        clean_title,
        year,
        has_file,
        monitored,
        poster_url,
        added_at,
        episode_count,
        tmdb_id,
    ) in rows:
        item = {
            "id": ext_id,
            "title": title,
            "clean_title": clean_title,
            "year": year,
            "has_file": bool(has_file),
            "monitored": bool(monitored),
            "poster_url": poster_url or None,
            "added_at": float(added_at or 0.0),
            "episode_count": int(episode_count or 0),
            "tmdb_id": int(tmdb_id or 0),
        }
        if svc == "radarr":
            movies.append(item)
        elif svc == "sonarr":
            shows.append(item)
        elif svc == "whisparr" and vault_unlocked:
            adult.append(item)

    return {
        "movies": movies,
        "shows": shows,
        "adult": adult,
        "total_movies": len(movies),
        "total_shows": len(shows),
        "total_adult": len(adult),
    }


_LAST_GOOD_QBIT_TORRENTS: list[dict[str, Any]] | None = None

_RELEASE_CUT_RE = re.compile(
    r"\b(?:2160p|1080p|720p|480p|360p|4k|uhd|fhd|bluray|blu-ray|brrip|bdrip|web-?dl|webrip|hdtv|remux|hdr10\+?|hdr|dv|dovi|x264|x265|h\.?264|h\.?265|hevc|av1|aac|ac3|eac3|dts|truehd|atmos|flac|proper|repack|extended|unrated|directors\.?cut|imax|nf|amzn|dsnp|hmax|atvp|xxx|vr180|180x180|sbs)\b",
    re.IGNORECASE,
)
_EDITION_AFTER_YEAR_RE = re.compile(
    r"^(?P<head>.+?[\s(\[]+(?:19\d{2}|20\d{2})[\s)\]]*)\s+"
    r"(?:theatrical(?:\s+(?:cut|edition))?|"
    r"directors?(?:'?s|\s+s)?\s+cut|"
    r"final\s+cut|remastered|uncut|"
    r"(?:ultimate|special|anniversary|collectors?)\s+(?:cut|edition|version))\b.*$",
    re.IGNORECASE,
)
_TV_EPISODE_RE = re.compile(
    r"\b(?:s\d{1,2}\s*e\d{1,2}|\d{1,2}x\d{2}|season\s*\d{1,2}|complete\s*series)\b", re.IGNORECASE
)
_NON_MEDIA_CAT_RE = re.compile(
    r"\b(?:game|games|music|audio|ebook|book|books|software|apps?|iso|rom|roms)\b", re.IGNORECASE
)
_TV_CAT_RE = re.compile(r"\b(?:tv|show|shows|series|anime)\b", re.IGNORECASE)
_TRAILING_YEAR_RE = re.compile(r"[\s(\[]+(19\d{2}|20\d{2})[\s)\]]*$")


def _clean_torrent_display_title(raw_name: str, strip_year: bool = True) -> str:
    """Turn a dot/underscore release name into a readable title without technical junk."""
    cleaned = re.sub(r"\[[^\]]*\]", " ", str(raw_name or ""))
    cleaned = re.sub(r"[._]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -")
    cut_match = _RELEASE_CUT_RE.search(cleaned)
    if cut_match and cut_match.start() >= 2:
        cleaned = cleaned[: cut_match.start()].strip(" -([")
    tv_match = _TV_EPISODE_RE.search(cleaned)
    if tv_match and tv_match.start() >= 2:
        cleaned = cleaned[: tv_match.start()].strip(" -([")
    edition_match = _EDITION_AFTER_YEAR_RE.match(cleaned)
    if edition_match:
        cleaned = edition_match.group("head").strip(" -([")
    if strip_year:
        cleaned = _TRAILING_YEAR_RE.sub("", cleaned).strip(" -([")
    cleaned = re.sub(r"\(\s*\)|\[\s*\]", "", cleaned).strip(" -")
    return cleaned or str(raw_name or "").strip()


def _base_match_key(title: Any) -> str:
    """Compact alphanumeric base title used for exact title+year matching (never substring)."""
    return re.sub(r"[^a-z0-9]+", "", str(title or "").lower())


def remember_qbit_torrents(torrents: Sequence[Any]) -> None:
    """Store the latest successful qBittorrent snapshot for stale-fallback reads."""
    global _LAST_GOOD_QBIT_TORRENTS
    _LAST_GOOD_QBIT_TORRENTS = [dict(t) for t in torrents if isinstance(t, dict)]


def get_last_good_qbit_torrents() -> list[dict[str, Any]]:
    """Return the last successful qBittorrent snapshot (or empty list if never fetched)."""
    return list(_LAST_GOOD_QBIT_TORRENTS) if _LAST_GOOD_QBIT_TORRENTS else []


def reset_last_good_qbit_torrents() -> None:
    """Reset the cached qBittorrent snapshot (useful in tests)."""
    global _LAST_GOOD_QBIT_TORRENTS
    _LAST_GOOD_QBIT_TORRENTS = None


def _years_compatible(year_a: Any, year_b: Any) -> bool:
    ya = int(year_a or 0) if str(year_a or "").isdigit() else 0
    yb = int(year_b or 0) if str(year_b or "").isdigit() else 0
    if ya and yb:
        return abs(ya - yb) <= 1
    return True


def _find_matching_entry(bucket: list[dict[str, Any]], key: str, year: int | None) -> int | None:
    """Find an exact normalized title + compatible-year match inside a shelf."""
    if not key:
        return None
    for idx, entry in enumerate(bucket):
        entry_title_key = _base_match_key(_clean_torrent_display_title(str(entry.get("title") or "")))
        entry_raw_key = _base_match_key(entry.get("title"))
        entry_clean_key = _base_match_key(entry.get("clean_title"))
        if key in {entry_title_key, entry_raw_key, entry_clean_key} and _years_compatible(entry.get("year"), year):
            return idx
    return None


@dataclass(frozen=True)
class TorrentTitle:
    hash: str
    kind: str  # "movie" | "tv" | "adult"
    title: str
    match_key: str
    year: int | None
    resolution: str | None
    progress: float
    added_at: float


def describe_torrent(raw: Mapping[str, Any]) -> TorrentTitle | None:
    """Parse a qBittorrent entry into a normalized TorrentTitle, or None if ignored."""
    t_hash = str(raw.get("hash") or "").strip().lower()
    raw_name = str(raw.get("name") or "").strip()
    if not t_hash or not raw_name:
        return None
    is_adult = is_adult_torrent(dict(raw))
    cat = str(raw.get("category") or "").strip().lower()
    if not is_adult and cat and _NON_MEDIA_CAT_RE.search(cat):
        return None
    year, res = _extract_year_and_res(raw_name)
    display_title = _clean_torrent_display_title(raw_name)
    match_key = _base_match_key(display_title)
    try:
        progress = float(raw.get("progress") or 0.0)
    except TypeError, ValueError:
        progress = 0.0
    progress = max(0.0, min(1.0, progress))
    try:
        added_raw = float(raw.get("added_on") or 0.0)
    except TypeError, ValueError:
        added_raw = 0.0
    added_at = added_raw if added_raw > 0 else 0.0
    if is_adult:
        kind = "adult"
    elif bool(_TV_CAT_RE.search(cat)) or bool(_TV_EPISODE_RE.search(raw_name)):
        kind = "tv"
    else:
        kind = "movie"
    return TorrentTitle(
        hash=t_hash,
        kind=kind,
        title=display_title,
        match_key=match_key,
        year=year,
        resolution=res,
        progress=progress,
        added_at=added_at,
    )


def merge_qbit_torrents_into_library(
    overview: dict[str, Any],
    torrents: Sequence[Any],
    vault_unlocked: bool = False,
    *,
    qbit_stale: bool = False,
) -> dict[str, Any]:
    """Merge direct qBittorrent torrents (adult, movie, TV, and uncategorised) into the library.

    - Matches on exact normalized base title + compatible year (never substring `in`),
      so `Avatar` never hides `Avatar: The Way of Water`.
    - When an *arr entry is missing (`has_file: False`) and a direct `qb:` copy is
      finished (`has_file: True`), prefers the finished playable copy while keeping
      any existing *arr `poster_url`, `tmdb_id` and `episode_count`.
    - When an *arr entry has no file and its matching torrent is unfinished, notes
      `download_id` and `download_pct` on the *arr entry.
    - Enforces strict Adult Vault isolation: torrents matching `is_adult_torrent`
      are never returned when `vault_unlocked` is False.
    """
    movies: list[dict[str, Any]] = [dict(e) for e in (overview.get("movies") or [])]
    shows: list[dict[str, Any]] = [dict(e) for e in (overview.get("shows") or [])]
    adult: list[dict[str, Any]] = [dict(e) for e in (overview.get("adult") or [])] if vault_unlocked else []

    seen_ids: set[str] = {
        str(entry["id"]).lower() for bucket in (movies, shows, adult) for entry in bucket if entry.get("id")
    }

    def _upsert(bucket: list[dict[str, Any]], candidate: dict[str, Any], match_key: str, year: int | None) -> None:
        item_id = str(candidate["id"]).lower()
        match_idx = _find_matching_entry(bucket, match_key, year)
        if match_idx is None:
            bucket.append(candidate)
            seen_ids.add(item_id)
            return
        existing = bucket[match_idx]
        existing_has_file = bool(existing.get("has_file"))
        cand_has_file = bool(candidate.get("has_file"))
        # Prefer the finished copy when the *arr entry has no file on disk yet.
        if not existing_has_file and cand_has_file:
            merged_entry = dict(candidate)
            if existing.get("poster_url"):
                merged_entry["poster_url"] = existing["poster_url"]
            if existing.get("tmdb_id"):
                merged_entry["tmdb_id"] = existing["tmdb_id"]
            if existing.get("episode_count"):
                merged_entry["episode_count"] = existing["episode_count"]
            if not merged_entry.get("year") and existing.get("year"):
                merged_entry["year"] = existing["year"]
            if existing.get("title"):
                merged_entry["title"] = existing["title"]
            bucket[match_idx] = merged_entry
            seen_ids.add(item_id)
        elif not existing_has_file and not cand_has_file and "progress_pct" not in existing:
            cand_pct = int(candidate.get("progress_pct") or 0)
            if "download_pct" not in existing or cand_pct > int(existing.get("download_pct") or 0):
                existing["download_id"] = candidate["id"]
                existing["download_pct"] = cand_pct
            seen_ids.add(item_id)

    for raw in torrents:
        if not isinstance(raw, Mapping):
            continue
        desc = describe_torrent(raw)
        if desc is None:
            continue
        item_id = f"qb:{desc.hash}"
        if item_id in seen_ids:
            continue
        if desc.kind == "adult" and not vault_unlocked:
            continue

        has_file = desc.progress >= 0.999
        progress_pct = 100 if has_file else round(desc.progress * 100)
        candidate: dict[str, Any] = {
            "id": item_id,
            "title": desc.title,
            "clean_title": desc.match_key,
            "year": desc.year or 0,
            "type": desc.kind,
            "resolution": desc.resolution,
            "has_file": has_file,
            "progress_pct": progress_pct,
            "monitored": False,
            "poster_url": None,
            "added_at": desc.added_at,
            "episode_count": 0,
            "tmdb_id": 0,
        }
        if desc.kind == "adult":
            _upsert(adult, candidate, desc.match_key, desc.year)
        elif desc.kind == "tv":
            _upsert(shows, candidate, desc.match_key, desc.year)
        else:
            _upsert(movies, candidate, desc.match_key, desc.year)

    return {
        "movies": movies,
        "shows": shows,
        "adult": adult,
        "total_movies": len(movies),
        "total_shows": len(shows),
        "total_adult": len(adult),
        "qbit_stale": qbit_stale,
    }


_MAX_MOVIE_POSTER_LOOKUPS = 20
_MOVIE_POSTER_RETRY_SECONDS = 7 * 86400


def _movie_poster_key(item: dict[str, Any]) -> tuple[str, int] | None:
    """(match key, year) of a direct qBittorrent movie that still needs a poster, else None."""
    key = _base_match_key(item.get("clean_title"))
    year = int(item.get("year") or 0)
    if item.get("poster_url") or not str(item.get("id") or "").startswith("qb:") or not key or not year:
        return None
    return key, year


async def _known_movie_posters() -> dict[tuple[str, int], tuple[str, float]]:
    await ensure_library_mirror_schema()
    async with engine.connect() as conn:
        rows = await conn.execute(text("SELECT match_key, year, filename, checked_at FROM movie_posters"))
        return {(str(r[0]), int(r[1])): (str(r[2]), float(r[3])) for r in rows}


async def attach_direct_movie_posters(overview: dict[str, Any]) -> dict[str, Any]:
    """Add saved TMDB posters to direct qBittorrent movies. Reads SQLite only, never TMDB."""
    wanted = [(item, key) for item in overview.get("movies") or [] if (key := _movie_poster_key(item))]
    if not wanted:
        return overview
    known = await _known_movie_posters()
    for item, key in wanted:
        filename = known.get(key, ("", 0.0))[0]
        if filename:
            item["poster_url"] = f"/api/media/preview/img/{filename}?size=w342"
    return overview


async def refresh_direct_movie_posters(torrents: Sequence[Any]) -> None:
    """Look up TMDB posters for direct qBittorrent movies, a few per run, and save the answers."""
    if not (settings.TMDB_READ_ONLY_API_KEY or "").strip():
        return
    # Adult names must never reach TMDB, so check the raw release name and not just the cleaned title.
    safe = [
        t
        for t in torrents
        if isinstance(t, dict)
        and not is_adult_torrent(t)
        and not is_blocked_adult_query(str(t.get("name") or ""), str(t.get("category") or ""))
    ]
    movies = merge_qbit_torrents_into_library({}, safe)["movies"]
    known = await _known_movie_posters()
    now = time.time()
    lookups = 0
    for item in movies:
        key = _movie_poster_key(item)
        if key is None:
            continue
        saved = known.get(key)
        if saved and (saved[0] or now - saved[1] < _MOVIE_POSTER_RETRY_SECONDS):
            continue
        if lookups >= _MAX_MOVIE_POSTER_LOOKUPS:
            break
        lookups += 1
        try:
            filename = await lookup_movie_poster(str(item["title"]), key[1])
        except TmdbLookupError as exc:
            logger.info("Movie poster lookups stopped until the next sync: %s", exc)
            return
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT OR REPLACE INTO movie_posters (match_key, year, filename, checked_at) "
                    "VALUES (:key, :year, :filename, :now)"
                ),
                {"key": key[0], "year": key[1], "filename": filename or "", "now": now},
            )


async def attach_adult_preview_tokens(
    overview: dict[str, Any],
    session: dict[str, Any],
    vault_unlocked: bool,
) -> dict[str, Any]:
    """Mint Vault-scoped adult preview tokens by matching adult items against cached releases.

    Never mints tokens when the vault is locked and never exposes raw external URLs.
    """
    if not vault_unlocked:
        return overview
    adult_items: list[dict[str, Any]] = list(overview.get("adult") or [])
    if not adult_items:
        return overview

    def _compact(value: Any) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())

    try:
        async with engine.connect() as conn:
            res = await conn.execute(
                text(
                    """
                    SELECT normalized_title, indexer, payload
                    FROM release_cache
                    WHERE is_adult = 1
                    ORDER BY last_seen DESC
                    LIMIT 2000
                    """
                )
            )
            cached_rows = res.fetchall()
    except Exception as exc:
        logger.debug("Adult library preview lookup skipped: %s", exc)
        return overview

    if not cached_rows:
        return overview

    by_compact: dict[str, dict[str, Any]] = {}
    cached_list: list[tuple[str, dict[str, Any]]] = []
    for norm_title, indexer, payload_raw in cached_rows:
        try:
            payload = json.loads(payload_raw) if isinstance(payload_raw, str) else {}
        except TypeError, ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        preview_indexer = resolve_effective_preview_indexer(
            str(payload.get("preview_indexer") or indexer or payload.get("indexer") or "")
        )
        if preview_indexer is None:
            continue
        raw_info = str(payload.get("info_url") or "").strip()
        raw_poster = str(payload.get("poster_url") or "").strip()
        info_url = raw_info if (raw_info and is_allowed_page_url(raw_info, preview_indexer)) else None
        poster_url = raw_poster if (raw_poster and is_allowed_image_url(raw_poster)) else None
        if not info_url and not (poster_url and supports_poster_fallback(preview_indexer)):
            continue
        meta = {
            "indexer": preview_indexer,
            "info_url": info_url,
            "poster_url": poster_url,
        }
        key = _compact(norm_title)
        if key and key not in by_compact:
            by_compact[key] = meta
            cached_list.append((key, meta))

    if not cached_list:
        return overview

    from backend.app.services.streaming import PREVIEW_TOKEN_TTL_SECONDS, create_preview_token

    sub = str(session.get("sub") or "")
    vault_exp = int(session.get("vault_exp", 0) or 0)
    for item in adult_items:
        if item.get("poster_url") or item.get("preview_token"):
            continue
        item_key = _compact(item.get("clean_title") or item.get("title"))
        if not item_key:
            continue
        matched = by_compact.get(item_key)
        if not matched and len(item_key) >= 8:
            for cache_key, meta in cached_list:
                if item_key in cache_key or (len(cache_key) >= 8 and cache_key in item_key):
                    matched = meta
                    break
        if matched:
            item["preview_token"] = create_preview_token(
                {
                    "indexer": matched["indexer"],
                    "info_url": matched["info_url"],
                    "poster_url": matched["poster_url"],
                    "sub": sub,
                },
                vault_exp=vault_exp,
                ttl_seconds=PREVIEW_TOKEN_TTL_SECONDS,
                kind="adult-preview",
            )
    return overview


_SUGGEST_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_SUGGEST_RES_RE = re.compile(r"\b(2160p|4k|uhd|1080p|720p)\b", re.IGNORECASE)


def _extract_year_and_res(title: str, explicit_year: Any = None) -> tuple[int | None, str | None]:
    year: int | None = None
    if isinstance(explicit_year, int) and explicit_year > 1900:
        year = explicit_year
    else:
        ym = _SUGGEST_YEAR_RE.search(title or "")
        if ym:
            year = int(ym.group(1))
    rm = _SUGGEST_RES_RE.search(title or "")
    res: str | None = None
    if rm:
        raw_res = rm.group(1).upper()
        res = "2160p" if raw_res in {"2160P", "4K", "UHD"} else raw_res.lower()
    return year, res


def _extract_trigrams(norm_query: str, max_trigrams: int = 10) -> list[str]:
    """Return unique 3-char trigrams from normalized query tokens (>=3 chars)."""
    seen: set[str] = set()
    out: list[str] = []
    for tok in re.findall(r"[a-z0-9]+", norm_query):
        if len(tok) < 3:
            continue
        for i in range(len(tok) - 2):
            tri = tok[i : i + 3]
            if tri not in seen:
                seen.add(tri)
                out.append(tri)
                if len(out) >= max_trigrams:
                    return out
    return out


def _rank_trigram_candidates(
    norm_query: str,
    rows: Sequence[Any],
    min_score: float = 0.56,
) -> list[tuple[Any, Any]]:
    """Score and filter trigram FTS5 candidate rows to drop weak incidental matches."""
    q_compact = norm_query.replace(" ", "")
    q_tokens = [tok for tok in re.findall(r"[a-z0-9]+", norm_query) if tok]
    scored: list[tuple[float, Any, Any]] = []
    for row in rows:
        title = str(row[0] or "")
        year = row[1]
        norm_title = _normalize_title(title)
        if not norm_title:
            continue
        t_compact = norm_title.replace(" ", "")
        # Compare query against full title and against best token window for multi-word titles
        ratio = max(
            difflib.SequenceMatcher(None, q_compact, t_compact).ratio(),
            difflib.SequenceMatcher(None, norm_query, norm_title).ratio(),
        )
        t_tokens = [tok for tok in re.findall(r"[a-z0-9]+", norm_title) if tok]
        if q_tokens and t_tokens:
            if len(q_tokens) == 1:
                best_tok = max(difflib.SequenceMatcher(None, q_tokens[0], t).ratio() for t in t_tokens)
                ratio = max(ratio, best_tok)
            else:
                tok_scores = [max(difflib.SequenceMatcher(None, qt, tt).ratio() for tt in t_tokens) for qt in q_tokens]
                ratio = max(ratio, sum(tok_scores) / len(tok_scores))
        if ratio >= min_score:
            scored.append((ratio, title, year))
    scored.sort(key=lambda item: (-item[0], item[1].lower()))
    return [(title, year) for _, title, year in scored]


async def suggest_local_prefix(
    query: str,
    vault_unlocked: bool = False,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Fast (<15ms) local SQLite FTS5 + grab_history prefix autocomplete with Vault isolation."""
    norm_q = _normalize_title(query or "")
    if len(norm_q) < 2:
        return []

    await ensure_library_mirror_schema()
    tokens = [tok for tok in re.findall(r"[a-z0-9]+", norm_q) if tok][:8]
    like_pat = f"%{norm_q}%"
    allowed_services = ("radarr", "sonarr", "whisparr") if vault_unlocked else ("radarr", "sonarr")

    suggestions: list[dict[str, Any]] = []
    seen_norm: set[str] = set()

    def _push(title: str, source: str, explicit_year: Any = None) -> None:
        if len(suggestions) >= limit:
            return
        clean = str(title or "").strip()
        if not clean:
            return
        key = _normalize_title(clean)
        if not key or key in seen_norm:
            return
        seen_norm.add(key)
        year, res = _extract_year_and_res(clean, explicit_year=explicit_year)
        suggestions.append({"title": clean, "source": source, "year": year, "res": res})

    try:
        async with engine.connect() as conn:
            lib_rows: Sequence[Any] = []
            if tokens:
                fts_expr = " ".join(f'"{tok}"*' for tok in tokens)
                try:
                    res = await conn.execute(
                        text(
                            """
                            SELECT l.title, l.year
                            FROM library_items_fts f
                            JOIN library_items l ON l.id = f.rowid
                            WHERE library_items_fts MATCH :fts_expr
                              AND lower(l.service) IN :services
                            ORDER BY bm25(library_items_fts)
                            LIMIT :limit
                            """
                        ).bindparams(bindparam("services", expanding=True)),
                        {
                            "fts_expr": fts_expr,
                            "services": list(allowed_services),
                            "limit": int(limit),
                        },
                    )
                    lib_rows = res.fetchall()
                except Exception:
                    lib_rows = []

            if not lib_rows:
                res = await conn.execute(
                    text(
                        """
                        SELECT title, year
                        FROM library_items
                        WHERE lower(service) IN :services
                          AND (lower(title) LIKE :like_pat OR lower(clean_title) LIKE :like_pat)
                        ORDER BY title ASC
                        LIMIT :limit
                        """
                    ).bindparams(bindparam("services", expanding=True)),
                    {
                        "services": list(allowed_services),
                        "like_pat": like_pat,
                        "limit": int(limit),
                    },
                )
                lib_rows = res.fetchall()

            for row in lib_rows:
                _push(row[0], "library", explicit_year=row[1])

            # Typo-tolerant FTS5 trigram fallback when prefix search yields < 3 library hits.
            if len(suggestions) < 3 and len(norm_q) >= 3:
                trigrams = _extract_trigrams(norm_q)
                if trigrams:
                    tri_expr = " OR ".join(f'"{tri}"' for tri in trigrams)
                    try:
                        tri_res = await conn.execute(
                            text(
                                """
                                SELECT l.title, l.year
                                FROM library_items_trigram f
                                JOIN library_items l ON l.id = f.rowid
                                WHERE library_items_trigram MATCH :tri_expr
                                  AND lower(l.service) IN :services
                                ORDER BY bm25(library_items_trigram)
                                LIMIT :limit
                                """
                            ).bindparams(bindparam("services", expanding=True)),
                            {
                                "tri_expr": tri_expr,
                                "services": list(allowed_services),
                                "limit": int(max(limit * 2, 16)),
                            },
                        )
                        tri_rows = tri_res.fetchall()
                        for title, year in _rank_trigram_candidates(norm_q, tri_rows):
                            _push(title, "library", explicit_year=year)
                            if len(suggestions) >= limit:
                                break
                    except Exception as exc:
                        logger.debug("Trigram suggestion fallback skipped: %s", exc)

            if len(suggestions) < limit:
                hist_sql = text(
                    """
                    SELECT title
                    FROM grab_history
                    WHERE lower(title) LIKE :like_pat
                      AND (
                        :vault_unlocked = 1
                        OR (
                          lower(category) NOT IN ('adult', 'xxx')
                          AND lower(category) NOT LIKE '%adult%'
                          AND lower(category) NOT LIKE '%xxx%'
                          AND lower(target) != 'whisparr'
                        )
                      )
                    ORDER BY created_at DESC
                    LIMIT :limit
                    """
                )
                hist_rows = (
                    await conn.execute(
                        hist_sql,
                        {
                            "like_pat": like_pat,
                            "vault_unlocked": 1 if vault_unlocked else 0,
                            "limit": int(limit * 2),
                        },
                    )
                ).fetchall()
                for row in hist_rows:
                    _push(row[0], "history")
                    if len(suggestions) >= limit:
                        break
    except Exception as exc:
        logger.debug("Local prefix suggest skipped: %s", exc)

    return suggestions


async def get_library_audit_rows(vault_unlocked: bool = False) -> list[dict[str, Any]]:
    """Return mirrored library rows with file_path and size_bytes for duplicate/heavy-file audit."""
    await ensure_library_mirror_schema()
    allowed_services = ["radarr", "sonarr", "whisparr"] if vault_unlocked else ["radarr", "sonarr"]
    try:
        async with engine.connect() as conn:
            res = await conn.execute(
                text(
                    """
                    SELECT service, external_id, title, clean_title, year, has_file, file_path, size_bytes
                    FROM library_items
                    WHERE lower(service) IN :services
                    ORDER BY service ASC, title ASC
                    """
                ).bindparams(bindparam("services", expanding=True)),
                {"services": allowed_services},
            )
            return [
                {
                    "service": row[0],
                    "external_id": int(row[1]),
                    "title": row[2],
                    "clean_title": row[3],
                    "year": int(row[4] or 0),
                    "has_file": bool(row[5]),
                    "file_path": row[6] or "",
                    "size_bytes": int(row[7] or 0),
                }
                for row in res.fetchall()
            ]
    except Exception as exc:
        logger.debug("Library audit query failed: %s", exc)
        return []


async def _run_library_sync_step() -> None:
    counts = await sync_library_mirror()
    if counts:
        logger.info("Synced local SQLite FTS5 library mirror: %s", counts)
    fact_items: list[tuple[str, dict[str, Any]]] = []
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT service, title, year, tmdb_id
                    FROM library_items
                    WHERE service IN ('radarr', 'sonarr')
                    """
                )
            )
        ).fetchall()
    for svc, title, year, tmdb_id in rows:
        fact_items.append(
            (
                "tv" if svc == "sonarr" else "movie",
                {"title": str(title or ""), "year": int(year or 0), "tmdb_id": int(tmdb_id or 0)},
            )
        )
    ok, torrents = await qb_client.get_queue_with_status(filter_status="all")
    if ok:
        await refresh_direct_movie_posters(torrents)
        safe_torrents = [
            t
            for t in torrents
            if isinstance(t, dict)
            and not is_adult_torrent(t)
            and not is_blocked_adult_query(str(t.get("name") or ""), str(t.get("category") or ""))
        ]
        direct = merge_qbit_torrents_into_library({}, safe_torrents)
        for item in direct["movies"]:
            fact_items.append(("movie", item))
        for item in direct["shows"]:
            fact_items.append(("tv", item))
    await refresh_title_facts(fact_items)
    await refresh_title_colours()


async def run_library_sync_loop(interval_seconds: int = 600) -> None:
    """Periodic background loop mirroring *arr libraries into SQLite every 10 minutes."""
    from backend.app.services.loop_supervisor import supervise_loop

    await supervise_loop(
        "library_sync",
        _run_library_sync_step,
        interval_seconds=interval_seconds,
    )
