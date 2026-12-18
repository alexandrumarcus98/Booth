"""On-disk store for subtitles saved against library items.

A subtitle is downloaded from OpenSubtitles once, written to ``DATA_DIR/subtitles/<file_id>.srt`` and served from
there afterwards, so repeat plays and other users never spend the upstream's small daily download allowance.
Rows in ``library_subtitles`` tie a saved file to the library item it was picked for (subtitles are release
specific, so the choice is per item). Only text is stored; no secrets and no media.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import text

from backend.app.config import settings
from backend.app.database import engine

_SCHEMA_READY = False
_TOKEN_RE = re.compile(r"[a-z0-9]+")
# Words every release carries; they say nothing about which release a subtitle belongs to.
_NOISE = frozenset({"mkv", "mp4", "avi", "srt", "sub", "the", "and", "a", "of"})


def store_dir() -> Path:
    return Path(settings.DATA_DIR) / "subtitles"


def reset_schema_flag() -> None:
    global _SCHEMA_READY
    _SCHEMA_READY = False


async def ensure_schema() -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS library_subtitles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_key TEXT NOT NULL,
                    file_id INTEGER NOT NULL,
                    language TEXT NOT NULL DEFAULT '',
                    release TEXT NOT NULL DEFAULT '',
                    fps REAL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    saved_at REAL NOT NULL,
                    UNIQUE(item_key, file_id)
                )
                """
            )
        )
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_library_subtitles_item ON library_subtitles (item_key)"))
    _SCHEMA_READY = True


def _path_for(file_id: int) -> Path:
    return store_dir() / f"{int(file_id)}.srt"


def release_tokens(name: str) -> set[str]:
    base = PurePosixPath(name.replace("\\", "/")).name
    base = re.sub(r"\.(mkv|mp4|avi|srt)$", "", base, flags=re.IGNORECASE)
    return {t for t in _TOKEN_RE.findall(base.lower()) if t not in _NOISE and len(t) > 1}


_TITLE_STOP = frozenset({"the", "a", "an", "of", "and"})
_EPISODE_RE = re.compile(r"\bS(\d{1,2})[ ._-]?E(\d{1,3})\b", re.IGNORECASE)


def _word_set(text_: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", text_).encode("ascii", "ignore").decode().lower()
    return set(_TOKEN_RE.findall(folded))


def title_in_release(title: str, release: str) -> bool:
    """True when every meaningful word of the title (digits included, so sequels differ) is in the release name."""
    words = _word_set(title) - _TITLE_STOP
    return bool(words) and words <= _word_set(release)


def episode_from_name(file_name: str) -> tuple[int, int] | None:
    m = _EPISODE_RE.search(file_name)
    return (int(m.group(1)), int(m.group(2))) if m else None


def match_percent(file_name: str, release: str) -> int:
    """How closely a subtitle's release name matches the library file name (0-100, token overlap)."""
    a, b = release_tokens(file_name), release_tokens(release)
    if not a or not b:
        return 0
    return round(100 * len(a & b) / len(a | b))


async def list_saved(item_key: str) -> list[dict[str, Any]]:
    await ensure_schema()
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT file_id, language, release, fps, size_bytes, saved_at FROM library_subtitles "
                    "WHERE item_key = :k ORDER BY saved_at DESC"
                ),
                {"k": item_key},
            )
        ).fetchall()
    return [
        {"file_id": r[0], "language": r[1], "release": r[2], "fps": r[3], "size_bytes": r[4], "saved_at": r[5]}
        for r in rows
        if _path_for(r[0]).is_file()
    ]


async def is_saved(item_key: str, file_id: int) -> bool:
    await ensure_schema()
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT 1 FROM library_subtitles WHERE item_key = :k AND file_id = :f"),
                {"k": item_key, "f": int(file_id)},
            )
        ).fetchone()
    return bool(row) and _path_for(file_id).is_file()


def read_srt(file_id: int) -> str | None:
    try:
        return _path_for(file_id).read_text(encoding="utf-8")
    except OSError:
        return None


async def save(item_key: str, file_id: int, language: str, release: str, fps: float | None, srt: str) -> None:
    """Write the file (atomically) and link it to the item. Safe to call again for the same pair."""
    await ensure_schema()
    path = _path_for(file_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = srt.encode("utf-8")
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    tmp.write_bytes(data)
    tmp.replace(path)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO library_subtitles (item_key, file_id, language, release, fps, size_bytes, saved_at)
                VALUES (:k, :f, :l, :r, :fps, :sz, :ts)
                ON CONFLICT(item_key, file_id) DO UPDATE SET
                    language = excluded.language, release = excluded.release, fps = excluded.fps,
                    size_bytes = excluded.size_bytes, saved_at = excluded.saved_at
                """
            ),
            {
                "k": item_key,
                "f": int(file_id),
                "l": language[:20],
                "r": release[:300],
                "fps": fps,
                "sz": len(data),
                "ts": time.time(),
            },
        )


def have_file(file_id: int) -> bool:
    return _path_for(file_id).is_file()
