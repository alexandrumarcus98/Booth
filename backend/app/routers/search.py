import asyncio
import json
import logging
import math
import re
import time
import unicodedata
from collections.abc import AsyncIterator
from typing import Any

import sentry_sdk
from fastapi import BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai_assistant import ai_assistant, is_adult_item
from backend.app.database import get_db
from backend.app.routers._access import user_router
from backend.app.schemas import (
    CuratorRequest,
    CuratorResponse,
    SearchLogItem,
    SearchRequest,
    SearchResponse,
    SearchResultItem,
    SearchSuggestionItem,
    SearchSuggestionsResponse,
    SmartRankingSummary,
)
from backend.app.security import check_vault_unlocked, get_current_session
from backend.app.services import media_db
from backend.app.services.adult_preview import (
    is_allowed_image_url,
    is_allowed_page_url,
    resolve_effective_preview_indexer,
    supports_poster_fallback,
)
from backend.app.services.cache import (
    _PROWLARR_CACHE,
    CACHE_TTL_SECONDS,
    MAX_CACHE_ENTRIES,
    POPULAR_MEDIA_CATALOGUE,
    make_search_cache_key,
    search_cache,
)
from backend.app.services.film_groups import group_films
from backend.app.services.library_mirror import query_library_fts, suggest_local_prefix
from backend.app.services.prowlarr import (
    _search_deep_var,
    _search_meta_var,
    prowlarr_client,
)
from backend.app.services.queue_actions import get_visible_torrents
from backend.app.services.release_cache import query_release_cache, upsert_releases
from backend.app.services.release_parse import sort_by_resolution_desc
from backend.app.services.search_scoring import (
    _build_dedup_key,
    _normalize_title,
    deduplicate_and_score_results,
    expand_deep_queries,
    fuse_deep_search_lists,
    matches_format_filter,
)
from backend.app.services.series_groups import group_series
from backend.app.services.streaming import (
    PREVIEW_TOKEN_TTL_SECONDS,
    create_preview_token,
)
from backend.app.services.title_facts import refresh_title_facts

expand_search_queries = expand_deep_queries

__all__ = [
    "CACHE_TTL_SECONDS",
    "MAX_CACHE_ENTRIES",
    "_PROWLARR_CACHE",
    "_build_dedup_key",
    "_normalize_title",
    "deduplicate_and_score_results",
    "expand_deep_queries",
    "expand_search_queries",
    "fuse_deep_search_lists",
    "router",
    "suggest_router",
]

router = user_router(prefix="/api/search", tags=["Unified Search"])
suggest_router = user_router(prefix="/api", tags=["Unified Search"])
_search_fact_tasks: set[asyncio.Task[None]] = set()


async def _record_search_log(
    query: str,
    category: str,
    ai_smart_search: bool,
    ai_used: bool,
    result_count: int,
    vault_scoped: bool = False,
    duration_ms: int | None = None,
    indexer_timings: dict[str, int] | None = None,
    timed_out_indexers: list[str] | None = None,
) -> None:
    """Persist search log asynchronously in a detached DB session.

    ``vault_scoped``: the search ran with the vault open, so its text may be
    adult even under "All". Such rows are never suggested to a locked session.
    """
    await media_db.write_search_log_bg(
        query=query,
        category=category,
        parsed_filters=json.dumps({"ai_smart_search": ai_smart_search, "vault": bool(vault_scoped)}),
        ai_used=ai_used,
        result_count=result_count,
        duration_ms=duration_ms,
        indexer_timings=indexer_timings,
        timed_out_indexers=timed_out_indexers,
    )


def _mint_preview_token_for_row(row: dict[str, Any], session: dict) -> str | None:
    """Mint a per-response Fernet preview token without mutating cached result dicts."""
    if not check_vault_unlocked(session) or not is_adult_item(row):
        return None
    preview_indexer = resolve_effective_preview_indexer(str(row.get("preview_indexer") or row.get("indexer") or ""))
    if preview_indexer is None:
        return None
    raw_info = str(row.get("info_url") or "").strip()
    raw_poster = str(row.get("poster_url") or "").strip()
    info_url = raw_info if (raw_info and is_allowed_page_url(raw_info, preview_indexer)) else None
    poster_url = raw_poster if (raw_poster and is_allowed_image_url(raw_poster)) else None
    if not info_url and not (poster_url and supports_poster_fallback(preview_indexer)):
        return None
    return create_preview_token(
        {
            "indexer": preview_indexer,
            "info_url": info_url,
            "poster_url": poster_url,
            "sub": str(session.get("sub") or ""),
        },
        vault_exp=int(session.get("vault_exp", 0) or 0),
        ttl_seconds=PREVIEW_TOKEN_TTL_SECONDS,
        kind="adult-preview",
    )


def has_resolvable_download(item: dict[str, Any]) -> bool:
    """Return True if a Prowlarr release has a download URL, magnet URI, or infoHash."""
    return any(
        str(item.get(k) or "").strip()
        for k in (
            "download_url",
            "magnet_url",
            "info_hash",
            "downloadUrl",
            "magnetUrl",
            "infoHash",
        )
    )


async def _load_grab_history(vault_unlocked: bool, db: AsyncSession | None = None):
    return await media_db.list_grabbed_hashes_and_titles(vault_unlocked=vault_unlocked, db=db)


