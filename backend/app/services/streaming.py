"""Fernet-encrypted stream tokens, HTTP 206 byte-range parsing, and media source resolution."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import mimetypes
import posixpath
import re
import stat
import time
from collections.abc import AsyncIterator
from email.utils import formatdate
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, status
from sqlalchemy import text

try:
    import asyncssh
except ImportError:  # pragma: no cover - optional in bare environments
    asyncssh = None  # type: ignore[assignment]

from backend.app.config import settings
from backend.app.database import engine
from backend.app.security import decrypt_text, encrypt_text
from backend.app.services.arr_client import (
    radarr_client,
    sonarr_client,
    whisparr_client,
)
from backend.app.services.http_clients import get_telemetry_client
from backend.app.services.library_mirror import (
    ensure_library_mirror_schema,
    update_library_item_file_path,
)
from backend.app.services.qbittorrent import qb_client
from backend.app.services.url_safety import has_control_chars
from backend.app.services.vault_rules import is_adult_torrent

logger = logging.getLogger("muuvies.stream")

CHUNK_SIZE = 512 * 1024
# SFTP direct play: a small first read so the browser's probe requests get
# their first byte fast, then 1 MiB reads (asyncssh splits each into parallel
# SFTP requests) kept a few chunks ahead of the HTTP writer.
SFTP_FIRST_CHUNK_SIZE = 64 * 1024
SFTP_CHUNK_SIZE = 1024 * 1024
SFTP_READ_AHEAD_CHUNKS = 4
# How long a resolved remote file (path, size, mtime) and an open SFTP handle
# are reused across range requests before stat/open run again.
SFTP_META_TTL_SECONDS = 60.0
SFTP_HANDLE_IDLE_SECONDS = 30.0
# Ampere/ARMv8 has hardware AES, so AES-GCM is much faster than ChaCha20 here.
# The rest of asyncssh's defaults stay in the list as fallbacks.
SSH_ENCRYPTION_ALGS = (
    "aes256-gcm@openssh.com",
    "aes128-gcm@openssh.com",
    "chacha20-poly1305@openssh.com",
    "aes256-ctr",
    "aes192-ctr",
    "aes128-ctr",
)
TOKEN_TTL_SECONDS = 4 * 3600
PREVIEW_TOKEN_TTL_SECONDS = 3600
PREVIEW_IMAGE_TOKEN_TTL_SECONDS = 900
VIDEO_EXTENSIONS = frozenset({".mkv", ".mp4", ".m4v", ".webm", ".avi", ".mov", ".ts", ".m2ts"})
_EXPLICIT_VIDEO_MIMES = {
    ".mkv": "video/x-matroska",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".mov": "video/quicktime",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
}


def guess_video_mime_type(path_or_name: str, fallback: str = "video/mp4") -> str:
    """Return explicit MIME type for common cinema containers (.mp4, .mkv, etc.)."""
    suffix = posixpath.splitext((path_or_name or "").strip().lower())[1]
    if suffix in _EXPLICIT_VIDEO_MIMES:
        return _EXPLICIT_VIDEO_MIMES[suffix]
    guessed = mimetypes.guess_type(path_or_name)[0]
    return guessed or fallback


def jellyfin_auth_headers() -> dict[str, str]:
    """Return Jellyfin MediaBrowser token header (required by reverse proxy & Jellyfin 10.9+)."""
    key = (settings.JELLYFIN_API_KEY or "").strip()
    return {"Authorization": f'MediaBrowser Token="{key}"'} if key else {}


def create_stream_token(payload: dict[str, Any], ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    """Create a 4-hour URL-safe Fernet-encrypted stream token (keeps file_path opaque)."""
    body = {**payload, "kind": "stream", "exp": int(time.time()) + ttl_seconds}
    fernet_tok = encrypt_text(json.dumps(body, separators=(",", ":")))
    return f"f1.{fernet_tok}"


def verify_stream_token(token: str) -> dict[str, Any] | None:
    """Decrypt and verify expiry of a Fernet stream token."""
    try:
        prefix, fernet_tok = token.split(".", 1)
        if prefix != "f1" or not fernet_tok:
            return None
        data = json.loads(decrypt_text(fernet_tok))
        if not isinstance(data, dict):
            return None
        token_kind = data.get("kind")
        if token_kind is not None and token_kind != "stream":
            return None
        return data if int(data.get("exp", 0)) >= int(time.time()) else None
    except Exception:
        return None


def create_preview_token(
    payload: dict[str, Any],
    *,
    vault_exp: int | None = None,
    ttl_seconds: int = PREVIEW_TOKEN_TTL_SECONDS,
    kind: str = "adult-preview",
) -> str:
    """Create a Fernet-encrypted adult preview token bounded to the Vault unlock window."""
    exp = int(time.time()) + max(1, int(ttl_seconds))
    if isinstance(vault_exp, (int, float)) and int(vault_exp) > 0:
        exp = min(exp, int(vault_exp))
    body = {**payload, "kind": kind, "exp": exp}
    fernet_tok = encrypt_text(json.dumps(body, separators=(",", ":")))
    return f"f1.{fernet_tok}"


def verify_preview_token(
    token: str,
    *,
    expected_kind: str = "adult-preview",
) -> dict[str, Any] | None:
    """Decrypt and verify kind + expiry of a Fernet adult preview token."""
    try:
        prefix, fernet_tok = token.split(".", 1)
        if prefix != "f1" or not fernet_tok:
            return None
        data = json.loads(decrypt_text(fernet_tok))
        if not isinstance(data, dict):
            return None
        if data.get("kind") != expected_kind:
            return None
        return data if int(data.get("exp", 0)) >= int(time.time()) else None
    except Exception:
        return None


def parse_range_header(range_header: str | None, total_size: int) -> tuple[int, int]:
    """Parse an HTTP Range header into inclusive (start, end) byte bounds."""
    if total_size <= 0:
        return 0, 0
    if not range_header:
        return 0, total_size - 1
    match = re.match(r"bytes=(\d*)-(\d*)$", range_header.strip())
    if not match or (match.group(1) == "" and match.group(2) == ""):
        raise HTTPException(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            detail="Invalid Range header",
        )
    if match.group(1) == "":
        start = max(0, total_size - int(match.group(2)))
        end = total_size - 1
    else:
        start = int(match.group(1))
        end = min(int(match.group(2)), total_size - 1) if match.group(2) else total_size - 1
    if start >= total_size or start > end:
        raise HTTPException(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            detail="Requested range not satisfiable",
            headers={"Content-Range": f"bytes */{total_size}"},
        )
    return start, end


def build_jellyfin_hls_url(media_id: str, base_url: str | None = None, api_key: str | None = None) -> str:
    """Build Jellyfin 4K video-copy / AAC audio-remux HLS master playlist URL."""
    root = (base_url or settings.JELLYFIN_URL).rstrip("/")
    key_q = f"&api_key={quote(api_key)}" if api_key else ""
    return (
        f"{root}/Videos/{quote(str(media_id))}/master.m3u8"
        f"?VideoCodec=hevc,h264&AllowVideoStreamCopy=true&AudioCodec=aac"
        f"&TranscodingMaxAudioChannels=2&MaxStreamingBitrate=120000000{key_q}"
    )


def build_proxy_hls_url(token: str, media_id: str | None = None) -> str:
    """Build internal Muuvies HLS proxy URL with 4K direct video copy & AAC audio remux."""
    source_q = f"&MediaSourceId={quote(str(media_id))}" if media_id else ""
    return (
        f"/api/stream/hls/{token}/master.m3u8"
        f"?VideoCodec=hevc,h264&AllowVideoStreamCopy=true&AudioCodec=aac"
        f"&TranscodingMaxAudioChannels=2&MaxStreamingBitrate=120000000{source_q}"
    )


def rewrite_m3u8_playlist(content: str, token: str, jf_id: str) -> str:
    """Rewrite any absolute Jellyfin /Videos/{jf_id}/ URIs in an m3u8 playlist through our proxy."""
    proxy_prefix = f"/api/stream/hls/{token}/"
    pattern = re.compile(rf"(?:https?://[^/\s\"']+)?(?:[^\"\s]*)/Videos/{re.escape(str(jf_id))}/")
    return pattern.sub(proxy_prefix, content)


def media_validators(path_key: str, size: int, mtime: int) -> tuple[str, str]:
    """Strong ETag and Last-Modified for a media file, without leaking its path."""
    digest = hashlib.blake2s(f"{path_key}\0{size}\0{mtime}".encode(), digest_size=12).hexdigest()
    return f'"{digest}"', formatdate(float(mtime), usegmt=True)


def effective_range(range_header: str | None, if_range: str | None, etag: str, last_modified: str) -> str | None:
    """Apply If-Range (RFC 9110 13.1.5): a stale validator means send the whole file."""
    if not range_header or not if_range:
        return range_header
    validator = if_range.strip()
    if validator.startswith(('"', "W/")):
        return range_header if validator == etag else None
    return range_header if validator == last_modified else None


def has_media_extension(path_or_name: str) -> bool:
    """Return True if path_or_name ends with a supported video file extension."""
    return posixpath.splitext((path_or_name or "").strip().lower())[1] in VIDEO_EXTENSIONS


async def resolve_jellyfin_id(title: str, fallback_id: str, file_path: str = "") -> tuple[str, bool]:
    if not settings.JELLYFIN_API_KEY or not settings.JELLYFIN_URL:
        return fallback_id, False
    cleaned = re.split(
        r"\b(2160p|1080p|720p|4k|s\d{2}e\d{2}|bluray|remux|web-dl)\b|\(\d{4}\)",
        title.replace(".", " "),
        flags=re.I,
    )[0].strip(" -_.")
    search_term = cleaned or title
    try:
        res = await get_telemetry_client().get(
            f"{settings.JELLYFIN_URL.rstrip('/')}/Items",
            headers=jellyfin_auth_headers(),
            params={
                "SearchTerm": search_term,
                "Recursive": "true",
                "IncludeItemTypes": "Movie,Episode",
                "Fields": "Path,ProductionYear",
                "Limit": 10,
            },
            timeout=2.0,
        )
        if res.status_code == 200:
            items = (res.json() or {}).get("Items") or []
            fp_norm = posixpath.normpath(file_path) if file_path else ""
            fp_base = posixpath.basename(fp_norm) if fp_norm else ""
            if fp_norm:
                for it in items:
                    it_path = posixpath.normpath(str(it.get("Path") or ""))
                    if it.get("Id") and (it_path == fp_norm or (fp_base and posixpath.basename(it_path) == fp_base)):
                        return str(it["Id"]), True
            # No exact file match: only accept a search hit that is the same
            # episode (SxxEyy) or, for films, the same year. Taking the first
            # hit blindly played the wrong episode of a show.
            ep = re.search(r"\bS(\d{1,2})E(\d{1,3})\b", title, flags=re.I)
            year = re.search(r"\b(19\d{2}|20\d{2})\b", title)
            for it in items:
                if not it.get("Id"):
                    continue
                if ep:
                    if (
                        it.get("Type") == "Episode"
                        and it.get("ParentIndexNumber") == int(ep.group(1))
                        and it.get("IndexNumber") == int(ep.group(2))
                    ):
                        return str(it["Id"]), True
                    continue
                if it.get("Type") != "Movie":
                    continue
                if year and it.get("ProductionYear") and int(it["ProductionYear"]) != int(year.group(1)):
                    continue
                return str(it["Id"]), True
    except Exception as exc:
        logger.warning(
            "Jellyfin item lookup failed for %r: %s (%r)",
            search_term,
            type(exc).__name__,
            exc,
        )
    return fallback_id, False


async def resolve_media_item(item_id: str, vault_unlocked: bool, title_hint: str | None = None) -> dict[str, Any]:
    if item_id.startswith("qb:"):
        from backend.app.services.torrent_stream import parse_qb_item_id

        target_hash, file_index = parse_qb_item_id(item_id)
        if not target_hash:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media item not found")
        for t in await qb_client.get_queue(filter_status="all"):
            if str(t.get("hash", "")).lower() == target_hash:
                is_adult = is_adult_torrent(t)
                if is_adult and not vault_unlocked:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Media item not found",
                    )
                display_title = str(t.get("name") or title_hint or target_hash)
                file_path = str(t.get("content_path") or "")
                canonical_id = f"qb:{target_hash}:{file_index}" if file_index is not None else f"qb:{target_hash}"
                if file_index is not None:
                    from backend.app.services.torrent_stream import pick_stream_file_by_index

                    files = await qb_client.get_torrent_files(target_hash)
                    picked = pick_stream_file_by_index(files, file_index)
                    if picked is None:
                        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found")
                    _, entry = picked
                    rel_name = str(entry.get("name") or "")
                    display_title = posixpath.basename(rel_name) or display_title
                    save_path = str(t.get("save_path") or "")
                    if save_path and rel_name:
                        file_path = posixpath.join(save_path, rel_name)
                return {
                    "id": canonical_id,
                    "title": display_title,
                    "is_adult": is_adult,
                    "file_path": file_path,
                }
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media item not found")

    if item_id.startswith("sonarr-ep:"):
        raw_ep_id = item_id.removeprefix("sonarr-ep:").strip()
        if not raw_ep_id.isdigit():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media item not found")
        ep = await sonarr_client.fetch_episode_by_id(int(raw_ep_id))
        ep_file = (ep or {}).get("episodeFile") or {}
        ep_path = str(ep_file.get("path") or "")
        if not ep or not ep.get("hasFile") or not ep_path:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Nothing is downloaded for this episode yet.",
            )
        series_title = str(((ep.get("series") or {}).get("title")) or title_hint or "Episode")
        s_num = int(ep.get("seasonNumber") or 0)
        e_num = int(ep.get("episodeNumber") or 0)
        ep_title = str(ep.get("title") or "").strip()
        full_title = f"{series_title} S{s_num:02d}E{e_num:02d}" + (f" - {ep_title}" if ep_title else "")
        return {
            "id": f"sonarr-ep:{int(raw_ep_id)}",
            "title": full_title,
            "is_adult": False,
            "file_path": ep_path,
        }

    await ensure_library_mirror_schema()
    svc, ext_id = item_id.split(":", 1) if ":" in item_id else (None, item_id)
    async with engine.connect() as conn:
        if svc in ("radarr", "sonarr", "whisparr") and ext_id.isdigit():
            row = (
                await conn.execute(
                    text(
                        "SELECT service, external_id, title, COALESCE(file_path, '') "
                        "FROM library_items WHERE service=:s AND external_id=:e"
                    ),
                    {"s": svc, "e": int(ext_id)},
                )
            ).fetchone()
        elif item_id.isdigit():
            row = (
                await conn.execute(
                    text(
                        "SELECT service, external_id, title, COALESCE(file_path, '') "
                        "FROM library_items WHERE id=:i OR external_id=:i ORDER BY id ASC LIMIT 1"
                    ),
                    {"i": int(item_id)},
                )
            ).fetchone()
        else:
            q_title = (title_hint or (item_id[7:] if item_id.startswith("search:") else item_id)).strip().lower()
            clean_q = re.sub(r"[^a-z0-9]", "", q_title)
            row = (
                await conn.execute(
                    text(
                        "SELECT service, external_id, title, COALESCE(file_path, '') "
                        "FROM library_items WHERE clean_title=:c OR lower(title)=:t LIMIT 1"
                    ),
                    {"c": clean_q, "t": q_title},
                )
            ).fetchone()

    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media item not found")
    is_adult = row[0] == "whisparr"
    if is_adult and not vault_unlocked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media item not found")
    return {
        "id": f"{row[0]}:{row[1]}",
        "title": row[2],
        "is_adult": is_adult,
        "file_path": row[3] or "",
    }


async def resolve_arr_item_file_path(item_id: str, current_path: str) -> str:
    """Resolve and persist missing or directory-only file_path from Radarr/Sonarr/Whisparr."""
    if (current_path or "").strip() and has_media_extension(current_path):
        return current_path
    if ":" not in item_id:
        return current_path
    svc, ext_id = item_id.split(":", 1)
    if not ext_id.isdigit():
        return current_path
    client_map = {
        "radarr": radarr_client,
        "sonarr": sonarr_client,
        "whisparr": whisparr_client,
    }
    client = client_map.get(svc)
    if client is None:
        return current_path
    resolved = await client.fetch_item_file_path(int(ext_id))
    if resolved:
        await update_library_item_file_path(svc, int(ext_id), resolved)
        return resolved
    return current_path


def resolve_local_media_path(raw_path: str) -> Path | None:
    raw = (raw_path or "").strip()
    media_root = (settings.STREAM_MEDIA_ROOT or "").strip()
    if not raw or not media_root or has_control_chars(raw):
        return None
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = Path(media_root) / candidate
    try:
        root_resolved = Path(media_root).resolve()
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root_resolved):
            return None
        if not resolved.is_file() or not has_media_extension(resolved.name):
            return None
        return resolved
    except Exception:
        return None


async def iter_file_range(path: Path, start: int, length: int) -> AsyncIterator[bytes]:
    fh = await asyncio.to_thread(open, path, "rb")
    try:
        if start > 0:
            await asyncio.to_thread(fh.seek, start)
        remaining = length
        while remaining > 0:
            chunk = await asyncio.to_thread(fh.read, min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
    finally:
        await asyncio.to_thread(fh.close)


def _allowed_seedbox_prefixes() -> tuple[str, ...]:
    prefixes = []
    for raw_dir in (
        settings.STREAM_MEDIA_ROOT,
        settings.RADARR_ROOT_FOLDER,
        settings.SONARR_ROOT_FOLDER,
        settings.WHISPARR_ROOT_FOLDER,
    ):
        cleaned = (raw_dir or "").strip()
        if cleaned and cleaned.startswith("/"):
            norm_dir = posixpath.normpath(cleaned)
            if norm_dir != "/":
                prefixes.append(norm_dir)

    seedbox_user = (settings.SEEDBOX_USER or "").strip()
    if (
        seedbox_user
        and not has_control_chars(seedbox_user)
        and "/" not in seedbox_user
        and seedbox_user not in (".", "..")
    ):
        for sub in ("media", "torrents", "downloads", "files"):
            prefixes.append(posixpath.normpath(f"/home/{seedbox_user}/{sub}"))

    return tuple(dict.fromkeys(prefixes))


def _resolve_seedbox_sftp_path(raw_path: str) -> str | None:
    """Validate that a remote POSIX path sits inside allowed seedbox media/download directories."""
    raw = (raw_path or "").strip()
    if not raw or has_control_chars(raw):
        return None

    allowed_dirs = _allowed_seedbox_prefixes()
    if not allowed_dirs:
        return None

    if not raw.startswith("/"):
        media_root = (settings.STREAM_MEDIA_ROOT or "").strip()
        root = posixpath.normpath(media_root) if media_root else allowed_dirs[0]
        candidate = posixpath.join(root, raw)
    else:
        candidate = raw

    if any(seg == ".." or seg.startswith(".") for seg in candidate.split("/") if seg):
        return None

    norm = posixpath.normpath(candidate)
    if any(seg == ".." or seg.startswith(".") for seg in norm.split("/") if seg):
        return None

    for prefix in allowed_dirs:
        if norm == prefix or norm.startswith(f"{prefix}/"):
            return norm
    return None


def _get_ssh_credentials() -> tuple[str | None, str | None]:
    """Locate the read-only seedbox SSH private key and required known_hosts file (fail closed)."""
    for ssh_dir in (Path("/home/appuser/.ssh"), Path.home() / ".ssh"):
        kh_path = ssh_dir / "known_hosts"
        if not kh_path.is_file():
            continue
        try:
            if kh_path.stat().st_size <= 0:
                continue
        except OSError:
            continue
        for key_name in ("id_ed25519", "id_rsa", "id_ecdsa"):
            key_path = ssh_dir / key_name
            if key_path.is_file():
                return str(key_path), str(kh_path)
    return None, None


async def _pick_sftp_video_file(sftp: Any, target_path: str, depth: int = 0) -> tuple[str, int, int]:
    """Resolve a remote video file or pick the largest non-sample video file inside a folder.

    Returns (path, size, mtime).
    """
    attrs = await sftp.stat(target_path)
    if attrs.permissions is not None and stat.S_ISDIR(attrs.permissions):
        best: tuple[int, int, str] | None = None
        mtimes: dict[str, int] = {}
        for entry in await sftp.readdir(target_path):
            name = str(entry.filename or "")
            if name in (".", "..") or name.startswith("."):
                continue
            child_path = posixpath.join(target_path, name)
            child_attrs = entry.attrs
            if child_attrs.permissions is not None and stat.S_ISDIR(child_attrs.permissions):
                if name.lower() == "sample" or depth >= 2:
                    continue
                try:
                    sub_path, sub_size, sub_mtime = await _pick_sftp_video_file(sftp, child_path, depth + 1)
                    mtimes[sub_path] = sub_mtime
                    is_sample = 0 if "sample" in posixpath.basename(sub_path).lower() else 1
                    score = (is_sample, sub_size, sub_path)
                    if best is None or score > best:
                        best = score
                except FileNotFoundError:
                    continue
                continue
            ext = posixpath.splitext(name.lower())[1]
            if ext in VIDEO_EXTENSIONS:
                size = int(child_attrs.size or 0)
                mtimes[child_path] = int(child_attrs.mtime or 0)
                is_sample = 0 if "sample" in name.lower() else 1
                score = (is_sample, size, child_path)
                if best is None or score > best:
                    best = score
        if best is None:
            raise FileNotFoundError(f"No streamable video found inside {target_path}")
        return best[2], best[1], mtimes.get(best[2], 0)
    if attrs.permissions is not None and not stat.S_ISREG(attrs.permissions):
        raise FileNotFoundError(f"Not a regular video file: {target_path}")
    if not has_media_extension(target_path):
        raise FileNotFoundError(f"Unsupported non-video file: {target_path}")
    return target_path, int(attrs.size or 0), int(attrs.mtime or 0)


class _SFTPPool:
    """Bounded async SSH/SFTP pool with idle reaping to respect seedbox SSH limits."""

    def __init__(self, max_sessions: int | None = None, idle_seconds: int | None = None) -> None:
        self._lock = asyncio.Lock()
        self._max_sessions_override = max_sessions
        self._idle_seconds_override = idle_seconds
        self._slots: list[tuple[Any, Any]] = []
        self._next_idx = 0
        self._active_streams = 0
        self._last_used = 0.0
        self._reaper_task: asyncio.Task[None] | None = None

    def _max_sessions(self) -> int:
        raw = (
            self._max_sessions_override
            if self._max_sessions_override is not None
            else settings.SEEDBOX_SFTP_MAX_SESSIONS
        )
        return max(1, int(raw))

    def _idle_seconds(self) -> float:
        raw = (
            self._idle_seconds_override
            if self._idle_seconds_override is not None
            else settings.SEEDBOX_SFTP_IDLE_SECONDS
        )
        return max(0.0, float(raw))

    def touch(self) -> None:
        """Record active streaming activity so the idle reaper keeps the session open."""
        self._last_used = time.monotonic()

    def begin_stream(self) -> None:
        """Mark an active byte-range stream so a paused player isn't reaped."""
        self._active_streams += 1
        self.touch()

    def end_stream(self) -> None:
        """Release an active stream reference and refresh the idle timer."""
        self._active_streams = max(0, self._active_streams - 1)
        self.touch()
        self._ensure_reaper()

    def _ensure_reaper(self) -> None:
        idle = self._idle_seconds()
        if idle <= 0:
            return
        if self._reaper_task is not None and not self._reaper_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._reaper_task = loop.create_task(self._reap_loop())
        except RuntimeError:
            pass

    async def _reap_loop(self) -> None:
        try:
            while True:
                idle = self._idle_seconds()
                if idle <= 0:
                    return
                remaining = (self._last_used + idle) - time.monotonic()
                if remaining > 0:
                    await asyncio.sleep(remaining)
                    continue
                async with self._lock:
                    if not self._slots:
                        return
                    if self._active_streams > 0:
                        self.touch()
                        continue
                    if (time.monotonic() - self._last_used) < idle:
                        continue
                    for conn, sftp in self._slots:
                        self._close_pair(conn, sftp)
                    self._slots.clear()
                    return
        except asyncio.CancelledError:
            return

    async def acquire(self) -> Any:
        key_path, known_hosts = _get_ssh_credentials()
        if (
            asyncssh is None
            or not key_path
            or not known_hosts
            or not (settings.SEEDBOX_HOST or "").strip()
            or not (settings.SEEDBOX_USER or "").strip()
        ):
            return None
        async with self._lock:
            self._slots = [
                (conn, sftp)
                for conn, sftp in self._slots
                if conn is not None and not conn.is_closed() and sftp is not None
            ]
            self.touch()
            if len(self._slots) < self._max_sessions():
                conn = await asyncssh.connect(
                    host=settings.SEEDBOX_HOST,
                    port=settings.SEEDBOX_SSH_PORT,
                    username=settings.SEEDBOX_USER,
                    client_keys=[key_path],
                    known_hosts=known_hosts,
                    connect_timeout=5.0,
                    keepalive_interval=30,
                    encryption_algs=list(SSH_ENCRYPTION_ALGS),
                )
                sftp = await conn.start_sftp_client()
                self._slots.append((conn, sftp))
                self._ensure_reaper()
                return sftp

            idx = self._next_idx % len(self._slots)
            self._next_idx += 1
            self._ensure_reaper()
            return self._slots[idx][1]

    async def invalidate(self, bad_sftp: Any = None) -> None:
        async with self._lock:
            if bad_sftp is None:
                if self._reaper_task is not None and not self._reaper_task.done():
                    self._reaper_task.cancel()
                self._reaper_task = None
                for conn, sftp in self._slots:
                    self._close_pair(conn, sftp)
                self._slots.clear()
                return

            kept = []
            for conn, sftp in self._slots:
                if sftp is bad_sftp:
                    self._close_pair(conn, sftp)
                else:
                    kept.append((conn, sftp))
            self._slots = kept
            if not self._slots and self._reaper_task is not None and not self._reaper_task.done():
                self._reaper_task.cancel()
                self._reaper_task = None

    @staticmethod
    def _close_pair(conn: Any, sftp: Any) -> None:
        if sftp is not None:
            with contextlib.suppress(Exception):
                sftp.exit()
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()


