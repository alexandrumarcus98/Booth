import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, cast

from backend.app.config import settings
from backend.app.services.adult_preview import (
    canonical_preview_indexer,
    resolve_effective_preview_indexer,
    supports_poster_fallback,
)
from backend.app.services.http_clients import get_search_client, get_telemetry_client
from backend.app.services.qbittorrent import format_bytes
from backend.app.services.search_scoring import matches_adult_marker
from backend.app.services.upstream_types import ProwlarrHealthStatusPayload

logger = logging.getLogger("muuvies.prowlarr")

_search_meta_var: ContextVar[dict[str, Any] | None] = ContextVar("prowlarr_search_meta", default=None)
_search_deep_var: ContextVar[bool] = ContextVar("prowlarr_search_deep", default=False)
_request_failed_var: ContextVar[list[bool] | None] = ContextVar("prowlarr_request_failed", default=None)


def _parse_iso_utc(raw: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp from Prowlarr into a UTC-aware datetime."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except Exception:
        return None


def _is_slow_indexer(name: str) -> bool:
    """Return True when an indexer name matches a configured slow/proxy-tagged pattern."""
    raw = (settings.SEARCH_SLOW_INDEXER_TAGS or "").strip()
    if not raw or not name:
        return False
    low = name.lower()
    tokens = [tok.strip().lower() for tok in raw.split(",") if tok.strip()]
    return any(tok in low for tok in tokens)


CATEGORY_MAP = {
    "Movies": [2000],
    "TV Shows": [5000],
    "Adult": [6000],
    "Games": [4000],
}

_RES_4K_RE = re.compile(r"\b4k\b", re.IGNORECASE)
_RES_2160P_RE = re.compile(r"\b2160p\b", re.IGNORECASE)
_ANY_2160_RE = re.compile(r"\b(?:2160p|4k|uhd)\b", re.IGNORECASE)
_ANY_1080_RE = re.compile(r"\b(?:1080p|fhd)\b", re.IGNORECASE)
_ANY_720_RE = re.compile(r"\b720p\b", re.IGNORECASE)
_ANY_480_RE = re.compile(r"\b(?:480p|360p|sd)\b", re.IGNORECASE)
_ANY_VR_RE = re.compile(r"\b(?:vr|vr180|sbs)\b", re.IGNORECASE)


def expand_resolution_queries(query: str, format_filter: str = "all") -> list[str]:
    """Expand 4K/2160p and optional format filter terms so tracker tagging conventions match."""
    q = (query or "").strip()
    if not q:
        return []
    variants = [q]
    has_4k = bool(_RES_4K_RE.search(q))
    has_2160p = bool(_RES_2160P_RE.search(q))
    if has_4k and not has_2160p:
        alt = _RES_4K_RE.sub("2160p", q)
        if alt not in variants:
            variants.append(alt)
    elif has_2160p and not has_4k:
        alt = _RES_2160P_RE.sub("4K", q)
        if alt not in variants:
            variants.append(alt)

    fmt = (format_filter or "all").strip().lower()
    extra: list[str] = []
    if fmt == "2160p" and not _ANY_2160_RE.search(q):
        extra = [f"{q} 2160p", f"{q} 4K"]
    elif fmt == "1080p" and not _ANY_1080_RE.search(q):
        extra = [f"{q} 1080p"]
    elif fmt == "720p" and not _ANY_720_RE.search(q):
        extra = [f"{q} 720p"]
    elif fmt == "480p" and not _ANY_480_RE.search(q):
        extra = [f"{q} 480p", f"{q} SD"]
    elif fmt == "vr" and not _ANY_VR_RE.search(q):
        extra = [f"{q} VR"]

    if extra:
        ordered: list[str] = []
        for cand in [*extra, *variants]:
            if cand not in ordered:
                ordered.append(cand)
        return ordered
    return variants


def _extract_standard_top_categories(indexer_obj: dict[str, Any]) -> set[int]:
    """Return top-level Newznab category buckets (2000, 5000, 6000, ...) for an indexer."""
    buckets: set[int] = set()

    def _walk(nodes: Any) -> None:
        if not isinstance(nodes, list):
            return
        for node in nodes:
            if not isinstance(node, dict):
                continue
            cid = node.get("id")
            if isinstance(cid, int) and 1000 <= cid < 10000:
                buckets.add((cid // 1000) * 1000)
            _walk(node.get("subCategories"))

    _walk(indexer_obj.get("capabilities", {}).get("categories"))
    return buckets


class ProwlarrClient:
    def __init__(self) -> None:
        self._indexer_cache: tuple[float, list[tuple[int, str, set[int]]]] | None = None
        self._disabled_cache: tuple[float, set[int]] | None = None
        self._indexer_cache_ttl = 120.0

    @property
    def base_url(self) -> str:
        return (settings.PROWLARR_URL or "").rstrip("/")

    @base_url.setter
    def base_url(self, value: str) -> None:
        settings.PROWLARR_URL = value

    @property
    def api_key(self) -> str:
        return settings.PROWLARR_API_KEY

    @api_key.setter
    def api_key(self, value: str) -> None:
        settings.PROWLARR_API_KEY = value

    def _get_headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        api_key = self.api_key
        if api_key:
            headers["X-Api-Key"] = api_key
        return headers

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    async def check_health(self) -> tuple[bool, str | None, int | None]:
        try:
            client = get_telemetry_client()
            res = await client.get(
                self._url("/api/v1/system/status"),
                headers=self._get_headers(),
                timeout=1.5,
            )
            if res.status_code == 200:
                data = res.json()
                version = data.get("version", "Connected")
                return True, version, 200
            return False, None, res.status_code
        except Exception:
            return False, None, None

    async def _get_enabled_indexers(self, categories: list[int]) -> list[tuple[int, set[int]]]:
        """Return enabled, non-backoff Prowlarr (indexer_id, supported_top_buckets)."""
        now = time.monotonic()
        disabled_ids: set[int] = set()
        if self._indexer_cache and (now - self._indexer_cache[0]) < self._indexer_cache_ttl:
            entries = self._indexer_cache[1]
            if self._disabled_cache and (now - self._disabled_cache[0]) < self._indexer_cache_ttl:
                disabled_ids = self._disabled_cache[1]
        else:
            entries = []
            try:
                client = get_search_client()
                idx_res, status_res = await asyncio.gather(
                    client.get(
                        self._url("/api/v1/indexer"),
                        headers=self._get_headers(),
                        timeout=3.0,
                    ),
                    client.get(
                        self._url("/api/v1/indexerstatus"),
                        headers=self._get_headers(),
                        timeout=2.0,
                    ),
                    return_exceptions=True,
                )
                if not isinstance(idx_res, BaseException) and idx_res.status_code == 200:
                    raw = idx_res.json()
                    if isinstance(raw, list):
                        for item in raw:
                            if not isinstance(item, dict) or not item.get("enable"):
                                continue
                            idx_id = item.get("id")
                            if isinstance(idx_id, int):
                                buckets = _extract_standard_top_categories(item)
                                entries.append((idx_id, str(item.get("name") or idx_id), buckets))
                        if entries:
                            self._indexer_cache = (now, entries)
                if not isinstance(status_res, BaseException) and status_res.status_code == 200:
                    raw_status = status_res.json()
                    if isinstance(raw_status, list):
                        now_utc = datetime.now(UTC)
                        for st in raw_status:
                            if not isinstance(st, dict):
                                continue
                            idx_id = st.get("indexerId")
                            disabled_till = _parse_iso_utc(st.get("disabledTill"))
                            if isinstance(idx_id, int) and disabled_till is not None and disabled_till > now_utc:
                                disabled_ids.add(idx_id)
                    self._disabled_cache = (now, disabled_ids)
                elif self._disabled_cache:
                    disabled_ids = self._disabled_cache[1]
            except Exception as exc:
                logger.debug(
                    "Prowlarr indexer list unavailable, falling back to aggregate search: %r",
                    exc,
                )
                if self._indexer_cache:
                    entries = self._indexer_cache[1]
                if self._disabled_cache:
                    disabled_ids = self._disabled_cache[1]

        wanted = set(categories)
        include_adult_markers = 6000 in wanted
        matched: list[tuple[int, set[int]]] = []
        for idx_id, name, buckets in entries:
            if idx_id in disabled_ids:
                continue
            if (
                not buckets
                or (buckets & wanted)
                or (
                    include_adult_markers
                    and (matches_adult_marker(name) or canonical_preview_indexer(name) is not None)
                )
            ):
                matched.append((idx_id, set(buckets)))
        return matched

    async def _get_enabled_indexer_ids(self, categories: list[int]) -> list[int]:
        """Return enabled Prowlarr indexer IDs matching any requested category bucket."""
        return [idx_id for idx_id, _buckets in await self._get_enabled_indexers(categories)]

    async def _fetch_search_items(
        self,
        query: str,
        categories: list[int],
        limit: int,
        indexer_id: int | None = None,
        timeout_seconds: float = 12.0,
    ) -> list[dict[str, Any]]:
        """Execute a single Prowlarr search call and return raw items or empty list on error."""
        params: dict[str, Any] = {
            "query": query,
            "type": "search",
            "limit": limit,
        }
        if categories:
            params["categories"] = list(categories)
        if indexer_id is not None:
            params["indexerIds"] = indexer_id

        try:
            client = get_search_client()
            res = await client.get(
                self._url("/api/v1/search"),
                headers=self._get_headers(),
                params=params,
                timeout=timeout_seconds,
            )
            if res.status_code != 200:
                if res.status_code >= 500:
                    flag = _request_failed_var.get()
                    if flag is not None:
                        flag.append(True)
                logger.debug(
                    "Prowlarr search HTTP %s for query=%r indexer=%s",
                    res.status_code,
                    query,
                    indexer_id,
                )
                return []
            items = res.json()
            return items if isinstance(items, list) else []
        except Exception as exc:
            flag = _request_failed_var.get()
            if flag is not None:
                flag.append(True)
            logger.debug(
                "Prowlarr partial search failed for query=%r indexer=%s: %s",
                query,
                indexer_id,
                type(exc).__name__,
            )
            return []

    def _sanitize_items(
        self,
        raw_items: list[dict[str, Any]],
        vault_unlocked: bool,
    ) -> list[dict[str, Any]]:
        """Normalize Prowlarr rows, deduplicate across variants, and enforce Adult Vault filtering."""
        deduped: dict[str, dict[str, Any]] = {}
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            cat_id = 0
            cat_name = "Other"
            categories_list = item.get("categories", [])
            if not isinstance(categories_list, list):
                categories_list = []
            if categories_list and isinstance(categories_list[0], dict):
                try:
                    cat_id = int(categories_list[0].get("id") or 0)
                except TypeError, ValueError:
                    cat_id = 0
                cat_name = str(categories_list[0].get("name") or "Other")

            def _safe_cat_id(entry: Any) -> int:
                if not isinstance(entry, dict):
                    return 0
                try:
                    return int(entry.get("id") or 0)
                except TypeError, ValueError:
                    return 0

            is_adult = (
                (6000 <= cat_id < 7000)
                or "xxx" in cat_name.lower()
                or "adult" in cat_name.lower()
                # Any category entry, not just the first, and adult-only indexers.
                or any(6000 <= _safe_cat_id(c) < 7000 for c in categories_list)
                or matches_adult_marker(str(item.get("indexer") or ""))
                or canonical_preview_indexer(str(item.get("indexer") or "")) is not None
            )
            if is_adult and not vault_unlocked:
                continue

            size = item.get("size", 0)
            seeders = item.get("seeders", 0) or 0
            leechers = item.get("leechers", 0) or 0
            guid = item.get("guid") or item.get("infoHash") or item.get("downloadUrl") or item.get("title", "")
            info_hash = item.get("infoHash")

            indexer_name = item.get("indexer", "Unknown")
            normalized = {
                "guid": str(guid),
                "title": item.get("title", "Untitled"),
                "category": cat_name,
                "category_id": cat_id,
                "indexer": indexer_name,
                "size": size,
                "size_formatted": format_bytes(size),
                "seeders": seeders,
                "leechers": leechers,
                "download_url": item.get("downloadUrl"),
                "magnet_url": item.get("magnetUrl"),
                "info_hash": info_hash,
                "publish_date": item.get("publishDate"),
                "is_adult": is_adult,
            }
            if is_adult:
                preview_indexer = resolve_effective_preview_indexer(str(indexer_name))
                if preview_indexer is not None:
                    info_url = str(item.get("infoUrl") or item.get("info_url") or "").strip() or None
                    poster_url = str(item.get("posterUrl") or item.get("poster_url") or "").strip() or None
                    if info_url or (poster_url and supports_poster_fallback(preview_indexer)):
                        normalized["preview_indexer"] = preview_indexer
                        normalized["info_url"] = info_url
                        normalized["poster_url"] = poster_url

            dedup_key = (
                f"ih:{str(info_hash).strip().lower()}"
                if info_hash
                else f"g:{normalized['indexer']}:{normalized['guid']}"
            )
            existing = deduped.get(dedup_key)
            if existing is None or (normalized["seeders"] > existing["seeders"]):
                deduped[dedup_key] = normalized

        return list(deduped.values())

    async def search(
        self,
        query: str,
        category: str = "All",
        vault_unlocked: bool = False,
        limit: int = 100,
        format_filter: str = "all",
    ) -> list[dict[str, Any]]:
        """Query Prowlarr indexers in parallel for partial results and enforce Adult Vault stealth mode."""
        cat_norm = (category or "all").strip().lower()
        if cat_norm in ("movies", "movie"):
            categories = [2000]
        elif cat_norm in ("tv", "tv shows", "shows", "series"):
            categories = [5000]
        elif cat_norm in ("games", "game", "pc games"):
            categories = [4000]
        elif cat_norm in ("adult", "xxx"):
            if not vault_unlocked:
                return []
            categories = [6000]
        else:  # "all"
            categories = [2000, 5000]
            if vault_unlocked:
                categories.append(6000)

        query_variants = expand_resolution_queries(query, format_filter=format_filter)
        if not query_variants:
            return []

        search_started = time.monotonic()
        indexer_ids = await self._get_enabled_indexer_ids(categories)
        indexer_meta: dict[int, tuple[str, set[int]]] = {}
        if self._indexer_cache:
            for idx_id, name, buckets in self._indexer_cache[1]:
                indexer_meta[idx_id] = (name, set(buckets))

        deep_mode = _search_deep_var.get()
        deadline = max(
            0.05,
            float(settings.SEARCH_SLOW_INDEXER_TIMEOUT_SECONDS if deep_mode else settings.SEARCH_DEADLINE_SECONDS),
        )
        fast_timeout = max(0.05, float(settings.SEARCH_INDEXER_TIMEOUT_SECONDS))
        slow_timeout = max(0.05, float(settings.SEARCH_SLOW_INDEXER_TIMEOUT_SECONDS))

        wanted = set(categories)
        sem = asyncio.Semaphore(24)
        indexer_timings: dict[str, int] = {}
        failed_indexers: list[str] = []

        async def _bounded_fetch(idx_label: str, is_adult_idx: bool, **kwargs: Any) -> list[dict[str, Any]]:
            async with sem:
                started = time.monotonic()
                flag: list[bool] = []
                tok = _request_failed_var.set(flag)
                try:
                    return await self._fetch_search_items(**kwargs)
                finally:
                    _request_failed_var.reset(tok)
                    elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
                    if vault_unlocked or not is_adult_idx:
                        indexer_timings[idx_label] = max(indexer_timings.get(idx_label, 0), elapsed_ms)
                        if flag and idx_label not in failed_indexers:
                            failed_indexers.append(idx_label)

        task_info: dict[asyncio.Task[list[dict[str, Any]]], tuple[str, bool]] = {}
        skipped_slow: list[str] = []

        if indexer_ids:
            for idx_id in indexer_ids:
                meta = indexer_meta.get(idx_id)
                idx_name = meta[0] if meta is not None else str(idx_id)
                idx_buckets = meta[1] if meta is not None else set()
                is_adult_idx = (
                    matches_adult_marker(idx_name)
                    or canonical_preview_indexer(idx_name) is not None
                    or "xxx" in idx_name.lower()
                    or (6000 in idx_buckets and not (idx_buckets - {6000}))
                )
                if is_adult_idx and not vault_unlocked:
                    continue

                is_slow = _is_slow_indexer(idx_name)
                if is_slow and not deep_mode:
                    if idx_name not in skipped_slow:
                        skipped_slow.append(idx_name)
                    continue

                if meta is not None:
                    idx_cats = sorted(wanted & idx_buckets) if idx_buckets else []
                    if idx_cats:
                        per_idx_categories = idx_cats
                    elif is_adult_idx:
                        # Custom-category adult tracker admitted via adult/preview marker without bucket 6000.
                        per_idx_categories = []
                    else:
                        per_idx_categories = categories
                else:
                    per_idx_categories = categories

                req_timeout = slow_timeout if (deep_mode and is_slow) else fast_timeout
                for q in query_variants:
                    t = asyncio.create_task(
                        _bounded_fetch(
                            idx_label=idx_name,
                            is_adult_idx=is_adult_idx,
                            query=q,
                            categories=per_idx_categories,
                            limit=limit,
                            indexer_id=idx_id,
                            timeout_seconds=req_timeout,
                        )
                    )
                    task_info[t] = (idx_name, is_adult_idx)
        else:
            for q in query_variants:
                t = asyncio.create_task(
                    _bounded_fetch(
                        idx_label="aggregate",
                        is_adult_idx=False,
                        query=q,
                        categories=categories,
                        limit=limit,
                        indexer_id=None,
                        timeout_seconds=slow_timeout if deep_mode else fast_timeout,
                    )
                )
                task_info[t] = ("aggregate", False)

        merged: list[dict[str, Any]] = []
        timed_out_indexers: list[str] = []

        if task_info:
            remaining_deadline = max(0.05, deadline - (time.monotonic() - search_started))
            done, pending = await asyncio.wait(task_info.keys(), timeout=remaining_deadline)
            for task in done:
                idx_name, is_adult_idx = task_info[task]
                try:
                    batch = task.result()
                    if isinstance(batch, list):
                        merged.extend(batch)
                except Exception:
                    if (vault_unlocked or not is_adult_idx) and idx_name not in timed_out_indexers:
                        timed_out_indexers.append(idx_name)

            if pending:
                for task in pending:
                    idx_name, is_adult_idx = task_info[task]
                    if (vault_unlocked or not is_adult_idx) and idx_name not in timed_out_indexers:
                        timed_out_indexers.append(idx_name)
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

        for name in failed_indexers:
            if name not in timed_out_indexers:
                timed_out_indexers.append(name)

        meta_sink = _search_meta_var.get()
        if meta_sink is not None:
            meta_sink["partial"] = bool(meta_sink.get("partial") or timed_out_indexers)
            for field, values in (
                ("slow_indexers", timed_out_indexers),
                ("skipped_indexers", skipped_slow),
                ("timed_out_indexers", timed_out_indexers),
            ):
                existing_list = meta_sink.setdefault(field, [])
                for name in values:
                    if name not in existing_list:
                        existing_list.append(name)
            existing_timings = meta_sink.setdefault("indexer_timings", {})
            for name, ms in indexer_timings.items():
                existing_timings[name] = max(existing_timings.get(name, 0), ms)

        return self._sanitize_items(merged, vault_unlocked=vault_unlocked)

    async def search_stream(
        self,
        query: str,
        category: str = "All",
        vault_unlocked: bool = False,
        limit: int = 100,
        deep: bool = False,
        deadline_seconds: float | None = None,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield per-indexer sanitized result batches as each Prowlarr task completes.

        Cancels all pending upstream tasks on deadline expiry, client disconnect, or generator close.
        """
        cat_norm = (category or "all").strip().lower()
        if cat_norm in ("movies", "movie"):
            categories = [2000]
        elif cat_norm in ("tv", "tv shows", "shows", "series"):
            categories = [5000]
        elif cat_norm in ("games", "game", "pc games"):
            categories = [4000]
        elif cat_norm in ("adult", "xxx"):
            if not vault_unlocked:
                yield {
                    "kind": "summary",
                    "timed_out_indexers": [],
                    "skipped_indexers": [],
                    "indexer_timings": {},
                    "cancelled": False,
                }
                return
            categories = [6000]
        else:
            categories = [2000, 5000]
            if vault_unlocked:
                categories.append(6000)

        query_variants = expand_resolution_queries(query, format_filter="all")
        if not query_variants:
            yield {
                "kind": "summary",
                "timed_out_indexers": [],
                "skipped_indexers": [],
                "indexer_timings": {},
                "cancelled": False,
            }
            return

        search_started = time.monotonic()
        fast_timeout = max(0.05, float(settings.SEARCH_INDEXER_TIMEOUT_SECONDS))
        slow_timeout = max(0.05, float(settings.SEARCH_SLOW_INDEXER_TIMEOUT_SECONDS))
        default_deadline = slow_timeout if deep else float(settings.SEARCH_STREAM_DEADLINE_SECONDS)
        deadline = max(0.05, float(deadline_seconds if deadline_seconds is not None else default_deadline))

        # Bound indexer discovery by the stream deadline so a cold cache cannot blow past the budget.
        discovery_budget = deadline - (time.monotonic() - search_started)
        if discovery_budget <= 0.05:
            yield {
                "kind": "summary",
                "timed_out_indexers": [],
                "skipped_indexers": [],
                "indexer_timings": {},
                "cancelled": False,
            }
            return
        try:
            indexer_ids = await asyncio.wait_for(
                self._get_enabled_indexer_ids(categories),
                timeout=discovery_budget,
            )
        except TimeoutError:
            yield {
                "kind": "summary",
                "timed_out_indexers": [],
                "skipped_indexers": [],
                "indexer_timings": {},
                "cancelled": False,
            }
            return

        if (deadline - (time.monotonic() - search_started)) <= 0:
            yield {
                "kind": "summary",
                "timed_out_indexers": [],
                "skipped_indexers": [],
                "indexer_timings": {},
                "cancelled": False,
            }
            return

        indexer_meta: dict[int, tuple[str, set[int]]] = {}
        if self._indexer_cache:
            for idx_id, name, buckets in self._indexer_cache[1]:
                indexer_meta[idx_id] = (name, set(buckets))

        wanted = set(categories)
        sem = asyncio.Semaphore(24)
        indexer_timings: dict[str, int] = {}
        failed_indexers: list[str] = []

        async def _bounded_fetch(
            idx_label: str,
            is_adult_idx: bool,
            **kwargs: Any,
        ) -> tuple[str, bool, int, list[dict[str, Any]]]:
            async with sem:
                started = time.monotonic()
                flag: list[bool] = []
                tok = _request_failed_var.set(flag)
                try:
                    raw_items = await self._fetch_search_items(**kwargs)
                    elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
                    return idx_label, is_adult_idx, elapsed_ms, raw_items
                finally:
                    _request_failed_var.reset(tok)
                    elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
                    if vault_unlocked or not is_adult_idx:
                        indexer_timings[idx_label] = max(indexer_timings.get(idx_label, 0), elapsed_ms)
                        if flag and idx_label not in failed_indexers:
                            failed_indexers.append(idx_label)

        task_info: dict[asyncio.Task[tuple[str, bool, int, list[dict[str, Any]]]], tuple[str, bool]] = {}
        skipped_slow: list[str] = []

        if indexer_ids:
            for idx_id in indexer_ids:
                meta = indexer_meta.get(idx_id)
                idx_name = meta[0] if meta is not None else str(idx_id)
                idx_buckets = meta[1] if meta is not None else set()
                is_adult_idx = (
                    matches_adult_marker(idx_name)
                    or canonical_preview_indexer(idx_name) is not None
                    or "xxx" in idx_name.lower()
                    or (6000 in idx_buckets and not (idx_buckets - {6000}))
                )
                if is_adult_idx and not vault_unlocked:
                    continue

                is_slow = _is_slow_indexer(idx_name)
                if is_slow and not deep:
                    if idx_name not in skipped_slow:
                        skipped_slow.append(idx_name)
                    continue

                if meta is not None:
                    idx_cats = sorted(wanted & idx_buckets) if idx_buckets else []
                    if idx_cats:
                        per_idx_categories = idx_cats
                    elif is_adult_idx:
                        per_idx_categories = []
                    else:
                        per_idx_categories = categories
                else:
                    per_idx_categories = categories

                req_timeout = slow_timeout if (deep and is_slow) else fast_timeout
                for q in query_variants:
                    t = asyncio.create_task(
                        _bounded_fetch(
                            idx_label=idx_name,
                            is_adult_idx=is_adult_idx,
                            query=q,
                            categories=per_idx_categories,
                            limit=limit,
                            indexer_id=idx_id,
                            timeout_seconds=req_timeout,
                        )
                    )
                    task_info[t] = (idx_name, is_adult_idx)
        else:
            for q in query_variants:
                t = asyncio.create_task(
                    _bounded_fetch(
                        idx_label="aggregate",
                        is_adult_idx=False,
                        query=q,
                        categories=categories,
                        limit=limit,
                        indexer_id=None,
                        timeout_seconds=slow_timeout if deep else fast_timeout,
                    )
                )
                task_info[t] = ("aggregate", False)

        pending: set[asyncio.Task[tuple[str, bool, int, list[dict[str, Any]]]]] = set(task_info.keys())
        timed_out_indexers: list[str] = []
        cancelled_disconnect = False

        try:
            while pending:
                if is_disconnected is not None and await is_disconnected():
                    cancelled_disconnect = True
                    break

                # Harvest tasks that already completed (e.g. while suspended at a previous yield)
                # before checking the deadline so on-time indexers are never marked timed out.
                already_done = {t for t in pending if t.done()}
                if already_done:
                    pending -= already_done
                    done = already_done
                else:
                    remaining = deadline - (time.monotonic() - search_started)
                    if remaining <= 0:
                        break
                    wait_slice = min(0.25, remaining)
                    done, pending = await asyncio.wait(
                        pending,
                        timeout=wait_slice,
                        return_when=asyncio.FIRST_COMPLETED,
                    )

                for task in done:
                    idx_name, is_adult_idx = task_info[task]
                    try:
                        label, _, elapsed_ms, raw_batch = task.result()
                        sanitized = self._sanitize_items(raw_batch, vault_unlocked=vault_unlocked)
                    except Exception:
                        if (vault_unlocked or not is_adult_idx) and idx_name not in timed_out_indexers:
                            timed_out_indexers.append(idx_name)
                        continue
                    if vault_unlocked or not is_adult_idx:
                        yield {
                            "kind": "batch",
                            "indexer": label,
                            "duration_ms": elapsed_ms,
                            "items": sanitized,
                        }

            if pending:
                for task in pending:
                    idx_name, is_adult_idx = task_info[task]
                    if (
                        not cancelled_disconnect
                        and (vault_unlocked or not is_adult_idx)
                        and idx_name not in timed_out_indexers
                    ):
                        timed_out_indexers.append(idx_name)
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                pending.clear()
        finally:
            if pending:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                pending.clear()

        for name in failed_indexers:
            if name not in timed_out_indexers:
                timed_out_indexers.append(name)

        yield {
            "kind": "summary",
            "timed_out_indexers": timed_out_indexers,
            "skipped_indexers": skipped_slow,
            "indexer_timings": indexer_timings,
            "cancelled": cancelled_disconnect,
        }

    async def get_health_and_indexer_status(self) -> ProwlarrHealthStatusPayload:
        """Fetch Prowlarr indexer definitions, indexerstatus backoff records, and health warnings."""
        if not self.api_key or not self.base_url:
            return {
                "reachable": False,
                "indexers": [],
                "statuses": [],
                "health": [],
                "error": "Not configured",
            }
        client = get_telemetry_client()
        headers = self._get_headers()
        try:
            idx_res, status_res, health_res = await asyncio.gather(
                client.get(self._url("/api/v1/indexer"), headers=headers, timeout=4.0),
                client.get(self._url("/api/v1/indexerstatus"), headers=headers, timeout=4.0),
                client.get(self._url("/api/v1/health"), headers=headers, timeout=4.0),
                return_exceptions=True,
            )
            indexers = idx_res.json() if not isinstance(idx_res, BaseException) and idx_res.status_code == 200 else []
            statuses = (
                status_res.json() if not isinstance(status_res, BaseException) and status_res.status_code == 200 else []
            )
            health = (
                health_res.json() if not isinstance(health_res, BaseException) and health_res.status_code == 200 else []
            )
            reachable = not isinstance(idx_res, BaseException) and idx_res.status_code == 200
            return cast(
                ProwlarrHealthStatusPayload,
                {
                    "reachable": reachable,
                    "indexers": indexers if isinstance(indexers, list) else [],
                    "statuses": statuses if isinstance(statuses, list) else [],
                    "health": health if isinstance(health, list) else [],
                },
            )
        except Exception as exc:
            return {
                "reachable": False,
                "indexers": [],
                "statuses": [],
                "health": [],
                "error": str(exc),
            }


prowlarr_client = ProwlarrClient()
