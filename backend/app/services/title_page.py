"""Build the single-title response for GET /api/title/{title_id}."""

from __future__ import annotations

import re
from typing import Any, Literal, cast

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.ai_prompts import parse_release_attributes
from backend.app.database import engine
from backend.app.schemas import TitleCopy, TitleResponse
from backend.app.services import media_db
from backend.app.services.library_mirror import (
    _base_match_key,
    _clean_torrent_display_title,
    _find_matching_entry,
    describe_torrent,
    get_library_overview_from_mirror,
)
from backend.app.services.library_view import load_library_with_torrents, match_torrents
from backend.app.services.queue_safety import queue_warnings
from backend.app.services.title_colours import set_colour
from backend.app.services.title_facts import TitleFacts, load_facts, load_facts_by_tmdb, title_key
from backend.app.services.upstream_types import QBitTorrentInfo
from backend.app.services.vault_rules import is_adult_torrent

_MAX_TITLE_ID_LEN = 128
_TMDB_ID_RE = re.compile(r"^tmdb:(movie|tv):(\d+)$")
_QB_ID_RE = re.compile(r"^qb:([0-9a-f]{40})$")
_ARR_ID_RE = re.compile(r"^(radarr|sonarr):(\d+)$")
_SAME_FILE_TOLERANCE = 0.02


def _parse_attrs(name: str) -> tuple[str | None, str | None]:
    attrs = parse_release_attributes(name)
    raw_res = attrs.get("resolution")
    raw_src = attrs.get("source")
    resolution = str(raw_res) if isinstance(raw_res, str) and raw_res else None
    source = str(raw_src) if isinstance(raw_src, str) and raw_src and raw_src != "Unknown" else None
    return resolution, source


def _same_size(size_a: int, size_b: int) -> bool:
    if size_a <= 0 or size_b <= 0:
        return False
    return abs(size_a - size_b) / max(size_a, size_b) <= _SAME_FILE_TOLERANCE


async def _load_arr_file_info(service: str, external_id: int) -> tuple[int, str]:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT size_bytes, file_path FROM library_items WHERE service = :svc AND external_id = :ext"),
                {"svc": service, "ext": external_id},
            )
        ).first()
    if row is None:
        return 0, ""
    return int(row[0] or 0), str(row[1] or "")


def _find_in_library(
    library: dict[str, Any], title_id: str
) -> tuple[Literal["movie", "tv", "adult"], dict[str, Any]] | None:
    buckets: tuple[tuple[str, Literal["movie", "tv", "adult"]], ...] = (
        ("movies", "movie"),
        ("shows", "tv"),
        ("adult", "adult"),
    )
    for bucket_name, kind in buckets:
        for item in library.get(bucket_name) or []:
            if str(item.get("title_id") or "") == title_id:
                return kind, item
    return None


def _resolve_qb_alias(
    library: dict[str, Any],
    torrents: list[dict[str, Any]],
    torrent_hash: str,
    *,
    vault_unlocked: bool,
) -> tuple[Literal["movie", "tv", "adult"], dict[str, Any]] | None:
    """Map a secondary or replaced qb:<hash> id to its canonical entry in the vault-filtered library."""
    raw = next((t for t in torrents if str(t.get("hash") or "").strip().lower() == torrent_hash), None)
    if raw is None:
        return None
    if is_adult_torrent(raw) and not vault_unlocked:
        return None
    desc = describe_torrent(raw)
    if desc is None:
        return None
    if desc.kind == "adult":
        if not vault_unlocked:
            return None
        bucket_name = "adult"
        resolved_kind: Literal["movie", "tv", "adult"] = "adult"
    elif desc.kind == "tv":
        bucket_name = "shows"
        resolved_kind = "tv"
    else:
        bucket_name = "movies"
        resolved_kind = "movie"
    bucket = list(library.get(bucket_name) or [])
    idx = _find_matching_entry(bucket, desc.match_key, desc.year)
    if idx is None:
        return None
    return resolved_kind, bucket[idx]


async def _resolve_arr_alias(
    library: dict[str, Any],
    title_id: str,
) -> tuple[Literal["movie", "tv", "adult"], dict[str, Any]] | None:
    """Map a missing radarr:/sonarr: id to the finished download that replaced it.

    Never resolves whisparr: ids so locked vault titles stay indistinguishable from unknown ones.
    """
    match = _ARR_ID_RE.fullmatch(title_id)
    if match is None:
        return None
    service = match.group(1)
    ext_id = int(match.group(2))
    if ext_id <= 0:
        return None
    mirror = await get_library_overview_from_mirror(vault_unlocked=False)
    is_show = service == "sonarr"
    raw_bucket = mirror.get("shows" if is_show else "movies") or []
    entry = next((e for e in raw_bucket if int(e.get("id") or 0) == ext_id), None)
    if entry is None:
        return None
    key = _base_match_key(_clean_torrent_display_title(str(entry.get("title") or "")))
    year = int(entry.get("year") or 0) or None
    target_bucket = list(library.get("shows" if is_show else "movies") or [])
    idx = _find_matching_entry(target_bucket, key, year)
    if idx is None:
        return None
    resolved_kind: Literal["movie", "tv", "adult"] = "tv" if is_show else "movie"
    return resolved_kind, target_bucket[idx]