_sftp_pool = _SFTPPool()


def playback_active() -> bool:
    """True while any seedbox byte-range stream is open (including a paused player)."""
    return _sftp_pool._active_streams > 0


async def close_sftp_pool() -> None:
    """Close cached SSH/SFTP streaming session during application shutdown."""
    await _sftp_handles.clear()
    _sftp_meta_cache.clear()
    await _sftp_pool.invalidate()


# remote path asked for -> (cached at, resolved video file, size, mtime)
_sftp_meta_cache: dict[str, tuple[float, str, int, int]] = {}
_SFTP_META_CACHE_MAX = 128


def _sftp_meta_get(remote_path: str) -> tuple[str, int, int] | None:
    hit = _sftp_meta_cache.get(remote_path)
    if hit is None or time.monotonic() - hit[0] >= SFTP_META_TTL_SECONDS:
        return None
    return hit[1], hit[2], hit[3]


def _sftp_meta_put(remote_path: str, file_path: str, size: int, mtime: int) -> None:
    _sftp_meta_cache[remote_path] = (time.monotonic(), file_path, size, mtime)
    if len(_sftp_meta_cache) > _SFTP_META_CACHE_MAX:
        oldest = min(_sftp_meta_cache, key=lambda k: _sftp_meta_cache[k][0])
        _sftp_meta_cache.pop(oldest, None)


