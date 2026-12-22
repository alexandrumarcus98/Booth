"""Persistent SQLite + FTS5 trigram release index for instant local search hits and warm restarts."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from backend.app.ai_assistant import ai_assistant, is_adult_item
from backend.app.database import engine
from backend.app.models import utcnow
from backend.app.services.cache import make_search_cache_key, search_cache
from backend.app.services.search_scoring import _normalize_title

logger = logging.getLogger("muuvies.release_cache")

RELEASE_CACHE_TTL_DAYS = 30
RELEASE_CACHE_MAX_ROWS = 200_000
_MAX_CANDIDATE_PAGES = 8

_TRANSIENT_PAYLOAD_KEYS = frozenset(
    {
        "preview_token",
        "already_grabbed",
        "cached_seen_at",
        "cached_age_minutes",
        # Library matching depends on the searcher's vault state (a public release can match a Whisparr title),
        # so it is recomputed per request and never persisted or replayed.
        "in_library",
        "library_item_id",
        "library_item_title",
    }
)
_WORD_RE = re.compile(r"[a-z0-9]+")


def _normalize_search_text(raw: str) -> str:
    """Normalize a release title or query for trigram FTS5 matching."""
    norm = _normalize_title(raw or "")
    if norm:
        return norm
    return " ".join(_WORD_RE.findall((raw or "").lower())).strip()


def _json_default(value: Any) -> Any:
    """Nested pydantic models (e.g. QualityBadge) are stored as plain dicts, not their string repr."""
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    return str(value)


_LIBRARY_BADGE_LABEL = "in library"


def _is_library_badge(badge: Any) -> bool:
    label = badge.get("label") if isinstance(badge, dict) else getattr(badge, "label", "")
    return str(label or "").strip().lower() == _LIBRARY_BADGE_LABEL


def _strip_library_badge(item: dict[str, Any]) -> None:
    """The 'In Library' badge comes from per-request library matching (vault-dependent); never persist or replay it."""
    badges = item.get("badges")
    if isinstance(badges, list):
        item["badges"] = [b for b in badges if not _is_library_badge(b)]


def _serialize_payload(item: dict[str, Any]) -> str:
    clean = {k: v for k, v in item.items() if k not in _TRANSIENT_PAYLOAD_KEYS}
    _strip_library_badge(clean)
    return json.dumps(clean, separators=(",", ":"), default=_json_default)


def _as_utc_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _as_utc_naive(dt: datetime) -> datetime:
    return _as_utc_aware(dt).replace(tzinfo=None)


def _sqlite_dt(dt: datetime) -> str:
    return _as_utc_naive(dt).isoformat(sep=" ")


def _parse_db_timestamp(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except ValueError:
        return None


def _is_games_row(row: dict[str, Any]) -> bool:
    cat_id = row.get("category_id")
    if isinstance(cat_id, int) and 4000 <= cat_id < 5000:
        return True
    return "game" in str(row.get("category") or "").lower()


def _matches_category_filter(row: dict[str, Any], cat_low: str) -> bool:
    if cat_low in ("games", "game", "pc games"):
        return _is_games_row(row) and not (bool(row.get("is_adult")) or is_adult_item(row))
    if not cat_low or cat_low == "all":
        # Games only appear under their own tab, never in the mixed "All" view.
        return not _is_games_row(row)
    adult = bool(row.get("is_adult")) or is_adult_item(row)
    if cat_low in ("adult", "xxx"):
        return adult
    if adult:
        return False
    cat_id = row.get("category_id")
    cat_text = str(row.get("category") or "").lower()
    if cat_low in ("tv", "tv shows", "shows", "series"):
        if isinstance(cat_id, int) and 5000 <= cat_id < 6000:
            return True
        return "tv" in cat_text or "series" in cat_text or "shows" in cat_text
    if cat_low in ("movies", "movie"):
        if isinstance(cat_id, int) and 2000 <= cat_id < 3000:
            return True
        if isinstance(cat_id, int) and 5000 <= cat_id < 6000:
            return False
        if "tv" in cat_text or "series" in cat_text or "shows" in cat_text:
            return False
        return "movie" in cat_text or "film" in cat_text
    return True


async def upsert_releases(
    rows: Sequence[dict[str, Any]],
    *,
    query: str,
    category: str = "All",
    now: datetime | None = None,
) -> int:
    """Upsert enriched/actionable releases into SQLite release_cache (trigger updates FTS5 trigram index)."""
    if not rows:
        return 0
    stamp = _sqlite_dt(now or utcnow())
    clean_query = (query or "").strip()[:512]
    cat_fallback = (category or "Other").strip()[:64] or "Other"

    records: list[dict[str, Any]] = []
    seen_guids: set[str] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        guid = str(item.get("guid") or "").strip()[:512]
        title = str(item.get("title") or "").strip()
        if not guid or not title or guid in seen_guids:
            continue
        seen_guids.add(guid)
        adult = bool(item.get("is_adult")) or is_adult_item(item)
        norm_title = _normalize_search_text(title)[:512]
        if not norm_title:
            norm_title = title.lower()[:512]
        payload_item = dict(item)
        payload_item["is_adult"] = adult
        records.append(
            {
                "guid": guid,
                "normalized_title": norm_title,
                "indexer": str(item.get("indexer") or "Unknown")[:128],
                "category": str(item.get("category") or cat_fallback)[:64],
                "is_adult": 1 if adult else 0,
                "size": max(0, int(item.get("size") or 0)),
                "seeders": max(0, int(item.get("seeders") or 0)),
                "publish_date": str(item["publish_date"])[:64] if item.get("publish_date") else None,
                "payload": _serialize_payload(payload_item),
                "first_seen": stamp,
                "last_seen": stamp,
                "last_query": clean_query,
            }
        )

    if not records:
        return 0

    sql = text(
        """
        INSERT INTO release_cache (
            guid, normalized_title, indexer, category, is_adult, size, seeders,
            publish_date, payload, first_seen, last_seen, last_query
        ) VALUES (
            :guid, :normalized_title, :indexer, :category, :is_adult, :size, :seeders,
            :publish_date, :payload, :first_seen, :last_seen, :last_query
        )
        ON CONFLICT(guid) DO UPDATE SET
            normalized_title = excluded.normalized_title,
            indexer = excluded.indexer,
            category = excluded.category,
            is_adult = excluded.is_adult,
            size = excluded.size,
            seeders = excluded.seeders,
            publish_date = COALESCE(excluded.publish_date, release_cache.publish_date),
            payload = excluded.payload,
            last_seen = excluded.last_seen,
            last_query = CASE WHEN excluded.last_query != '' THEN excluded.last_query ELSE release_cache.last_query END
        """
    )

    try:
        async with engine.begin() as conn:
            await conn.execute(sql, records)
        return len(records)
    except Exception as exc:
        logger.debug("release_cache upsert skipped: %s", exc)
        return 0


async def query_release_cache(
    query: str,
    *,
    category: str = "All",
    vault_unlocked: bool = False,
    limit: int = 80,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Query persistent release_cache via FTS5 trigram index, enforcing Adult Vault isolation."""
    cat_low = (category or "all").strip().lower()
    if (cat_low in ("adult", "xxx") or "adult" in cat_low) and not vault_unlocked:
        return []

    norm_q = _normalize_search_text(query)
    tokens = [tok for tok in _WORD_RE.findall(norm_q) if tok][:8]
    if not tokens:
        return []
    # _normalize_title drops quality tokens and everything after them ("Dune 2160p" -> "dune"). Keep what it
    # dropped as qualifiers and require them on each cached row, so cached rows match what the user typed.
    qualifiers = [tok for tok in _WORD_RE.findall((query or "").lower()) if tok not in set(_WORD_RE.findall(norm_q))][
        :8
    ]

    current_utc = _as_utc_aware(now or utcnow())
    cutoff_naive = _sqlite_dt(current_utc - timedelta(days=RELEASE_CACHE_TTL_DAYS))
    fetch_limit = max(1, min(250, int(limit) * 2))

    # FTS5 trigram requires >=3-character terms; fall back to LIKE for 1-2 character queries.
    trigram_tokens = [tok for tok in tokens if len(tok) >= 3]
    adult_filter: int | None
    if cat_low in ("adult", "xxx") or "adult" in cat_low:
        adult_filter = 1
    elif not vault_unlocked:
        adult_filter = 0
    else:
        adult_filter = None

    async def _fetch_page(offset: int) -> list[Any]:
        try:
            async with engine.connect() as conn:
                if trigram_tokens:
                    fts_expr = " ".join(f'"{tok}"' for tok in trigram_tokens)
                    sql = text(
                        """
                        SELECT r.payload, r.seeders, r.last_seen, r.is_adult
                        FROM release_cache_fts f
                        JOIN release_cache r ON r.id = f.rowid
                        WHERE release_cache_fts MATCH :fts_expr
                          AND r.last_seen >= :cutoff
                          AND (:adult_filter IS NULL OR r.is_adult = :adult_filter)
                        ORDER BY r.last_seen DESC, r.seeders DESC
                        LIMIT :limit OFFSET :offset
                        """
                    )
                    rows = (
                        await conn.execute(
                            sql,
                            {
                                "fts_expr": fts_expr,
                                "cutoff": cutoff_naive,
                                "adult_filter": adult_filter,
                                "limit": fetch_limit,
                                "offset": offset,
                            },
                        )
                    ).fetchall()
                else:
                    like_pat = f"%{norm_q}%"
                    sql = text(
                        """
                        SELECT r.payload, r.seeders, r.last_seen, r.is_adult
                        FROM release_cache r
                        WHERE r.normalized_title LIKE :like_pat
                          AND r.last_seen >= :cutoff
                          AND (:adult_filter IS NULL OR r.is_adult = :adult_filter)
                        ORDER BY r.last_seen DESC, r.seeders DESC
                        LIMIT :limit OFFSET :offset
                        """
                    )
                    rows = (
                        await conn.execute(
                            sql,
                            {
                                "like_pat": like_pat,
                                "cutoff": cutoff_naive,
                                "adult_filter": adult_filter,
                                "limit": fetch_limit,
                                "offset": offset,
                            },
                        )
                    ).fetchall()
                return list(rows)
        except Exception as exc:
            logger.debug("release_cache query skipped: %s", exc)
            return []

    results: list[dict[str, Any]] = []
    # The category filter runs after SQL, so page through candidates until enough rows match (bounded).
    for page in range(_MAX_CANDIDATE_PAGES):
        rows = await _fetch_page(page * fetch_limit)
        if not rows:
            break
        for raw_payload, db_seeders, raw_last_seen, db_is_adult in rows:
            if db_is_adult and not vault_unlocked:
                continue
            try:
                item = json.loads(raw_payload)
            except (TypeError, ValueError) as exc:
                logger.debug("release_cache skipped malformed payload: %s", exc)
                continue
            if not isinstance(item, dict):
                continue
            if not vault_unlocked and is_adult_item(item):
                continue
            if not _matches_category_filter(item, cat_low):
                continue
            if qualifiers:
                title_words = set(_WORD_RE.findall(str(item.get("title") or "").lower()))
                if not all(q in title_words for q in qualifiers):
                    continue
            # Ensure short tokens (<3 chars) also match when trigram filtered only longer tokens.
            if trigram_tokens and len(trigram_tokens) < len(tokens):
                hay = _normalize_search_text(str(item.get("title") or ""))
                if not all(tok in hay for tok in tokens):
                    continue

            seen_dt = _parse_db_timestamp(raw_last_seen) or current_utc
            age_min = max(0, int((current_utc - seen_dt).total_seconds() // 60))
            item["seeders"] = int(db_seeders if db_seeders is not None else (item.get("seeders") or 0))
            item["cached_seen_at"] = seen_dt.isoformat()
            item["cached_age_minutes"] = age_min
            for key in _TRANSIENT_PAYLOAD_KEYS - {"cached_seen_at", "cached_age_minutes"}:
                item.pop(key, None)  # rows stored before these became transient
            _strip_library_badge(item)
            results.append(item)
            if len(results) >= limit:
                return results
        if len(rows) < fetch_limit:
            break
    return results


async def prune_release_cache(
    now: datetime | None = None,
    *,
    max_rows: int = RELEASE_CACHE_MAX_ROWS,
    retention_days: int = RELEASE_CACHE_TTL_DAYS,
) -> int:
    """Prune release_cache rows older than retention_days and cap total rows at max_rows."""
    current_naive = _as_utc_naive(now or utcnow())
    cutoff = (current_naive - timedelta(days=max(1, int(retention_days)))).isoformat(sep=" ")
    deleted = 0
    try:
        async with engine.begin() as conn:
            res_old = await conn.execute(
                text("DELETE FROM release_cache WHERE last_seen < :cutoff"),
                {"cutoff": cutoff},
            )
            deleted += int(getattr(res_old, "rowcount", 0) or 0)

            total = int((await conn.execute(text("SELECT COUNT(*) FROM release_cache"))).scalar() or 0)
            excess = total - max(1, int(max_rows))
            if excess > 0:
                res_cap = await conn.execute(
                    text(
                        """
                        DELETE FROM release_cache
                        WHERE id IN (
                            SELECT id FROM release_cache
                            ORDER BY last_seen ASC, id ASC
                            LIMIT :excess
                        )
                        """
                    ),
                    {"excess": excess},
                )
                deleted += int(getattr(res_cap, "rowcount", 0) or 0)
    except Exception as exc:
        logger.debug("release_cache prune skipped: %s", exc)
    if deleted:
        logger.info("release_cache pruned %d rows", deleted)
    return deleted


async def seed_search_cache_from_release_cache(
    *,
    max_queries: int = 25,
    max_rows_per_query: int = 100,
    now: datetime | None = None,
) -> int:
    """Seed in-memory search_cache on startup from recent non-adult release_cache queries."""
    current_utc = _as_utc_aware(now or utcnow())
    cutoff_naive = _sqlite_dt(current_utc - timedelta(days=RELEASE_CACHE_TTL_DAYS))
    try:
        async with engine.connect() as conn:
            q_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT last_query, MAX(last_seen) AS latest
                        FROM release_cache
                        WHERE is_adult = 0 AND last_query != '' AND last_seen >= :cutoff
                        GROUP BY last_query
                        ORDER BY latest DESC
                        LIMIT :limit
                        """
                    ),
                    {"cutoff": cutoff_naive, "limit": max(1, int(max_queries))},
                )
            ).fetchall()
    except Exception as exc:
        logger.debug("release_cache startup seed skipped: %s", exc)
        return 0

    seeded = 0
    for raw_query, _ in q_rows:
        q_text = str(raw_query or "").strip()
        if not q_text:
            continue
        cache_key = make_search_cache_key(q_text, "All", False, deep=False)
        if search_cache.get(cache_key) is not None:
            continue
        try:
            async with engine.connect() as conn:
                item_rows = (
                    await conn.execute(
                        text(
                            """
                            SELECT payload, seeders, last_seen
                            FROM release_cache
                            WHERE is_adult = 0 AND last_query = :q AND last_seen >= :cutoff
                            ORDER BY seeders DESC, last_seen DESC
                            LIMIT :limit
                            """
                        ),
                        {"q": q_text, "cutoff": cutoff_naive, "limit": max(1, int(max_rows_per_query))},
                    )
                ).fetchall()
        except Exception as exc:
            logger.debug("release_cache startup seed query failed: %s", exc)
            continue

        parsed: list[dict[str, Any]] = []
        for raw_payload, db_seeders, raw_last_seen in item_rows:
            try:
                item = json.loads(raw_payload)
            except (TypeError, ValueError) as exc:
                logger.debug("release_cache startup seed skipped malformed payload: %s", exc)
                continue
            if not isinstance(item, dict) or is_adult_item(item) or _is_games_row(item):
                continue
            seen_dt = _parse_db_timestamp(raw_last_seen) or current_utc
            item["seeders"] = int(db_seeders if db_seeders is not None else (item.get("seeders") or 0))
            item["cached_seen_at"] = seen_dt.isoformat()
            item["cached_age_minutes"] = max(0, int((current_utc - seen_dt).total_seconds() // 60))
            for key in _TRANSIENT_PAYLOAD_KEYS - {"cached_seen_at", "cached_age_minutes"}:
                item.pop(key, None)
            _strip_library_badge(item)
            parsed.append(item)

        if not parsed:
            continue
        enriched, summary = ai_assistant.enrich_and_score_heuristically(
            query=q_text,
            releases=parsed,
            library_items=[],
        )
        search_cache.set_stale(cache_key, (enriched, summary))
        seeded += 1

    if seeded:
        logger.info("Seeded search_cache with %d recent queries from release_cache", seeded)
    return seeded