_VIDEO_EXT_SUFFIX_RE = re.compile(r"\.(?:mkv|mp4|m4v|avi|mov|webm|ts|m2ts)$", re.IGNORECASE)


async def _load_active_torrent_keys(vault_unlocked: bool) -> tuple[set[str], set[str]]:
    """Return (hashes, titles) currently present in qBittorrent visible to the caller."""
    try:
        torrents = await asyncio.wait_for(get_visible_torrents(vault_unlocked=vault_unlocked), timeout=1.5)
    except Exception:
        return set(), set()
    active_hashes: set[str] = set()
    active_titles: set[str] = set()
    for t in torrents:
        h = str(t.get("hash") or "").strip().lower()
        if h:
            active_hashes.add(h)
        name = str(t.get("name") or "").strip().lower()
        if name:
            active_titles.add(name)
            stripped = _VIDEO_EXT_SUFFIX_RE.sub("", name).strip()
            if stripped:
                active_titles.add(stripped)
    return active_hashes, active_titles


def _is_already_grabbed(
    item: dict[str, Any],
    active_hashes: set[str],
    active_titles: set[str],
) -> bool:
    ih = str(item.get("info_hash") or "").strip().lower()
    if ih and ih in active_hashes:
        return True
    title = str(item.get("title") or "").strip().lower()
    if not title:
        return False
    stripped = _VIDEO_EXT_SUFFIX_RE.sub("", title).strip()
    return title in active_titles or (bool(stripped) and stripped in active_titles)


def _annotate_actionable_releases(
    raw_results: list[dict[str, Any]],
    active_hashes: set[str],
    active_titles: set[str],
) -> list[dict[str, Any]]:
    """Filter ungrabbable releases and mark releases currently present in qBittorrent."""
    actionable: list[dict[str, Any]] = []
    for item in raw_results:
        if not has_resolvable_download(item):
            continue
        item["can_grab"] = True
        item["already_grabbed"] = _is_already_grabbed(item, active_hashes, active_titles)
        actionable.append(item)
    return actionable


_CACHE_QUERY_RE = re.compile(r"[^a-z0-9]+")
MAX_SEARCH_RESULTS = 500
_EXPANDABLE_FORMATS = frozenset({"2160p", "1080p", "720p", "480p", "vr"})


def _prowlarr_cache_key(
    query: str,
    category: str,
    vault_unlocked: bool,
    expand_format: str | None = None,
) -> tuple[str, str, bool] | tuple[str, str, bool, str]:
    """Canonical TTL cache key keeping qualifiers (e.g. 2160p/4k) and Adult Vault state distinct.

    format_filter is excluded so switching formats reuses the same upstream set.
    Only explicit resolution expansion ("Find more <res>") caches under its own key.
    """
    decomposed = unicodedata.normalize("NFKD", query or "")
    ascii_lower = decomposed.encode("ascii", "ignore").decode("ascii").lower()
    norm_q = _CACHE_QUERY_RE.sub(" ", ascii_lower).strip()
    cat = category.strip().lower()
    exp = (expand_format or "").strip().lower()
    if exp and exp != "all":
        return (norm_q, cat, bool(vault_unlocked), f"expand:{exp}")
    return (norm_q, cat, bool(vault_unlocked))


async def _fetch_prowlarr_with_cache(
    query: str,
    category: str,
    vault_unlocked: bool,
    limit: int,
    expand_format: str | None = None,
) -> list[dict[str, Any]]:
    key = _prowlarr_cache_key(query, category, vault_unlocked, expand_format=expand_format)
    deep_mode = _search_deep_var.get()
    if not deep_mode:
        cached = _PROWLARR_CACHE.get(key)
        if cached is not None:
            return [dict(item) for item in cached]

    search_kwargs: dict[str, Any] = {
        "query": query,
        "category": category,
        "vault_unlocked": vault_unlocked,
        "limit": limit,
    }
    exp = (expand_format or "").strip().lower()
    if exp and exp != "all":
        search_kwargs["format_filter"] = exp
    meta_sink = _search_meta_var.get()
    if meta_sink is None:
        meta_sink = {}
        tok = _search_meta_var.set(meta_sink)
        try:
            results = await prowlarr_client.search(**search_kwargs)
        finally:
            _search_meta_var.reset(tok)
    else:
        results = await prowlarr_client.search(**search_kwargs)
    if not deep_mode and results and not meta_sink.get("timed_out_indexers"):
        _PROWLARR_CACHE.set(key, [dict(item) for item in results])
    return list(results or [])


