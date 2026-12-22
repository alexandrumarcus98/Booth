"""Per-torrent file-safety warnings for the download queue.

A torrent's file list never changes once qBittorrent has its metadata, so each
verdict is fetched once and cached by hash. Covers every torrent in the queue,
including Radarr/Sonarr grabs and magnet links that Booth could not inspect
before adding them.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict

from backend.app.services.file_safety import assess_files
from backend.app.services.qbittorrent import qb_client
from backend.app.services.upstream_types import QBitTorrentInfo

_CACHE_MAX = 2000
# New file lists fetched per queue request; the rest come on later polls.
_FETCH_PER_CALL = 25
_FETCH_CONCURRENCY = 6

_verdicts: OrderedDict[str, str | None] = OrderedDict()


def _has_metadata(t: QBitTorrentInfo) -> bool:
    state = str(t.get("state") or "")
    return int(t.get("size") or 0) > 0 and not state.startswith(("metaDL", "forcedMetaDL"))


async def _assess(t: QBitTorrentInfo, sem: asyncio.Semaphore) -> tuple[str, str | None, bool]:
    torrent_hash = str(t.get("hash") or "")
    async with sem:
        rows = await qb_client.get_torrent_files(torrent_hash)
    if not rows:
        return torrent_hash, None, False  # unknown: try again on a later poll
    files = [(str(r.get("name") or ""), int(r.get("size") or 0)) for r in rows]
    verdict = assess_files(str(t.get("name") or ""), str(t.get("category") or ""), files)
    return torrent_hash, (verdict.reason if verdict else None), True


async def queue_warnings(torrents: list[QBitTorrentInfo]) -> dict[str, str]:
    """Map hash -> warning for torrents whose files look unsafe."""
    pending = [t for t in torrents if t.get("hash") and _has_metadata(t) and str(t.get("hash")) not in _verdicts][
        :_FETCH_PER_CALL
    ]
    if pending:
        sem = asyncio.Semaphore(_FETCH_CONCURRENCY)
        for torrent_hash, reason, known in await asyncio.gather(*(_assess(t, sem) for t in pending)):
            if known:
                _verdicts[torrent_hash] = reason
        while len(_verdicts) > _CACHE_MAX:
            _verdicts.popitem(last=False)

    out: dict[str, str] = {}
    for t in torrents:
        reason = _verdicts.get(str(t.get("hash") or ""))
        if reason:
            out[str(t["hash"])] = reason
    return out


def clear_cache() -> None:
    _verdicts.clear()
