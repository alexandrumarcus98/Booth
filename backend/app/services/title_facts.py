"""Persisted TMDB facts and readable poster colours for non-adult titles."""

from __future__ import annotations

import logging
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import bindparam, text

from backend.app.config import settings
from backend.app.database import engine
from backend.app.services.title_colours import poster_colour
from backend.app.services.tmdb import (
    TmdbLookupError,
    _normalize_match_str,
    fetch_tmdb_image,
    is_blocked_adult_query,
    lookup_title_facts,
)

logger = logging.getLogger("muuvies.title_facts")

MAX_LOOKUPS_PER_RUN = 20
MAX_COLOURS_PER_RUN = 20
RETRY_SECONDS = 7 * 86400

TITLE_FACTS_DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS title_facts (
        kind TEXT NOT NULL,
        name_key TEXT NOT NULL,
        year INTEGER NOT NULL,
        tmdb_id INTEGER NOT NULL DEFAULT 0,
        title TEXT NOT NULL DEFAULT '',
        facts_year INTEGER NOT NULL DEFAULT 0,
        runtime_min INTEGER NOT NULL DEFAULT 0,
        director TEXT NOT NULL DEFAULT '',
        overview TEXT NOT NULL DEFAULT '',
        poster TEXT NOT NULL DEFAULT '',
        backdrop TEXT NOT NULL DEFAULT '',
        colour TEXT NOT NULL DEFAULT '',
        checked_at REAL NOT NULL,
        colour_checked_at REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (kind, name_key, year)
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_title_facts_tmdb ON title_facts (kind, tmdb_id)",
)

TitleKey = tuple[str, str, int]


@dataclass(frozen=True)
class TitleFacts:
    kind: str
    name_key: str
    year: int
    tmdb_id: int
    title: str
    runtime_min: int
    director: str
    overview: str
    poster: str
    backdrop: str
    colour: str


def title_key(kind: str, title: str, year: int) -> TitleKey | None:
    """Return (kind, compact_name_key, year) for a title, or None if the normalised name is empty."""
    name_key = _normalize_match_str(title).replace(" ", "")
    if not name_key:
        return None
    return (kind, name_key, int(year or 0))


def _row_to_facts(row: Any) -> TitleFacts:
    return TitleFacts(
        kind=str(row[0]),
        name_key=str(row[1]),
        year=int(row[2]),
        tmdb_id=int(row[3]),
        title=str(row[4] or ""),
        runtime_min=int(row[5] or 0),
        director=str(row[6] or ""),
        overview=str(row[7] or ""),
        poster=str(row[8] or ""),
        backdrop=str(row[9] or ""),
        colour=str(row[10] or ""),
    )


async def load_facts(keys: Collection[TitleKey]) -> dict[TitleKey, TitleFacts]:
    """Load saved TMDB matches (tmdb_id > 0) for the given title keys."""
    wanted = {k for k in keys if k[0] in ("movie", "tv") and k[1]}
    if not wanted:
        return {}
    name_keys = sorted({k[1] for k in wanted})
    sql = text(
        """
        SELECT kind, name_key, year, tmdb_id, title, runtime_min,
               director, overview, poster, backdrop, colour
        FROM title_facts
        WHERE tmdb_id > 0 AND name_key IN :names
        """
    ).bindparams(bindparam("names", expanding=True))
    out: dict[TitleKey, TitleFacts] = {}
    async with engine.connect() as conn:
        for i in range(0, len(name_keys), 400):
            chunk = name_keys[i : i + 400]
            rows = (await conn.execute(sql, {"names": chunk})).fetchall()
            for row in rows:
                key = (str(row[0]), str(row[1]), int(row[2]))
                if key in wanted:
                    out[key] = _row_to_facts(row)
    return out