class _SFTPHandleCache:
    """Share one open remote file handle across range requests for the same file.

    Every read passes an explicit offset, so concurrent requests (the browser
    often has 2-3 in flight around a seek) can use the same handle safely.
    Handles idle for SFTP_HANDLE_IDLE_SECONDS are closed on the next acquire
    or release. Entries are keyed by (path, size, mtime), so a file replaced
    in place gets a fresh handle, and a handle opened on an older SFTP session
    is never reused.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._entries: dict[tuple[str, int, int], dict[str, Any]] = {}

    async def acquire(self, sftp: Any, key: tuple[str, int, int]) -> Any:
        async with self._lock:
            await self._sweep()
            entry = self._entries.get(key)
            if entry is not None and entry["sftp"] is sftp:
                entry["refs"] += 1
                entry["last"] = time.monotonic()
                return entry["fh"]
            if entry is not None:
                self._entries.pop(key, None)
                await self._close(entry)
            fh = await sftp.open(key[0], "rb")
            self._entries[key] = {"sftp": sftp, "fh": fh, "refs": 1, "last": time.monotonic()}
            return fh

    async def release(self, key: tuple[str, int, int], fh: Any, *, broken: bool = False) -> None:
        async with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry["fh"] is not fh:
                # Already evicted (session replaced or a broken read); closing twice is harmless.
                await self._close({"fh": fh})
                return
            entry["refs"] = max(0, entry["refs"] - 1)
            entry["last"] = time.monotonic()
            if broken:
                self._entries.pop(key, None)
                await self._close(entry)
            await self._sweep()

    async def _sweep(self) -> None:
        now = time.monotonic()
        for key, entry in list(self._entries.items()):
            if entry["refs"] <= 0 and now - entry["last"] >= SFTP_HANDLE_IDLE_SECONDS:
                self._entries.pop(key, None)
                await self._close(entry)

    async def clear(self) -> None:
        async with self._lock:
            entries = list(self._entries.values())
            self._entries.clear()
        for entry in entries:
            await self._close(entry)

    @staticmethod
    async def _close(entry: dict[str, Any]) -> None:
        with contextlib.suppress(Exception):
            await entry["fh"].close()


_sftp_handles = _SFTPHandleCache()


def _as_file_not_found(exc: BaseException) -> bool:
    return asyncssh is not None and isinstance(exc, getattr(asyncssh, "SFTPNoSuchFile", ()))


async def _with_sftp(fn: Any) -> Any:
    """Run `fn(sftp)` on a pooled session, retrying once on a fresh session.

    Returns None when SFTP isn't configured. A missing remote file raises
    FileNotFoundError and does not reset the session.
    """
    _sftp_pool.begin_stream()
    try:
        for attempt in range(2):
            sftp = await _sftp_pool.acquire()
            if sftp is None:
                return None
            try:
                return await fn(sftp)
            except FileNotFoundError:
                raise
            except Exception as exc:
                if _as_file_not_found(exc):
                    raise FileNotFoundError(str(exc)) from exc
                await _sftp_pool.invalidate(sftp)
                if attempt == 1:
                    raise
        return None
    finally:
        _sftp_pool.end_stream()


async def sftp_video_info(raw_path: str) -> tuple[str, int, int] | None:
    """Resolve a seedbox path to its main video file: (path, size, mtime), or None if SFTP is unavailable."""
    remote_path = _resolve_seedbox_sftp_path(raw_path)
    if not remote_path:
        return None
    cached = _sftp_meta_get(remote_path)
    if cached is not None:
        return cached

    async def _stat(sftp: Any) -> tuple[str, int, int]:
        return await _pick_sftp_video_file(sftp, remote_path)

    info: tuple[str, int, int] | None = await _with_sftp(_stat)
    if info is None:
        return None
    if not has_media_extension(info[0]):
        raise FileNotFoundError(f"Unsupported non-video file: {info[0]}")
    _sftp_meta_put(remote_path, *info)
    return info


async def sftp_list_dir(remote_dir: str) -> list[tuple[str, bool, int]] | None:
    """List (name, is_dir, size) inside an allowed seedbox directory, skipping dotfiles."""
    safe_dir = _resolve_seedbox_sftp_path(remote_dir)
    if not safe_dir:
        return None

    async def _list(sftp: Any) -> list[tuple[str, bool, int]]:
        out: list[tuple[str, bool, int]] = []
        for entry in await sftp.readdir(safe_dir):
            name = str(entry.filename or "")
            if not name or name.startswith("."):
                continue
            perms = entry.attrs.permissions
            is_dir = perms is not None and stat.S_ISDIR(perms)
            out.append((name, is_dir, int(entry.attrs.size or 0)))
        return out

    result: list[tuple[str, bool, int]] | None = await _with_sftp(_list)
    return result


async def sftp_read_small_file(remote_path: str, max_bytes: int) -> bytes | None:
    """Read a small file (e.g. a subtitle) from an allowed seedbox directory, refusing anything larger."""
    safe_path = _resolve_seedbox_sftp_path(remote_path)
    if not safe_path:
        return None

    async def _read(sftp: Any) -> bytes:
        attrs = await sftp.stat(safe_path)
        if attrs.permissions is not None and not stat.S_ISREG(attrs.permissions):
            raise FileNotFoundError(f"Not a regular file: {safe_path}")
        if int(attrs.size or 0) > max_bytes:
            raise ValueError(f"File too large: {safe_path}")
        async with sftp.open(safe_path, "rb") as fh:
            data = await fh.read(max_bytes + 1)
        return bytes(data[:max_bytes])

    result: bytes | None = await _with_sftp(_read)
    return result


async def open_sftp_range_stream(
    raw_path: str,
    range_header: str | None,
    if_range: str | None = None,
) -> tuple[int, dict[str, str], str, AsyncIterator[bytes]] | None:
    """Open a pooled SSH/SFTP byte-range stream for a remote seedbox media file.

    The resolved file (path, size, mtime) and its open handle are reused for a
    short while, so a seek costs one SFTP read round trip instead of
    stat + open + read. Responses carry ETag/Last-Modified and honour If-Range.
    """
    remote_path = _resolve_seedbox_sftp_path(raw_path)
    if not remote_path:
        return None

    sftp = None
    fh = None
    file_path = ""
    total_size = 0
    mtime = 0
    _sftp_pool.begin_stream()
    try:
        cached = _sftp_meta_get(remote_path)
        for attempt in range(2):
            sftp = await _sftp_pool.acquire()
            if sftp is None:
                _sftp_pool.end_stream()
                return None
            try:
                if cached is None:
                    file_path, total_size, mtime = await _pick_sftp_video_file(sftp, remote_path)
                else:
                    file_path, total_size, mtime = cached
                if not has_media_extension(file_path):
                    raise FileNotFoundError(f"Unsupported non-video file: {file_path}")
                fh = await _sftp_handles.acquire(sftp, (file_path, total_size, mtime))
                if cached is None:
                    # Absolute TTL: a replaced file (e.g. an *arr upgrade) is re-stat'ed within a minute.
                    _sftp_meta_put(remote_path, file_path, total_size, mtime)
                break
            except FileNotFoundError:
                _sftp_meta_cache.pop(remote_path, None)
                raise
            except Exception:
                # Dead session, or a cached path that no longer opens: re-stat on a fresh session.
                _sftp_meta_cache.pop(remote_path, None)
                cached = None
                await _sftp_pool.invalidate(sftp)
                if attempt == 1:
                    raise

        etag, last_modified = media_validators(file_path, total_size, mtime)
        range_header = effective_range(range_header, if_range, etag, last_modified)
        start, end = parse_range_header(range_header, total_size)
        length = (end - start) + 1
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "ETag": etag,
            "Last-Modified": last_modified,
        }
        if range_header:
            headers["Content-Range"] = f"bytes {start}-{end}/{total_size}"
        mime = guess_video_mime_type(file_path)
    except BaseException:
        if fh is not None:
            await _sftp_handles.release((file_path, total_size, mtime), fh)
        _sftp_pool.end_stream()
        raise
    handle: Any = fh
    handle_key = (file_path, total_size, mtime)

    async def _iter_sftp() -> AsyncIterator[bytes]:
        queue: asyncio.Queue[bytes | BaseException | None] = asyncio.Queue(maxsize=SFTP_READ_AHEAD_CHUNKS)

        async def _read_ahead() -> None:
            # Keeps up to SFTP_READ_AHEAD_CHUNKS reads queued while the HTTP side
            # writes, so the seedbox link never waits on the browser and vice versa.
            try:
                pos = start
                remaining = length
                size = SFTP_FIRST_CHUNK_SIZE
                while remaining > 0:
                    chunk = await handle.read(min(size, remaining), pos)
                    if not chunk:
                        if remaining > 0:
                            logger.warning(
                                "SFTP short read: sent %d/%d bytes (offset=%d, total=%d)",
                                length - remaining,
                                length,
                                start,
                                total_size,
                            )
                        break
                    _sftp_pool.touch()
                    pos += len(chunk)
                    remaining -= len(chunk)
                    await queue.put(chunk)
                    size = SFTP_CHUNK_SIZE
                await queue.put(None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "SFTP read-ahead failed at offset=%d (%d/%d bytes sent): %s",
                    pos,
                    length - remaining,
                    length,
                    exc,
                )
                await queue.put(exc)

        broken = False
        reader = asyncio.create_task(_read_ahead())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, BaseException):
                    raise item
                yield item
        except asyncio.CancelledError:
            raise
        except Exception:
            broken = True
            _sftp_meta_cache.pop(remote_path, None)
            await _sftp_pool.invalidate(sftp)
            raise
        finally:
            reader.cancel()
            with contextlib.suppress(BaseException):
                await reader
            await _sftp_handles.release(handle_key, handle, broken=broken)
            _sftp_pool.end_stream()

    return (206 if range_header else 200), headers, mime, _iter_sftp()
