"""Spot torrents that pose as films or episodes but carry programs.

A common fake on public trackers is a release named like an episode
(`Show S02E08 1080p WEB ...`) whose only file is an `.exe`. These helpers look
at a torrent's file list (from a `.torrent` or from qBittorrent) and say whether
it is a likely fake (no video at all: refuse it) or only suspicious (a program
next to the video: warn).

Games are skipped: installers are expected there. Messages never include file
or release names, so they are safe to log and to show for any category.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from backend.app.services.torrent_stream import VIDEO_EXTENSIONS

# Files Windows runs (or opens as a launcher) when double-clicked.
EXECUTABLE_EXTENSIONS = frozenset(
    {
        ".exe",
        ".scr",
        ".pif",
        ".com",
        ".bat",
        ".cmd",
        ".msi",
        ".msp",
        ".lnk",
        ".vbs",
        ".vbe",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".hta",
        ".ps1",
        ".jar",
        ".cpl",
        ".reg",
    }
)

# Known-harmless marker files shipped inside genuine releases.
HARMLESS_FILE_NAMES = frozenset({"rarbg_do_not_mirror.exe"})

# Archive and disc-image extensions that neither Booth nor Jellyfin can stream directly.
ARCHIVE_EXTENSIONS = frozenset({".rar", ".7z", ".zip", ".tar", ".gz", ".bz2", ".xz", ".iso", ".img"})
_RAR_PART_RE = re.compile(r"\.r\d{2,3}\Z")

# A real video file is at least this big; anything smaller is a sample or a lure.
MIN_VIDEO_BYTES = 20 * 1024 * 1024

_MEDIA_NAME_RE = re.compile(
    r"(?i)(?:\bS\d{1,2}E\d{1,3}\b|\b\d{3,4}p\b|\bweb-?dl\b|\bwebrip\b|\bblu-?ray\b|\bbdrip\b|"
    r"\bhdtv\b|\bremux\b|\bx26[45]\b|\bh\.?26[45]\b|\bhevc\b)"
)
_MEDIA_CATEGORY_WORDS = ("movie", "film", "tv", "show", "series", "anime", "radarr", "sonarr", "adult")


@dataclass(frozen=True)
class FileVerdict:
    blocking: bool  # True: no video at all, refuse the grab
    reason: str


def _ext(path: str) -> str:
    base = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    dot = base.rfind(".")
    return base[dot:] if dot > 0 else ""


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1].lower()


def looks_like_media(name: str, category: str) -> bool:
    """True when the torrent should hold video: a media category or a video-style name."""
    cat = (category or "").strip().lower()
    if "game" in cat:
        return False
    if any(word in cat for word in _MEDIA_CATEGORY_WORDS):
        return True
    return bool(_MEDIA_NAME_RE.search(name or ""))


def _is_sample_path(path: str) -> bool:
    parts = path.replace("\\", "/").lower().split("/")
    return any(seg == "sample" for seg in parts[:-1]) or "sample" in parts[-1]


def _is_archive_path(path: str) -> bool:
    ext = _ext(path)
    return ext in ARCHIVE_EXTENSIONS or bool(_RAR_PART_RE.match(ext))


def assess_files(name: str, category: str, files: Iterable[tuple[str, int]]) -> FileVerdict | None:
    """Judge a torrent's `(path, size)` list. None means nothing to report."""
    entries = [(str(p or ""), int(s or 0)) for p, s in files]
    if not entries or not looks_like_media(name, category):
        return None

    has_watchable_video = any(
        _ext(p) in VIDEO_EXTENSIONS and s >= MIN_VIDEO_BYTES and not _is_sample_path(p) for p, s in entries
    )
    programs = [p for p, _ in entries if _ext(p) in EXECUTABLE_EXTENSIONS and _basename(p) not in HARMLESS_FILE_NAMES]
    if programs:
        exts = sorted({_ext(p) for p in programs})
        kinds = ", ".join(exts)
        # `Episode.mkv.exe`: a program dressed up as a video.
        disguised = any(_ext(_basename(p)[: -len(_ext(p))]) in VIDEO_EXTENSIONS for p in programs)
        has_video = any(_ext(p) in VIDEO_EXTENSIONS and s >= MIN_VIDEO_BYTES for p, s in entries)

        if disguised:
            return FileVerdict(True, f"A program ({kinds}) is disguised as a video file. Likely malware: delete it.")
        if not has_video:
            return FileVerdict(True, f"No video, only a program ({kinds}). Likely a fake release carrying malware.")
        return FileVerdict(False, f"Contains a program ({kinds}) next to the video. Don't open it.")

    if not has_watchable_video:
        if any(_is_archive_path(p) for p, _ in entries):
            return FileVerdict(
                True,
                "Packed in archive files (no watchable video inside). Not playable in Booth or Jellyfin.",
            )
        if any(_ext(p) in VIDEO_EXTENSIONS and _is_sample_path(p) for p, _ in entries):
            return FileVerdict(
                True,
                "Only a sample clip was found (no full watchable video inside).",
            )
    return None


# ---------------------------------------------------------------------------
# File list from .torrent bytes
# ---------------------------------------------------------------------------


def _bdecode(data: bytes, i: int, depth: int = 0) -> tuple[Any, int]:
    if depth > 64:
        raise ValueError("bencode nested too deep")
    c = data[i : i + 1]
    if c == b"i":
        end = data.index(b"e", i)
        return int(data[i + 1 : end]), end + 1
    if c == b"l":
        i += 1
        out: list[Any] = []
        while data[i : i + 1] != b"e":
            val, i = _bdecode(data, i, depth + 1)
            out.append(val)
        return out, i + 1
    if c == b"d":
        i += 1
        d: dict[bytes, Any] = {}
        while data[i : i + 1] != b"e":
            key, i = _bdecode(data, i, depth + 1)
            val, i = _bdecode(data, i, depth + 1)
            if isinstance(key, bytes):
                d[key] = val
        return d, i + 1
    if c.isdigit():
        colon = data.index(b":", i)
        length = int(data[i:colon])
        start = colon + 1
        if start + length > len(data):
            raise ValueError("bencode string overruns data")
        return data[start : start + length], start + length
    raise ValueError("invalid bencode")


def _text(raw: Any) -> str:
    return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else ""


def torrent_files(data: bytes) -> list[tuple[str, int]] | None:
    """`(path, size)` for every file in a v1 `.torrent`, or None when it can't be read."""
    try:
        meta, _ = _bdecode(data, 0)
        info = meta.get(b"info") if isinstance(meta, dict) else None
        if not isinstance(info, dict):
            return None
        name = _text(info.get(b"name.utf-8") or info.get(b"name"))
        files = info.get(b"files")
        if not isinstance(files, list):
            length = info.get(b"length")
            return [(name, int(length))] if isinstance(length, int) else None
        out: list[tuple[str, int]] = []
        for f in files:
            if not isinstance(f, dict):
                continue
            parts = f.get(b"path.utf-8") or f.get(b"path") or []
            path = "/".join(_text(p) for p in parts if isinstance(p, bytes))
            size = f.get(b"length")
            out.append((f"{name}/{path}" if name else path, int(size) if isinstance(size, int) else 0))
        return out
    except ValueError, IndexError, AttributeError, RecursionError:
        return None
