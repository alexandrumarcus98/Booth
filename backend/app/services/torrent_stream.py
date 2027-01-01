"""Helpers for watching a torrent while qBittorrent is still downloading it.

- Info-hash extraction from .torrent bytes and magnet URIs, so a grab can hand
  the player a `qb:<hash>` id straight away.
- Piece maths: which bytes of a file are already on disk, so the stream proxy
  never sends the zero-filled gaps of a preallocated, half-downloaded file.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import parse_qs, urlparse

# qBittorrent /api/v2/torrents/pieceStates: 0 = missing, 1 = downloading, 2 = have.
PIECE_HAVE = 2

_HEX40 = re.compile(r"\A[0-9a-fA-F]{40}\Z")
_B32 = re.compile(r"\A[A-Z2-7]{32}\Z")
_QB_ITEM_RE = re.compile(r"\Aqb:([0-9a-fA-F]{40})(?::(\d{1,5}))?\Z", re.IGNORECASE)
_EP_NUM_RE = re.compile(r"(?i)(?:\bS(\d{1,2})\s*E(\d{1,3})\b|\b(\d{1,2})x(\d{2})\b)")
_NATURAL_TOKEN_RE = re.compile(r"(\d+)")
MIN_PACK_VIDEO_BYTES = 20 * 1024 * 1024

VIDEO_EXTENSIONS = (
    ".mkv",
    ".mp4",
    ".m4v",
    ".avi",
    ".mov",
    ".webm",
    ".ts",
    ".m2ts",
    ".wmv",
    ".mpg",
    ".mpeg",
)


# ---------------------------------------------------------------------------
# Info-hash
# ---------------------------------------------------------------------------


def _bencode_end(data: bytes, i: int) -> int:
    """Return the index just past the bencoded value that starts at ``i``."""
    c = data[i : i + 1]
    if c == b"i":
        j = data.index(b"e", i)
        return j + 1
    if c in (b"l", b"d"):
        i += 1
        while data[i : i + 1] != b"e":
            i = _bencode_end(data, i)
        return i + 1
    if c.isdigit():
        colon = data.index(b":", i)
        length = int(data[i:colon])
        return colon + 1 + length
    raise ValueError("invalid bencode")


def torrent_info_hash(data: bytes) -> str | None:
    """SHA-1 v1 info-hash (lowercase hex) of a .torrent file, or None if malformed."""
    try:
        if not data or data[:1] != b"d":
            return None
        i = 1
        while data[i : i + 1] != b"e":
            key_end = _bencode_end(data, i)
            colon = data.index(b":", i)
            key = data[colon + 1 : key_end]
            value_end = _bencode_end(data, key_end)
            if key == b"info":
                return hashlib.sha1(data[key_end:value_end]).hexdigest()
            i = value_end
    except ValueError, IndexError:
        return None
    return None


def magnet_info_hash(uri: str) -> str | None:
    """Lowercase hex v1 info-hash from a magnet URI (hex or base32 btih), or None."""
    try:
        parsed = urlparse(uri or "")
    except ValueError:
        return None
    if parsed.scheme.lower() != "magnet":
        return None
    for xt in parse_qs(parsed.query).get("xt", []):
        if not xt.lower().startswith("urn:btih:"):
            continue
        value = xt[9:].strip()
        if _HEX40.match(value):
            return value.lower()
        if _B32.match(value.upper()):
            return base64.b32decode(value.upper()).hex()
    return None


def normalize_info_hash(value: str | None) -> str | None:
    """Return a lowercase 40-hex info-hash, or None for anything else."""
    v = (value or "").strip()
    if _HEX40.match(v):
        return v.lower()
    if _B32.match(v.upper()):
        return base64.b32decode(v.upper()).hex()
    return None


# ---------------------------------------------------------------------------
# Picking the file to play
# ---------------------------------------------------------------------------


def parse_qb_item_id(item_id: str | None) -> tuple[str | None, int | None]:
    """Parse `qb:<hash>` or `qb:<hash>:<file_index>` into `(lowercase_hash, file_index)`."""
    raw = (item_id or "").strip()
    m = _QB_ITEM_RE.match(raw)
    if not m:
        return None, None
    idx = int(m.group(2)) if m.group(2) is not None else None
    return m.group(1).lower(), idx


def _is_sample_name(name: str) -> bool:
    parts = name.replace("\\", "/").lower().split("/")
    return any(seg == "sample" for seg in parts[:-1]) or "sample" in parts[-1]


def _natural_sort_key(name: str) -> tuple[Any, ...]:
    base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    ep = _EP_NUM_RE.search(base)
    if ep:
        s_num = int(ep.group(1) or ep.group(3))
        e_num = int(ep.group(2) or ep.group(4))
        return (0, s_num, e_num, [int(t) if t.isdigit() else t for t in _NATURAL_TOKEN_RE.split(base)])
    return (1, 0, 0, [int(t) if t.isdigit() else t for t in _NATURAL_TOKEN_RE.split(base)])


def list_stream_files(
    files: Sequence[dict[str, Any]],
    *,
    min_bytes: int = MIN_PACK_VIDEO_BYTES,
) -> list[tuple[int, dict[str, Any]]]:
    """Return all watchable non-sample video files in natural watch order.

    Each tuple is `(position_in_torrent, file_entry)`. Falls back to smaller
    non-sample video files if none meet `min_bytes`.
    """
    large: list[tuple[int, dict[str, Any]]] = []
    small: list[tuple[int, dict[str, Any]]] = []
    for pos, f in enumerate(files):
        name = str(f.get("name") or "")
        if not name.lower().endswith(VIDEO_EXTENSIONS) or _is_sample_name(name):
            continue
        size = int(f.get("size") or 0)
        if size >= min_bytes:
            large.append((pos, f))
        else:
            small.append((pos, f))
    candidates = large or small
    candidates.sort(key=lambda pair: _natural_sort_key(str(pair[1].get("name") or "")))
    return candidates


def pick_stream_file_by_index(
    files: Sequence[dict[str, Any]],
    file_index: int | None,
) -> tuple[int, dict[str, Any]] | None:
    """Return `(pos, entry)` for an explicit torrent file index if it is a watchable video."""
    if file_index is None:
        return pick_stream_file(files)
    if file_index < 0 or file_index >= len(files):
        return None
    entry = files[file_index]
    name = str(entry.get("name") or "")
    if not name.lower().endswith(VIDEO_EXTENSIONS) or _is_sample_name(name):
        return None
    return file_index, entry


def pick_stream_file(
    files: Sequence[dict[str, Any]],
) -> tuple[int, dict[str, Any]] | None:
    """Pick the main video in a torrent's file list (qBittorrent /torrents/files).

    Returns (position in torrent order, file entry): the largest non-sample video.
    """
    best: tuple[tuple[int, int], int, dict[str, Any]] | None = None
    for pos, f in enumerate(files):
        name = str(f.get("name") or "")
        lower = name.lower()
        if not lower.endswith(VIDEO_EXTENSIONS):
            continue
        not_sample = 0 if _is_sample_name(name) else 1
        score = (not_sample, int(f.get("size") or 0))
        if best is None or score > best[0]:
            best = (score, pos, f)
    if best is None:
        return None
    return best[1], best[2]


def file_offset(files: Sequence[dict[str, Any]], pos: int) -> int:
    """Byte offset of files[pos] inside the torrent's concatenated payload."""
    return sum(int(f.get("size") or 0) for f in files[:pos])