def _find_owned_by_tmdb(
    library: dict[str, Any],
    kind: Literal["movie", "tv"],
    tmdb_num: int,
    facts: TitleFacts | None,
) -> dict[str, Any] | None:
    bucket_name = "movies" if kind == "movie" else "shows"
    for item in library.get(bucket_name) or []:
        if tmdb_num > 0 and int(item.get("tmdb_id") or 0) == tmdb_num:
            return dict(item)
        if facts is not None:
            key = title_key(kind, str(item.get("title") or ""), int(item.get("year") or 0))
            if key == (facts.kind, facts.name_key, facts.year):
                return dict(item)
    return None


async def _build_copies(
    kind: Literal["movie", "tv", "adult"],
    item: dict[str, Any],
    torrents: list[dict[str, Any]],
) -> list[TitleCopy]:
    tid = str(item["title_id"])
    is_direct = tid.startswith("qb:")
    copies: list[TitleCopy] = []
    arr_size = 0

    if not is_direct and item.get("has_file"):
        service, _, raw_ext = tid.partition(":")
        if raw_ext.isdigit() and service in ("radarr", "sonarr", "whisparr"):
            arr_size, file_path = await _load_arr_file_info(service, int(raw_ext))
            resolution, source = _parse_attrs(file_path or str(item.get("title") or ""))
            copies.append(
                TitleCopy(
                    play_id=tid,
                    resolution=resolution,
                    source=source,
                    size_bytes=arr_size,
                    state="ready",
                )
            )

    matched_torrents: list[dict[str, Any]] = []
    if kind == "adult":
        target_hash = tid.removeprefix("qb:").lower() if is_direct else ""
        for t in torrents:
            t_hash = str(t.get("hash") or "").strip().lower()
            desc = describe_torrent(t)
            if desc is None or desc.kind != "adult":
                continue
            if (is_direct and t_hash == target_hash) or _find_matching_entry([item], desc.match_key, desc.year) == 0:
                matched_torrents.append(t)
    elif torrents:
        refs = await match_torrents(torrents)
        target_hash = tid.removeprefix("qb:").lower() if is_direct else ""
        for t in torrents:
            t_hash = str(t.get("hash") or "").strip().lower()
            ref = refs.get(t_hash)
            if (ref is not None and ref.title_id == tid) or (is_direct and t_hash == target_hash):
                matched_torrents.append(t)

    warnings = await queue_warnings(cast(list[QBitTorrentInfo], matched_torrents)) if matched_torrents else {}
    for t in matched_torrents:
        raw_hash = str(t.get("hash") or "")
        t_hash = raw_hash.strip().lower()
        t_size = int(t.get("size") or 0)
        if arr_size > 0 and _same_size(arr_size, t_size):
            continue
        try:
            progress = float(t.get("progress") or 0.0)
        except TypeError, ValueError:
            progress = 0.0
        progress = max(0.0, min(1.0, progress))
        t_ready = progress >= 0.999
        t_pct = 100 if t_ready else round(progress * 100)
        resolution, source = _parse_attrs(str(t.get("name") or ""))
        copies.append(
            TitleCopy(
                play_id=f"qb:{t_hash}",
                resolution=resolution,
                source=source,
                size_bytes=t_size,
                state="ready" if t_ready else "downloading",
                download_pct=None if t_ready else t_pct,
                file_warning=warnings.get(raw_hash) or warnings.get(t_hash),
            )
        )

    if not copies:
        if item.get("has_file"):
            raw_res = item.get("resolution")
            copies.append(
                TitleCopy(
                    play_id=tid,
                    resolution=str(raw_res) if isinstance(raw_res, str) and raw_res else None,
                    source=None,
                    size_bytes=0,
                    state="ready",
                )
            )
        elif item.get("download_id"):
            copies.append(
                TitleCopy(
                    play_id=str(item["download_id"]),
                    resolution=None,
                    source=None,
                    size_bytes=0,
                    state="downloading",
                    download_pct=int(item.get("download_pct") or 0),
                )
            )
        elif is_direct:
            raw_res = item.get("resolution")
            copies.append(
                TitleCopy(
                    play_id=tid,
                    resolution=str(raw_res) if isinstance(raw_res, str) and raw_res else None,
                    source=None,
                    size_bytes=0,
                    state="downloading",
                    download_pct=int(item.get("progress_pct") or 0),
                )
            )

    return copies


