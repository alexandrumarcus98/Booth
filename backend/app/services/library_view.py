"""Merged, vault-filtered library view shared by library, queue, and title routes."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.app.services.library_mirror import (
    TorrentTitle,
    _find_matching_entry,
    attach_direct_movie_posters,
    describe_torrent,
    get_last_good_qbit_torrents,
    get_library_overview_from_mirror,
    merge_qbit_torrents_into_library,
    remember_qbit_torrents,
    sync_library_mirror,
)
from backend.app.services.qbittorrent import qb_client
from backend.app.services.title_colours import set_colour
from backend.app.services.title_facts import TitleKey, load_facts, load_facts_by_tmdb, title_key
from backend.app.services.vault_covers import attach_vault_covers

logger = logging.getLogger("muuvies.library_view")


@dataclass(frozen=True)
class TitleRef:
    title_id: str
    title: str | None
    year: int | None
    poster_url: str | None
    colour: str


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
            if facts is None and int(item.get("tmdb_id") or 0) > 0:
                facts = await load_facts_by_tmdb(kind, int(item["tmdb_id"]))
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


async def load_library_with_torrents(
    vault_unlocked: bool,
    refresh: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build the merged, vault-filtered library overview alongside the torrent snapshot used."""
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
    merged = await asyncio.to_thread(attach_vault_covers, merged, vault_unlocked)
    return merged, torrents


async def load_library(vault_unlocked: bool, refresh: bool = False) -> dict[str, Any]:
    """Build the merged, vault-filtered library overview with title ids, facts, and colours."""
    merged, _ = await load_library_with_torrents(vault_unlocked=vault_unlocked, refresh=refresh)
    return merged


async def match_torrents(torrents: Sequence[Mapping[str, Any]]) -> dict[str, TitleRef]:
    """Map media torrent hashes to their library or direct TitleRef.

    Always loads the non-vault *arr overview (vault_unlocked=False). Adult torrents
    never match *arr entries or TMDB facts and receive only a stable set colour.
    """
    described: list[TorrentTitle] = []
    for raw in torrents:
        if not isinstance(raw, Mapping):
            continue
        desc = describe_torrent(raw)
        if desc is not None:
            described.append(desc)
    if not described:
        return {}

    overview = await get_library_overview_from_mirror(vault_unlocked=False)
    movies: list[dict[str, Any]] = list(overview.get("movies") or [])
    shows: list[dict[str, Any]] = list(overview.get("shows") or [])

    non_adult_raw: list[Mapping[str, Any]] = [
        raw
        for raw in torrents
        if isinstance(raw, Mapping) and (d := describe_torrent(raw)) is not None and d.kind != "adult"
    ]
    merged = merge_qbit_torrents_into_library(overview, non_adult_raw, vault_unlocked=False)
    merged_movies: list[dict[str, Any]] = list(merged.get("movies") or [])
    merged_shows: list[dict[str, Any]] = list(merged.get("shows") or [])

    fact_keys: set[TitleKey] = set()
    matched_entries: dict[str, tuple[str, dict[str, Any] | None, str]] = {}
    for desc in described:
        if desc.kind == "adult":
            continue
        raw_bucket = shows if desc.kind == "tv" else movies
        merged_bucket = merged_shows if desc.kind == "tv" else merged_movies
        service = "sonarr" if desc.kind == "tv" else "radarr"

        merged_idx = _find_matching_entry(merged_bucket, desc.match_key, desc.year)
        if merged_idx is not None:
            canonical_entry = merged_bucket[merged_idx]
            canonical_id = _item_title_id(canonical_entry.get("id"), service)
        else:
            canonical_id = f"qb:{desc.hash}"

        idx = _find_matching_entry(raw_bucket, desc.match_key, desc.year)
        if idx is not None:
            entry = raw_bucket[idx]
            matched_entries[desc.hash] = (service, entry, canonical_id)
            ekey = title_key(desc.kind, str(entry.get("title") or ""), int(entry.get("year") or 0))
            if ekey is not None:
                fact_keys.add(ekey)
        else:
            matched_entries[desc.hash] = ("", None, canonical_id)
            dkey = title_key(desc.kind, desc.title, desc.year or 0)
            if dkey is not None:
                fact_keys.add(dkey)

    facts_map = await load_facts(fact_keys) if fact_keys else {}

    refs: dict[str, TitleRef] = {}
    for desc in described:
        if desc.kind == "adult":
            akey = title_key("adult", desc.title, desc.year or 0)
            refs[desc.hash] = TitleRef(
                title_id=f"qb:{desc.hash}",
                title=None,
                year=None,
                poster_url=None,
                colour=set_colour(akey[1] if akey is not None else ""),
            )
            continue

        _service, matched_entry, canonical_id = matched_entries[desc.hash]
        if matched_entry is not None:
            ekey = title_key(desc.kind, str(matched_entry.get("title") or ""), int(matched_entry.get("year") or 0))
            facts = facts_map.get(ekey) if ekey is not None else None
            name_key = ekey[1] if ekey is not None else ""
            poster_url = matched_entry.get("poster_url") or (
                f"/api/media/preview/img/{facts.poster}?size=w342" if (facts and facts.poster) else None
            )
            refs[desc.hash] = TitleRef(
                title_id=canonical_id,
                title=str(matched_entry.get("title") or "") or None,
                year=int(matched_entry.get("year") or 0) or None,
                poster_url=str(poster_url) if poster_url else None,
                colour=facts.colour if (facts and facts.colour) else set_colour(name_key),
            )
            continue

        dkey = title_key(desc.kind, desc.title, desc.year or 0)
        facts = facts_map.get(dkey) if dkey is not None else None
        name_key = dkey[1] if dkey is not None else ""
        if facts is not None:
            refs[desc.hash] = TitleRef(
                title_id=canonical_id,
                title=facts.title or None,
                year=desc.year or None,
                poster_url=f"/api/media/preview/img/{facts.poster}?size=w342" if facts.poster else None,
                colour=facts.colour if facts.colour else set_colour(name_key),
            )
        else:
            refs[desc.hash] = TitleRef(
                title_id=canonical_id,
                title=None,
                year=desc.year or None,
                poster_url=None,
                colour=set_colour(name_key),
            )

    return refs