# ---------------------------------------------------------------------------
# Piece maths
# ---------------------------------------------------------------------------


def available_end(
    start: int,
    end: int,
    offset: int,
    piece_size: int,
    piece_states: Sequence[int],
) -> int | None:
    """Clamp a requested file byte range to what is already downloaded.

    ``start``/``end`` are inclusive file positions, ``offset`` is the file's
    position in the torrent. Returns the last byte that can be served from
    ``start`` onwards without crossing a missing piece, or None when the piece
    holding ``start`` itself isn't downloaded yet.
    """
    if piece_size <= 0 or start > end:
        return None
    first = (offset + start) // piece_size
    last = (offset + end) // piece_size
    if first >= len(piece_states) or piece_states[first] != PIECE_HAVE:
        return None
    p = first
    while p <= last and p < len(piece_states) and piece_states[p] == PIECE_HAVE:
        p += 1
    if p > last:
        return end
    # p is the first missing piece; serve up to the byte before it.
    return min(end, p * piece_size - offset - 1)


def contiguous_fraction(size: int, offset: int, piece_size: int, piece_states: Sequence[int]) -> float:
    """Share of the file (0..1) that is playable from the start without a gap."""
    if size <= 0 or piece_size <= 0:
        return 0.0
    end = available_end(0, size - 1, offset, piece_size, piece_states)
    if end is None:
        return 0.0
    return round((end + 1) / size, 4)


def describe_states(piece_states: list[int]) -> str:
    """Tiny summary for logs: '120/800 pieces'."""
    have = sum(1 for s in piece_states if s == PIECE_HAVE)
    return f"{have}/{len(piece_states)} pieces"