async def build_title(
    title_id: str,
    *,
    vault_unlocked: bool,
    user_id: int,
    db: AsyncSession,
) -> TitleResponse | None:
    """Build a TitleResponse from local state only, applying strict vault stealth."""
    if not title_id or len(title_id) > _MAX_TITLE_ID_LEN:
        return None

    tmdb_match = _TMDB_ID_RE.fullmatch(title_id)
    if tmdb_match is not None:
        tmdb_kind: Literal["movie", "tv"] = "tv" if tmdb_match.group(1) == "tv" else "movie"
        tmdb_num = int(tmdb_match.group(2))
        if tmdb_num <= 0:
            return None
        library, torrents = await load_library_with_torrents(vault_unlocked=vault_unlocked)
        facts = await load_facts_by_tmdb(tmdb_kind, tmdb_num)
        owned = _find_owned_by_tmdb(library, tmdb_kind, tmdb_num, facts)
        if owned is None:
            if facts is None:
                return None
            return TitleResponse(
                title_id=f"tmdb:{tmdb_kind}:{tmdb_num}",
                kind=tmdb_kind,
                title=facts.title,
                year=facts.year or None,
                runtime_min=(facts.runtime_min or None) if tmdb_kind == "movie" else None,
                director=(facts.director or None) if tmdb_kind == "movie" else None,
                overview=facts.overview or None,
                poster_url=f"/api/media/preview/img/{facts.poster}?size=w342" if facts.poster else None,
                backdrop_url=f"/api/media/preview/img/{facts.backdrop}?size=w1280" if facts.backdrop else None,
                colour=facts.colour or set_colour(facts.name_key),
                state="missing",
                play_id=None,
                copies=[],
            )
        kind: Literal["movie", "tv", "adult"] = tmdb_kind
        item = owned
    else:
        library, torrents = await load_library_with_torrents(vault_unlocked=vault_unlocked)
        found = _find_in_library(library, title_id)
        if found is None:
            qb_match = _QB_ID_RE.fullmatch(title_id)
            if qb_match is not None:
                found = _resolve_qb_alias(library, torrents, qb_match.group(1), vault_unlocked=vault_unlocked)
            else:
                found = await _resolve_arr_alias(library, title_id)
        if found is None:
            return None
        kind, item = found

    tid = str(item["title_id"])
    year = int(item.get("year") or 0) or None
    added_raw = float(item.get("added_at") or 0.0)
    added_at = added_raw if added_raw > 0 else None
    is_adult = kind == "adult"

    facts = None
    if not is_adult:
        key = title_key(kind, str(item.get("title") or ""), int(item.get("year") or 0))
        if key is not None:
            facts = (await load_facts([key])).get(key)
        if facts is None and int(item.get("tmdb_id") or 0) > 0:
            facts = await load_facts_by_tmdb(kind, int(item["tmdb_id"]))

    copies = await _build_copies(kind, item, torrents)
    ready_copies = [c for c in copies if c.state == "ready"]
    dl_copies = [c for c in copies if c.state == "downloading"]

    if ready_copies:
        state: Literal["ready", "downloading", "missing"] = "ready"
        download_pct: int | None = None
        play_id: str | None = ready_copies[0].play_id
    elif dl_copies:
        best_dl = max(dl_copies, key=lambda c: c.download_pct or 0)
        state = "downloading"
        download_pct = best_dl.download_pct
        play_id = best_dl.play_id
    else:
        state = "missing"
        download_pct = None
        play_id = None

    position_seconds = 0.0
    duration_seconds = 0.0
    completed = False
    if play_id:
        prog = await media_db.get_resume_progress_row(db, user_id=user_id, item_id=play_id)
        if prog is None and play_id != tid:
            prog = await media_db.get_resume_progress_row(db, user_id=user_id, item_id=tid)
        if prog is not None:
            position_seconds = round(float(prog.position_seconds or 0.0), 2)
            duration_seconds = round(float(prog.duration_seconds or 0.0), 2)
            completed = bool(prog.completed)

    poster_url = item.get("poster_url") or (
        f"/api/media/preview/img/{facts.poster}?size=w342" if (not is_adult and facts and facts.poster) else None
    )
    backdrop_url = (
        None
        if is_adult
        else (
            item.get("backdrop_url")
            or (f"/api/media/preview/img/{facts.backdrop}?size=w1280" if (facts and facts.backdrop) else None)
        )
    )
    colour = str(facts.colour) if (not is_adult and facts and facts.colour) else str(item["colour"])

    return TitleResponse(
        title_id=tid,
        kind=kind,
        title=str(item.get("title") or ""),
        year=year,
        runtime_min=None if is_adult or kind == "tv" else ((facts.runtime_min or None) if facts else None),
        director=None if is_adult or kind == "tv" else ((facts.director or None) if facts else None),
        overview=None if is_adult else ((facts.overview or None) if facts else None),
        poster_url=poster_url,
        backdrop_url=backdrop_url,
        colour=colour,
        episode_count=(int(item.get("episode_count") or 0) or None) if kind == "tv" else None,
        first_episode_only=(kind == "tv" and not tid.startswith("qb:")),
        added_at=added_at,
        state=state,
        download_pct=download_pct,
        play_id=play_id,
        position_seconds=position_seconds,
        duration_seconds=duration_seconds,
        completed=completed,
        copies=copies,
    )
