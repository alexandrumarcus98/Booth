"""Merged, vault-filtered library view shared by library, queue, and title routes."""

from __future__ import annotations

import asyncio
from typing import Any

from backend.app.services.library_mirror import (
    attach_direct_movie_posters,
    get_last_good_qbit_torrents,
    get_library_overview_from_mirror,
    merge_qbit_torrents_into_library,
    remember_qbit_torrents,
    sync_library_mirror,
)
from backend.app.services.qbittorrent import qb_client
from backend.app.services.title_colours import set_colour
from backend.app.services.title_facts import TitleKey, load_facts, title_key
from backend.app.services.vault_covers import attach_vault_covers


async def last_known_torrents(*, force_refresh: bool = False) -> tuple[bool, list[dict[str, Any]]]:
    """Return (qbit_stale, torrents) using live qBittorrent or the last good snapshot."""
    qb_ok, live_torrents = await qb_client.get_queue_with_status(filter_status="all", force_refresh=force_refresh)
    if qb_ok:
        torrents = [dict(t) for t in live_torrents]
        remember_qbit_torrents(torrents)
        return False, torrents
    cached = get_last_good_qbit_torrents()
    if cached:
        return True, cached
    return False, []


def _item_title_id(raw_id: Any, service: str) -> str:
    text_id = str(raw_id or "")
    return text_id if text_id.startswith("qb:") else f"{service}:{text_id}"


async def _attach_title_facts(overview: dict[str, Any], *, vault_unlocked: bool) -> dict[str, Any]:
    buckets: tuple[tuple[str, str, str], ...] = (
        ("movies", "movie", "radarr"),
        ("shows", "tv", "sonarr"),
    )
    keys: set[TitleKey] = set()
    for bucket_name, kind, _ in buckets:
        for item in overview.get(bucket_name) or []:
            key = title_key(kind, str(item.get("title") or ""), int(item.get("year") or 0))
            if key is not None:
                keys.add(key)

    facts_map = await load_facts(keys)

    for bucket_name, kind, service in buckets:
        for item in overview.get(bucket_name) or []:
            item["title_id"] = _item_title_id(item.get("id"), service)
            key = title_key(kind, str(item.get("title") or ""), int(item.get("year") or 0))
            facts = facts_map.get(key) if key is not None else None
            name_key = key[1] if key is not None else ""
            item["colour"] = facts.colour if (facts and facts.colour) else set_colour(name_key)
            item["runtime_min"] = (facts.runtime_min or None) if facts else None
            item["backdrop_url"] = (
                f"/api/media/preview/img/{facts.backdrop}?size=w1280" if (facts and facts.backdrop) else None
            )
            if not item.get("poster_url") and facts and facts.poster:
                item["poster_url"] = f"/api/media/preview/img/{facts.poster}?size=w342"

    if not vault_unlocked:
        overview["adult"] = []
        overview["total_adult"] = 0
        return overview

    for item in overview.get("adult") or []:
        item["title_id"] = _item_title_id(item.get("id"), "whisparr")
        key = title_key("adult", str(item.get("title") or ""), int(item.get("year") or 0))
        name_key = key[1] if key is not None else ""
        item["colour"] = set_colour(name_key)
        item["runtime_min"] = None
        item["backdrop_url"] = None

    return overview


async def load_library(vault_unlocked: bool, refresh: bool = False) -> dict[str, Any]:
    """Build the merged, vault-filtered library overview with title ids, facts, and colours."""
    if refresh:
        await sync_library_mirror()
    overview = await get_library_overview_from_mirror(vault_unlocked=vault_unlocked)
    qbit_stale, torrents = await last_known_torrents(force_refresh=refresh)
    merged = merge_qbit_torrents_into_library(
        overview,
        torrents,
        vault_unlocked=vault_unlocked,
        qbit_stale=qbit_stale,
    )
    merged = await attach_direct_movie_posters(merged)
    merged = await _attach_title_facts(merged, vault_unlocked=vault_unlocked)
    return await asyncio.to_thread(attach_vault_covers, merged, vault_unlocked)