async def _fetch_deep_search_lists(
    queries: list[str],
    category: str,
    vault_unlocked: bool,
    limit: int,
    expand_format: str | None = None,
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Execute uncached expanded queries with Semaphore(2) and 200ms stagger to avoid 429."""
    sem = asyncio.Semaphore(2)
    uncached_order = (
        list(queries)
        if _search_deep_var.get()
        else [
            q
            for q in queries
            if _PROWLARR_CACHE.get(_prowlarr_cache_key(q, category, vault_unlocked, expand_format=expand_format))
            is None
        ]
    )
    stagger_index = {q: idx for idx, q in enumerate(uncached_order)}

    async def _run_one(q: str) -> list[dict[str, Any]]:
        delay_idx = stagger_index.get(q)
        if delay_idx is None:
            return await _fetch_prowlarr_with_cache(q, category, vault_unlocked, limit, expand_format=expand_format)
        if delay_idx > 0:
            await asyncio.sleep(0.2 * delay_idx)
        async with sem:
            return await _fetch_prowlarr_with_cache(q, category, vault_unlocked, limit, expand_format=expand_format)

    raw_lists = await asyncio.gather(
        *[_run_one(q) for q in queries],
        return_exceptions=True,
    )
    logger = logging.getLogger("muuvies.search")
    collected: list[tuple[str, list[dict[str, Any]]]] = []
    for q, res in zip(queries, raw_lists, strict=True):
        if isinstance(res, BaseException):
            logger.warning("Deep search sub-query '%s' failed: %s", q, res)
            continue
        collected.append((q, list(res or [])))
    return collected


def _is_games_category(category: str) -> bool:
    return (category or "").strip().lower() in {"games", "game", "pc games"}


async def _library_lookup(query: str, category: str, vault_unlocked: bool) -> list[dict[str, Any]]:
    """Library mirror hits; the *arr mirror only holds movies and series, so Games skips it."""
    if _is_games_category(category):
        return []
    return await query_library_fts(query_terms=query, vault_unlocked=vault_unlocked)


async def _execute_live_search(
    query: str,
    category: str,
    vault_unlocked: bool,
    limit: int,
    db: AsyncSession | None = None,
    deep: bool = False,
    expand_format: str | None = None,
    meta_sink: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], SmartRankingSummary | None]:
    """Run Prowlarr lookup (cached) + FTS5 mirror + WSM/RRF deduplication + heuristic scoring."""
    active_coro = _load_active_torrent_keys(vault_unlocked=vault_unlocked)
    mirror_coro = _library_lookup(query, category, vault_unlocked)

    deep_tok = _search_deep_var.set(deep)
    meta_tok = _search_meta_var.set(meta_sink)
    try:
        if deep:
            history_res, (grabbed_hashes, grabbed_titles), library_matches = await asyncio.gather(
                _load_grab_history(vault_unlocked=vault_unlocked, db=db),
                active_coro,
                mirror_coro,
            )
        else:
            prowlarr_coro = _fetch_prowlarr_with_cache(
                query=query,
                category=category,
                vault_unlocked=vault_unlocked,
                limit=limit,
                expand_format=expand_format,
            )
            raw_results, (grabbed_hashes, grabbed_titles), library_matches = await asyncio.gather(
                prowlarr_coro,
                active_coro,
                mirror_coro,
            )
            history_res = []

        history_rows = history_res or []

        if deep:
            norm_q = _normalize_title(query)
            history_aliases = [
                row[1]
                for row in history_rows
                if row[1] and (norm_q in _normalize_title(row[1]) or _normalize_title(row[1]) in norm_q)
            ]
            local_aliases = [
                *[str(m.get("clean_title") or m.get("title") or "") for m in library_matches],
                *history_aliases,
            ]
            queries = expand_deep_queries(
                query=query,
                category=category,
                library_items=library_matches,
                local_aliases=[a for a in local_aliases if a],
            )
            sub_lists = await _fetch_deep_search_lists(
                queries=queries,
                category=category,
                vault_unlocked=vault_unlocked,
                limit=limit,
                expand_format=expand_format,
            )
            ranked_lists: list[list[dict[str, Any]]] = []
            for sub_q, raw_sub in sub_lists:
                actionable_sub = _annotate_actionable_releases(raw_sub, grabbed_hashes, grabbed_titles)
                scored_sub = deduplicate_and_score_results(
                    query=sub_q,
                    raw_results=actionable_sub,
                    category=category,
                )
                if scored_sub:
                    ranked_lists.append(scored_sub)
            merged_results = fuse_deep_search_lists(ranked_lists, k=60, wsm_weight=0.35)
        else:
            actionable_results = _annotate_actionable_releases(raw_results, grabbed_hashes, grabbed_titles)
            merged_results = deduplicate_and_score_results(
                query=query,
                raw_results=actionable_results,
                category=category,
            )
    finally:
        _search_deep_var.reset(deep_tok)
        _search_meta_var.reset(meta_tok)

    score_query = f"{query} {expand_format}" if (expand_format or "").strip().lower() == "2160p" else query
    enriched, summary = ai_assistant.enrich_and_score_heuristically(
        query=score_query,
        releases=merged_results[:MAX_SEARCH_RESULTS],
        library_items=library_matches,
    )
    return enriched[:MAX_SEARCH_RESULTS], summary


@suggest_router.get("/suggest")
async def get_local_suggest(
    q: str = Query(""),
    session: dict = Depends(get_current_session),
) -> list[dict[str, Any]]:
    """Ultra-fast (<15ms) local SQLite FTS5 + grab_history prefix autocomplete."""
    vault_unlocked = check_vault_unlocked(session)
    return await suggest_local_prefix(query=q, vault_unlocked=vault_unlocked, limit=8)


@router.get("/suggestions", response_model=SearchSuggestionsResponse)
async def get_search_suggestions(
    q: str = Query(..., min_length=1),
    category: str = Query("All"),
    session: dict = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
):
    """Instant Instagram/TikTok-style autocomplete suggestions (<5ms)."""
    vault_unlocked = check_vault_unlocked(session)
    q_clean = q.strip().lower()
    matches: list[SearchSuggestionItem] = []
    seen_titles = set()

    for item in POPULAR_MEDIA_CATALOGUE:
        t = str(item["title"])
        raw_yr = item.get("year")
        if q_clean in t.lower() and t.lower() not in seen_titles:
            matches.append(
                SearchSuggestionItem(
                    title=t,
                    category=str(item["category"]),
                    year=raw_yr if isinstance(raw_yr, int) else None,
                    source="trending",
                )
            )
            seen_titles.add(t.lower())
            if len(matches) >= 8:
                break

    if len(matches) < 8:
        escaped_q = q_clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = await media_db.list_search_log_suggestions(
            db,
            escaped_q=escaped_q,
            vault_unlocked=vault_unlocked,
            limit=10,
        )
        for sq, scat in rows:
            if sq.lower() not in seen_titles:
                matches.append(
                    SearchSuggestionItem(
                        title=sq,
                        category=scat or "Search History",
                        source="history",
                    )
                )
                seen_titles.add(sq.lower())
                if len(matches) >= 8:
                    break

    return SearchSuggestionsResponse(query=q, suggestions=matches)


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


def _smart_sort_key(row: dict[str, Any]) -> tuple[int, float, int]:
    score = row.get("muuvies_score")
    if score is None:
        score = row.get("quality_score") or 0
    return (
        1 if row.get("ai_pick") else 0,
        float(score),
        int(row.get("seeders") or 0),
    )


def _serialize_search_item(row: dict[str, Any], session: dict, vault_unlocked: bool) -> dict[str, Any]:
    return SearchResultItem(
        **row,
        preview_token=_mint_preview_token_for_row(row, session) if vault_unlocked else None,
    ).model_dump(mode="json")


@router.get(
    "/stream",
    operation_id="stream_search_results",
    responses={
        200: {
            "description": "Server-Sent Events stream (`local`, per-indexer `batch`, and final `done`).",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def stream_search_results(
    request: Request,
    background_tasks: BackgroundTasks,
    q: str = Query(..., min_length=1),
    cat: str | None = Query(None),
    category: str = Query("All"),
    deep: bool = Query(False),
    limit: int = Query(100, ge=1, le=200),
    prefetch: bool = Query(False),
    session: dict = Depends(get_current_session),
):
    """Stream search results via SSE: immediate `local` event, per-indexer `batch` events, and final `done`."""
    effective_category = (cat if cat is not None and cat.strip() else category) or "All"
    cat_low = effective_category.strip().lower()
    is_adult_cat = "adult" in cat_low or cat_low == "xxx"
    vault_unlocked = check_vault_unlocked(session)

    # Identical stealth 404 guard as POST /api/search when vault is locked (covers both adult and xxx aliases).
    if is_adult_cat and not vault_unlocked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not Found",
        )

    is_prefetch = prefetch or request.headers.get("x-prefetch", "").strip() == "1"
    use_shared_cache = limit >= 100
    cache_key = make_search_cache_key(q, effective_category, vault_unlocked, deep=deep)

    async def _event_stream() -> AsyncIterator[str]:
        started_mono = time.monotonic()

        library_matches, (grabbed_hashes, grabbed_titles), persistent_hits = await asyncio.gather(
            _library_lookup(q, effective_category, vault_unlocked),
            _load_active_torrent_keys(vault_unlocked=vault_unlocked),
            query_release_cache(
                query=q,
                category=effective_category,
                vault_unlocked=vault_unlocked,
                limit=80,
            ),
        )
        # Re-verify vault grant after initial awaits so an expiring grant never leaks adult rows in `local`.
        local_vault_unlocked = check_vault_unlocked(session)
        if is_adult_cat and not local_vault_unlocked:
            return
        local_cache_key = (
            cache_key
            if local_vault_unlocked == vault_unlocked
            else make_search_cache_key(q, effective_category, local_vault_unlocked, deep=deep)
        )
        safe_library = [
            m for m in library_matches if local_vault_unlocked or str(m.get("service") or "").lower() != "whisparr"
        ]
        if local_vault_unlocked != vault_unlocked:
            grabbed_hashes, grabbed_titles = set(), set()

        cached_entry, cache_status = search_cache.get_swr(local_cache_key) if use_shared_cache else (None, "miss")
        seen_keys: set[str] = set()
        seen_guids: set[str] = set()
        # Track rows that came only from persistent release_cache so live batches can refresh them.
        stale_persistent_keys: set[str] = set()
        stale_persistent_guids: set[str] = set()
        sent_rows: list[dict[str, Any]] = []
        cached_ai: SmartRankingSummary | None = None

        if cached_entry is not None:
            cached_raw, cached_ai = cached_entry
            for item in cached_raw[:MAX_SEARCH_RESULTS]:
                if not local_vault_unlocked and is_adult_item(item):
                    continue
                dkey = _build_dedup_key(item)
                guid = str(item.get("guid") or "")
                if dkey in seen_keys or (guid and guid in seen_guids):
                    continue
                seen_keys.add(dkey)
                if guid:
                    seen_guids.add(guid)
                if item.get("cached_age_minutes") is not None:
                    stale_persistent_keys.add(dkey)
                    if guid:
                        stale_persistent_guids.add(guid)
                row_copy = dict(item)
                row_copy["already_grabbed"] = _is_already_grabbed(row_copy, grabbed_hashes, grabbed_titles)
                sent_rows.append(row_copy)

        if persistent_hits:
            actionable_persistent = _annotate_actionable_releases(persistent_hits, grabbed_hashes, grabbed_titles)
            for item in actionable_persistent:
                if len(sent_rows) >= MAX_SEARCH_RESULTS:
                    break
                if not local_vault_unlocked and is_adult_item(item):
                    continue
                dkey = _build_dedup_key(item)
                guid = str(item.get("guid") or "")
                if dkey in seen_keys or (guid and guid in seen_guids):
                    continue
                seen_keys.add(dkey)
                stale_persistent_keys.add(dkey)
                if guid:
                    seen_guids.add(guid)
                    stale_persistent_guids.add(guid)
                row_copy = dict(item)
                row_copy["already_grabbed"] = _is_already_grabbed(row_copy, grabbed_hashes, grabbed_titles)
                sent_rows.append(row_copy)

        serialized_local = [_serialize_search_item(r, session, local_vault_unlocked) for r in sent_rows]
        yield _format_sse(
            "local",
            {
                "query": q,
                "category": effective_category,
                "cached": cached_entry is not None,
                "cache_status": cache_status,
                "library_matches": safe_library,
                "results": serialized_local,
                "ai_ranking": cached_ai.model_dump(mode="json") if cached_ai is not None else None,
                "vault_active": not local_vault_unlocked,
                "deep_active": deep,
            },
        )

        # Fresh cache hit in non-deep mode finishes right after `local` without hitting Prowlarr.
        if use_shared_cache and cache_status == "hit_fresh" and cached_entry is not None and not deep:
            duration_ms = max(0, int((time.monotonic() - started_mono) * 1000))
            sorted_local = sorted(sent_rows, key=_smart_sort_key, reverse=True)
            ranking = [str(r.get("guid") or "") for r in sorted_local if r.get("guid")]
            if not is_prefetch:
                background_tasks.add_task(
                    _record_search_log,
                    q,
                    effective_category,
                    False,
                    bool(cached_ai is not None and cached_ai.ai_active),
                    len(sent_rows),
                    vault_unlocked or local_vault_unlocked,
                    duration_ms,
                    {},
                    [],
                )
            yield _format_sse(
                "done",
                {
                    "query": q,
                    "category": effective_category,
                    "timed_out_indexers": [],
                    "skipped_indexers": [],
                    "partial": False,
                    "duration_ms": duration_ms,
                    "total_found": len(sent_rows),
                    "ranking": ranking,
                    "ai_ranking": cached_ai.model_dump(mode="json") if cached_ai is not None else None,
                },
            )
            return

        if await request.is_disconnected():
            return

        timed_out_indexers: list[str] = []
        skipped_indexers: list[str] = []
        indexer_timings: dict[str, int] = {}
        cancelled = False
        # Track every live actionable release independently of display dedup/cap so
        # higher-seeded duplicates win and stale cache rows are cleanly replaced on refresh.
        all_live_actionable: list[dict[str, Any]] = []

        async for msg in prowlarr_client.search_stream(
            query=q,
            category=effective_category,
            vault_unlocked=local_vault_unlocked,
            limit=limit,
            deep=deep,
            is_disconnected=request.is_disconnected,
        ):
            kind = msg.get("kind")
            if kind == "summary":
                timed_out_indexers = list(msg.get("timed_out_indexers") or [])
                skipped_indexers = list(msg.get("skipped_indexers") or [])
                indexer_timings = dict(msg.get("indexer_timings") or {})
                cancelled = bool(msg.get("cancelled", False))
                break

            if kind != "batch":
                continue

            if await request.is_disconnected():
                cancelled = True
                break

            # Re-verify vault grant on every batch so a long deep search never emits adult rows after vault_exp.
            batch_vault_unlocked = check_vault_unlocked(session)
            if is_adult_cat and not batch_vault_unlocked:
                cancelled = True
                break

            raw_items = [item for item in (msg.get("items") or []) if batch_vault_unlocked or not is_adult_item(item)]
            actionable = _annotate_actionable_releases(raw_items, grabbed_hashes, grabbed_titles)
            all_live_actionable.extend(actionable)

            scored_batch = deduplicate_and_score_results(
                query=q,
                raw_results=actionable,
                category=effective_category,
            )

            fresh_rows: list[dict[str, Any]] = []
            for row in scored_batch:
                if not batch_vault_unlocked and is_adult_item(row):
                    continue
                dkey = _build_dedup_key(row)
                guid = str(row.get("guid") or "")
                is_refreshing_persistent = dkey in stale_persistent_keys or (guid and guid in stale_persistent_guids)
                if is_refreshing_persistent:
                    stale_persistent_keys.discard(dkey)
                    if guid:
                        stale_persistent_guids.discard(guid)
                    sent_rows = [
                        existing
                        for existing in sent_rows
                        if _build_dedup_key(existing) != dkey and (not guid or existing.get("guid") != guid)
                    ]
                    row["cached_seen_at"] = None
                    row["cached_age_minutes"] = None
                    fresh_rows.append(row)
                    continue
                if len(sent_rows) + len(fresh_rows) >= MAX_SEARCH_RESULTS:
                    # Keep scanning if unrefreshed persistent rows could still match later in this batch.
                    if stale_persistent_keys or stale_persistent_guids:
                        continue
                    break
                if dkey in seen_keys or (guid and guid in seen_guids):
                    # Upgrade already-sent copy in-memory if this copy has more seeders.
                    for existing in sent_rows:
                        if _build_dedup_key(existing) == dkey or (guid and existing.get("guid") == guid):
                            if int(row.get("seeders") or 0) > int(existing.get("seeders") or 0):
                                existing["seeders"] = row.get("seeders", existing.get("seeders", 0))
                                existing["leechers"] = row.get("leechers", existing.get("leechers", 0))
                            break
                    continue
                seen_keys.add(dkey)
                if guid:
                    seen_guids.add(guid)
                fresh_rows.append(row)

            enriched_batch: list[dict[str, Any]] = []
            if fresh_rows:
                enriched_batch, _ = ai_assistant.enrich_and_score_heuristically(
                    query=q,
                    releases=fresh_rows,
                    library_items=safe_library,
                )
                sent_rows.extend(enriched_batch)

            yield _format_sse(
                "batch",
                {
                    "indexer": str(msg.get("indexer") or "Unknown"),
                    "duration_ms": int(msg.get("duration_ms") or 0),
                    "results": [_serialize_search_item(r, session, batch_vault_unlocked) for r in enriched_batch],
                },
            )

        if cancelled or await request.is_disconnected():
            return

        # Re-score the displayed set for canonical Smart Rank ordering.
        final_vault_unlocked = check_vault_unlocked(session)
        visible_sent = [r for r in sent_rows if final_vault_unlocked or not is_adult_item(r)]
        final_ai: SmartRankingSummary | None = cached_ai
        if visible_sent:
            re_enriched, final_ai = ai_assistant.enrich_and_score_heuristically(
                query=q,
                releases=[dict(r) for r in visible_sent[:MAX_SEARCH_RESULTS]],
                library_items=safe_library,
            )
            final_sorted = sorted(re_enriched, key=_smart_sort_key, reverse=True)
        else:
            final_sorted = []

        # Build the replacement cache entry strictly from the complete live result set so
        # stale rows are dropped and higher-seeded duplicates are preserved.
        if all_live_actionable:
            live_deduped = deduplicate_and_score_results(
                query=q,
                raw_results=all_live_actionable,
                category=effective_category,
            )
            live_enriched, live_ai = ai_assistant.enrich_and_score_heuristically(
                query=q,
                releases=live_deduped[:MAX_SEARCH_RESULTS],
                library_items=safe_library,
            )
            live_sorted = sorted(live_enriched, key=_smart_sort_key, reverse=True)
            background_tasks.add_task(
                upsert_releases,
                live_sorted,
                query=q,
                category=effective_category,
            )
            if use_shared_cache and not timed_out_indexers and final_vault_unlocked == vault_unlocked:
                search_cache.set(cache_key, (live_sorted, live_ai))

        ranking = [str(r.get("guid") or "") for r in final_sorted if r.get("guid")]
        duration_ms = max(0, int((time.monotonic() - started_mono) * 1000))

        if not is_prefetch:
            background_tasks.add_task(
                _record_search_log,
                q,
                effective_category,
                False,
                bool(final_ai is not None and final_ai.ai_active),
                len(final_sorted),
                vault_unlocked or final_vault_unlocked,
                duration_ms,
                indexer_timings,
                timed_out_indexers,
            )

        yield _format_sse(
            "done",
            {
                "query": q,
                "category": effective_category,
                "timed_out_indexers": timed_out_indexers,
                "skipped_indexers": skipped_indexers,
                "partial": bool(timed_out_indexers),
                "duration_ms": duration_ms,
                "total_found": len(final_sorted),
                "ranking": ranking,
                "ai_ranking": final_ai.model_dump(mode="json") if final_ai is not None else None,
            },
        )

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
        background=background_tasks,
    )


@router.get("", response_model=SearchResponse)
async def perform_search_get(
    background_tasks: BackgroundTasks,
    request: Request,
    q: str = Query(..., min_length=1),
    category: str = Query("All"),
    format_filter: str = Query("all"),
    expand_format: bool = Query(False),
    deep: bool = Query(False),
    ai_curate: bool = Query(False),
    limit: int = Query(100, ge=1, le=200),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=MAX_SEARCH_RESULTS),
    sort_by: str = Query("smart"),
    session: dict = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
):
    payload = SearchRequest(
        query=q,
        category=category,
        format_filter=format_filter,
        expand_format=expand_format,
        ai_smart_search=ai_curate,
        deep=deep,
        limit=limit,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
    )
    return await perform_search(
        payload=payload,
        background_tasks=background_tasks,
        request=request,
        session=session,
        db=db,
    )


@router.post("", response_model=SearchResponse)
async def perform_search(
    payload: SearchRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    session: dict = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
):
    vault_unlocked = check_vault_unlocked(session)

    # Server-side guard: if user requests Adult category while vault is locked, return 404 stealth
    if "adult" in payload.category.lower() and not vault_unlocked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not Found",
        )

    normalized_fmt = (payload.format_filter or "all").strip().lower() or "all"
    if normalized_fmt == "vr" and not vault_unlocked:
        normalized_fmt = "all"

    active_expand_fmt: str | None = (
        normalized_fmt if (payload.expand_format and normalized_fmt in _EXPANDABLE_FORMATS) else None
    )

    is_prefetch = request.headers.get("x-prefetch", "").strip() == "1"
    cache_key = make_search_cache_key(
        payload.query,
        payload.category,
        vault_unlocked,
        deep=payload.deep,
        expand_format=active_expand_fmt,
    )

    async def _bg_refresh_factory():
        bg_meta: dict[str, Any] = {}
        refreshed = await _execute_live_search(
            query=payload.query,
            category=payload.category,
            vault_unlocked=vault_unlocked,
            limit=payload.limit,
            db=None,
            deep=payload.deep,
            expand_format=active_expand_fmt,
            meta_sink=bg_meta,
        )
        # Never overwrite cached hits with a transient empty or timed-out partial result set.
        return refreshed if (refreshed[0] and not bg_meta.get("timed_out_indexers")) else None

    started_mono = time.monotonic()
    search_meta: dict[str, Any] = {}
    cached_entry, _cache_status = search_cache.get_swr(cache_key, refresh_factory=_bg_refresh_factory)

    if cached_entry is not None:
        cached_rows, ai_summary = cached_entry
        active_hashes, active_titles = await _load_active_torrent_keys(vault_unlocked=vault_unlocked)
        all_enriched: list[dict[str, Any]] = [
            {**row, "already_grabbed": _is_already_grabbed(row, active_hashes, active_titles)} for row in cached_rows
        ]
    else:
        all_enriched, ai_summary = await _execute_live_search(
            query=payload.query,
            category=payload.category,
            vault_unlocked=vault_unlocked,
            limit=payload.limit,
            db=db,
            deep=payload.deep,
            expand_format=active_expand_fmt,
            meta_sink=search_meta,
        )
        if all_enriched and not search_meta.get("timed_out_indexers"):
            search_cache.set(cache_key, (all_enriched, ai_summary))
        if all_enriched:
            background_tasks.add_task(
                upsert_releases,
                all_enriched,
                query=payload.query,
                category=payload.category,
            )

        # Decouple SearchLog DB commit from request latency via BackgroundTasks
        if not is_prefetch:
            duration_ms_log = max(0, int((time.monotonic() - started_mono) * 1000))
            background_tasks.add_task(
                _record_search_log,
                payload.query,
                payload.category,
                payload.ai_smart_search,
                payload.ai_smart_search or (ai_summary is not None and ai_summary.ai_active),
                len(all_enriched),
                vault_unlocked or check_vault_unlocked(session),
                duration_ms_log,
                search_meta.get("indexer_timings"),
                search_meta.get("timed_out_indexers"),
            )

    # Server-Side Format Filter & Sorting (operates on the cached set; capped at MAX_SEARCH_RESULTS)
    sorted_items = [item for item in all_enriched if matches_format_filter(item, normalized_fmt)]
    sort_by = payload.sort_by.lower()
    if sort_by == "seeders":
        sorted_items.sort(key=lambda r: r.get("seeders", 0), reverse=True)
    elif sort_by == "size_desc":
        sorted_items.sort(key=lambda r: r.get("size", 0), reverse=True)
    elif sort_by == "size_asc":
        sorted_items.sort(key=lambda r: r.get("size", 0))
    elif sort_by == "newest":
        sorted_items.sort(key=lambda r: r.get("publish_date") or "", reverse=True)
    elif sort_by == "resolution_desc":
        sort_by_resolution_desc(sorted_items)
    else:  # "smart" (default)

        def _smart_key(r: dict[str, Any]) -> tuple[int, float, Any]:
            score = r.get("muuvies_score")
            return (
                1 if r.get("ai_pick") else 0,
                float(score if score is not None else r.get("quality_score", 0)),
                r.get("seeders", 0),
            )

        sorted_items.sort(key=_smart_key, reverse=True)

    # Ensure ai_summary still points to a visible release after format filtering
    visible_ai_summary = ai_summary
    if ai_summary is not None and normalized_fmt != "all":
        visible_guids = {r.get("guid") for r in sorted_items}
        if not sorted_items:
            visible_ai_summary = None
        elif ai_summary.recommended_guid and ai_summary.recommended_guid not in visible_guids:
            _, visible_ai_summary = ai_assistant.enrich_and_score_heuristically(
                query=f"{payload.query} {normalized_fmt}".strip(),
                releases=sorted_items,
                library_items=[],
            )

    # Pagination (supports up to MAX_SEARCH_RESULTS so the browser can receive the full set once)
    total_found = len(sorted_items)
    page_size = max(1, min(MAX_SEARCH_RESULTS, payload.page_size))
    total_pages = max(1, math.ceil(total_found / page_size))
    current_page = max(1, min(payload.page, total_pages))

    start_idx = (current_page - 1) * page_size
    end_idx = start_idx + page_size
    paged_slice = sorted_items[start_idx:end_idx]

    result_items = [
        SearchResultItem(
            **r,
            preview_token=_mint_preview_token_for_row(r, session) if vault_unlocked else None,
        )
        for r in paged_slice
    ]

    cat_low = payload.category.strip().lower()
    non_adult_items = [SearchResultItem(**r) for r in sorted_items if not r.get("is_adult") and not is_adult_item(r)]

    series_groups = []
    if cat_low in {"all", "tv", "tv shows", "shows", "series"}:
        series_groups = group_series(non_adult_items)

    film_groups = []
    if cat_low in {"all", "movies", "movie", "films"}:
        film_groups = group_films(non_adult_items)
        if film_groups:
            warm_targets = [("movie", {"title": fg.title, "year": fg.year}) for fg in film_groups[:8]]
            task = asyncio.create_task(refresh_title_facts(warm_targets, max_lookups=8))
            _search_fact_tasks.add(task)
            task.add_done_callback(_search_fact_tasks.discard)

    duration_ms = max(0, int((time.monotonic() - started_mono) * 1000))
    return SearchResponse(
        query=payload.query,
        category=payload.category,
        format_filter=normalized_fmt,
        total_results=len(result_items),
        page=current_page,
        page_size=page_size,
        total_pages=total_pages,
        total_found=total_found,
        results=result_items,
        series_groups=series_groups,
        film_groups=film_groups,
        ai_ranking=visible_ai_summary,
        vault_active=not vault_unlocked,
        deep_active=payload.deep,
        partial=bool(search_meta.get("partial", False)),
        slow_indexers=list(search_meta.get("slow_indexers") or []),
        skipped_indexers=list(search_meta.get("skipped_indexers") or []),
        duration_ms=duration_ms,
    )


@router.post("/ai-pick", response_model=CuratorResponse, operation_id="curate_search_results_legacy")
@router.post("/curator", response_model=CuratorResponse)
async def curate_search_results(
    payload: CuratorRequest,
    session: dict = Depends(get_current_session),
):
    """Non-blocking follow-up endpoint delivering cached or live LLM curation over top 15 candidates."""
    vault_unlocked = check_vault_unlocked(session)
    if "adult" in payload.category.lower() and not vault_unlocked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not Found",
        )

    normalized_fmt = (payload.format_filter or "all").strip().lower() or "all"
    if normalized_fmt == "vr" and not vault_unlocked:
        normalized_fmt = "all"

    cache_key = make_search_cache_key(
        payload.query,
        payload.category,
        vault_unlocked,
    )
    cached_entry = search_cache.get(cache_key)
    if cached_entry is None:
        deep_key = make_search_cache_key(
            payload.query,
            payload.category,
            vault_unlocked,
            deep=True,
        )
        cached_entry = search_cache.get(deep_key)
        if cached_entry is not None:
            cache_key = deep_key

    candidates: list[dict[str, Any]] = []
    if payload.candidates:
        candidates = [c.model_dump() for c in payload.candidates]
    elif cached_entry is not None:
        candidates = cached_entry[0]

    # Strip Adult / Vault / Whisparr items even if category="All" and Vault is unlocked
    candidates = [c for c in candidates if not is_adult_item(c) and matches_format_filter(c, normalized_fmt)]
    if not candidates:
        return CuratorResponse(ai_ranking=None, ratings={}, cached=False)

    lib_matches: list[dict[str, Any]] = []
    try:
        # Never load Whisparr items when preparing context for external AI providers
        lib_matches = await query_library_fts(payload.query, vault_unlocked=False)
        summary, ratings_map, cached_hit = await ai_assistant.curate_top_candidates(
            query=payload.query,
            releases=candidates,
            library_items=lib_matches,
            category=payload.category,
        )
    except Exception as exc:
        logging.getLogger("muuvies.search").warning("Curator fallback triggered after error: %s", exc)
        sentry_sdk.add_breadcrumb(
            category="ai.curator",
            message="Curator route degraded to heuristic fallback",
            level="warning",
            data={"error": str(exc)[:200]},
        )
        _, summary = ai_assistant.enrich_and_score_heuristically(payload.query, candidates, lib_matches)
        ratings_map, cached_hit = {}, False

    # Merge AI recommendation back into cached search results so subsequent page switches keep it
    if summary and summary.ai_active and cached_entry is not None:
        all_enriched, _ = cached_entry
        for item in all_enriched:
            guid = item.get("guid")
            item["ai_pick"] = bool(guid and guid == summary.recommended_guid)
            if item["ai_pick"]:
                item["ai_analysis"] = summary.recommendation_reason
                item["quality_score"] = max(item.get("quality_score", 50), 98)
            elif guid in ratings_map:
                item["ai_analysis"] = ratings_map[guid]
        search_cache.set(cache_key, (all_enriched, summary))

    return CuratorResponse(ai_ranking=summary, ratings=ratings_map, cached=cached_hit)


@router.get("/recent-logs", response_model=list[SearchLogItem])
async def get_recent_search_logs(
    limit: int = Query(10, ge=1, le=100),
    session: dict = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
):
    vault_unlocked = check_vault_unlocked(session)
    logs = await media_db.list_search_history_rows(db, vault_unlocked=vault_unlocked, limit=limit)
    return [
        {
            "id": log.id,
            "query": log.query,
            "category": log.category,
            "result_count": log.result_count,
            "ai_used": log.ai_used,
            "created_at": log.created_at,
        }
        for log in logs
    ]