async def load_facts_by_tmdb(kind: str, tmdb_id: int) -> TitleFacts | None:
    """Load saved facts for a specific TMDB kind and id, or None."""
    if kind not in ("movie", "tv") or tmdb_id <= 0:
        return None
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    SELECT kind, name_key, year, tmdb_id, title, runtime_min,
                           director, overview, poster, backdrop, colour
                    FROM title_facts
                    WHERE kind = :kind AND tmdb_id = :tmdb_id
                    ORDER BY checked_at DESC
                    LIMIT 1
                    """
                ),
                {"kind": kind, "tmdb_id": int(tmdb_id)},
            )
        ).first()
    return _row_to_facts(row) if row is not None else None


async def refresh_title_facts(
    items: Sequence[tuple[str, dict[str, Any]]],
    *,
    max_lookups: int = MAX_LOOKUPS_PER_RUN,
) -> None:
    """Look up and persist TMDB facts for up to max_lookups non-adult titles."""
    if not (settings.TMDB_READ_ONLY_API_KEY or "").strip():
        return
    if not items or max_lookups <= 0:
        return
    async with engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT kind, name_key, year, tmdb_id, checked_at FROM title_facts"))
        ).fetchall()
    existing: dict[TitleKey, tuple[int, float]] = {
        (str(r[0]), str(r[1]), int(r[2])): (int(r[3]), float(r[4])) for r in rows
    }

    now = time.time()
    lookups = 0
    saved_count = 0
    miss_count = 0
    seen_keys: set[TitleKey] = set()

    for kind, item in items:
        if kind not in ("movie", "tv"):
            continue
        title = str(item.get("title") or "").strip()
        year = int(item.get("year") or 0)
        tmdb_id = int(item.get("tmdb_id") or 0)
        if not title or is_blocked_adult_query(title, "tv" if kind == "tv" else "movies"):
            continue
        if kind == "movie" and not year and tmdb_id <= 0:
            continue
        key = title_key(kind, title, year)
        if key is None or key in seen_keys:
            continue
        seen_keys.add(key)

        saved = existing.get(key)
        if saved and (saved[0] > 0 or now - saved[1] < RETRY_SECONDS):
            continue
        if lookups >= max_lookups:
            break
        lookups += 1
        try:
            found = await lookup_title_facts(kind, title, year=year, tmdb_id=tmdb_id)
        except TmdbLookupError as exc:
            logger.info("Title facts lookup stopped until the next sync (%d saved): %s", saved_count, exc)
            return

        params: dict[str, Any] = {
            "kind": key[0],
            "name_key": key[1],
            "year": key[2],
            "tmdb_id": found.tmdb_id if found else 0,
            "title": found.title if found else "",
            "facts_year": found.year if found else 0,
            "runtime_min": found.runtime_min if found else 0,
            "director": found.director if found else "",
            "overview": found.overview if found else "",
            "poster": found.poster if found else "",
            "backdrop": found.backdrop if found else "",
            "checked_at": now,
        }
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT OR REPLACE INTO title_facts
                        (kind, name_key, year, tmdb_id, title, facts_year, runtime_min,
                         director, overview, poster, backdrop, colour, checked_at, colour_checked_at)
                    VALUES
                        (:kind, :name_key, :year, :tmdb_id, :title, :facts_year, :runtime_min,
                         :director, :overview, :poster, :backdrop, '', :checked_at, 0)
                    """
                ),
                params,
            )
        if found:
            saved_count += 1
        else:
            miss_count += 1

    if lookups:
        logger.info("Title facts: %d saved, %d not found", saved_count, miss_count)


async def refresh_title_colours() -> None:
    """Compute and save poster colours for up to MAX_COLOURS_PER_RUN titles with posters."""
    now = time.time()
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT kind, name_key, year, poster
                    FROM title_facts
                    WHERE tmdb_id > 0
                      AND poster != ''
                      AND colour = ''
                      AND (:now - colour_checked_at) >= :retry
                    ORDER BY colour_checked_at ASC, checked_at DESC
                    LIMIT :limit
                    """
                ),
                {"now": now, "retry": RETRY_SECONDS, "limit": MAX_COLOURS_PER_RUN},
            )
        ).fetchall()

    if not rows:
        return

    saved = 0
    failed = 0
    for kind, name_key, year, poster in rows:
        try:
            fetched = await fetch_tmdb_image(str(poster), size="w342")
            colour = await poster_colour(fetched[0]) if fetched is not None else None
        except Exception as exc:
            failed += 1
            logger.info("Title colour skipped: %s", type(exc).__name__)
            continue
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    UPDATE title_facts
                    SET colour = :colour, colour_checked_at = :now
                    WHERE kind = :kind AND name_key = :name_key AND year = :year
                    """
                ),
                {"colour": colour or "", "now": now, "kind": str(kind), "name_key": str(name_key), "year": int(year)},
            )
        if colour:
            saved += 1
        else:
            failed += 1

    if saved or failed:
        logger.info("Title colours: %d saved, %d failed", saved, failed)
