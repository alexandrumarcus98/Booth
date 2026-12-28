"""Adult Vault covers: one saved video frame for each finished adult torrent.

A background job reads a few seconds of video from the seedbox, saves one small JPEG under
DATA_DIR/covers, and the Vault-only route in routers/vault_covers.py serves it. When a video
gives no frame, a photo from the same torrent is used instead. Nothing is looked up online,
and file names and logs never contain titles or torrent hashes.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import posixpath
import re
import secrets
import time
from collections.abc import AsyncIterator, Collection
from pathlib import Path
from typing import Any

import asyncssh

from backend.app.config import settings
from backend.app.services import streaming, subtitles
from backend.app.services.adult_preview import sniff_image_mime
from backend.app.services.qbittorrent import qb_client
from backend.app.services.search_scoring import _RES_VR_RE
from backend.app.services.vault_rules import is_adult_torrent

logger = logging.getLogger("muuvies.vault_covers")

MAX_COVERS_PER_RUN = 5
MAX_COVER_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 200 * 1024 * 1024
EXTRACT_TIMEOUT_SECONDS = 45.0
_FRAME_POSITIONS = (0.10, 0.25, 0.40)
# A 720px JPEG below this size is close to a single flat colour (fade, black intro).
_DETAILED_FRAME_BYTES = 4000
_RETRY_SECONDS = (86400, 7 * 86400)

_MAX_PHOTOS_TRIED = 3
# Smaller files are icons and banners.
_MIN_PHOTO_BYTES = 20 * 1024
_MAX_PHOTO_BYTES = 8 * 1024 * 1024
_MIN_PHOTO_SIDE = 300
_MAX_PHOTO_PIXELS = 50_000_000
_PHOTO_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
_PHOTO_FORMATS = {"image/jpeg": "jpeg_pipe", "image/png": "png_pipe", "image/webp": "webp_pipe"}
_COVER_WORDS_RE = re.compile(r"cover|poster|front", re.IGNORECASE)
_POOR_COVER_WORDS_RE = re.compile(r"contact|sheet|thumb|screen|preview|banner|logo", re.IGNORECASE)

_HASH_RE = re.compile(r"[0-9a-f]{40}")
# If the container runs out of memory, the kernel should stop the video tool and not the app.
_TOOL_WRAPPER = 'echo 1000 2>/dev/null >/proc/self/oom_score_adj; exec nice -n 10 "$@"'


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def _covers_dir() -> Path:
    return Path(settings.DATA_DIR) / "covers"


def _opaque_name(torrent_hash: str) -> str:
    return hmac.new(settings.get_fernet_key(), f"vault-cover:{torrent_hash}".encode(), hashlib.sha256).hexdigest()


def _cover_path(torrent_hash: str) -> Path:
    return _covers_dir() / f"{_opaque_name(torrent_hash)}.jpg"


def _failure_path(torrent_hash: str) -> Path:
    return _covers_dir() / f"{_opaque_name(torrent_hash)}.failed"


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    tmp.replace(path)


def read_cover(torrent_hash: str) -> bytes | None:
    try:
        return _cover_path(torrent_hash).read_bytes()
    except OSError:
        return None


def save_cover(torrent_hash: str, data: bytes) -> None:
    _write_private(_cover_path(torrent_hash), data)
    _failure_path(torrent_hash).unlink(missing_ok=True)


def _record_failure(torrent_hash: str) -> None:
    marker = _failure_path(torrent_hash)
    try:
        count = int(marker.read_text())
    except OSError, ValueError:
        count = 0
    _write_private(marker, str(count + 1).encode())


def _is_due(torrent_hash: str) -> bool:
    """True when there is no cover yet and no recent failure."""
    if _cover_path(torrent_hash).exists():
        return False
    marker = _failure_path(torrent_hash)
    try:
        failed_at = marker.stat().st_mtime
        count = int(marker.read_text())
    except OSError, ValueError:
        return True
    wait = _RETRY_SECONDS[min(max(count, 1), len(_RETRY_SECONDS)) - 1]
    return time.time() - failed_at >= wait


def _prune(keep_hashes: Collection[str]) -> int:
    """Delete files of torrents that are gone; return the bytes still in use."""
    keep = {_opaque_name(h) for h in keep_hashes}
    total = 0
    with contextlib.suppress(FileNotFoundError):
        for path in _covers_dir().iterdir():
            if path.stem not in keep or path.suffix == ".tmp":
                path.unlink(missing_ok=True)
            else:
                total += path.stat().st_size
    return total


def attach_vault_covers(overview: dict[str, Any], vault_unlocked: bool) -> dict[str, Any]:
    """Point adult torrents that have a saved cover at the Vault-only cover route."""
    if not vault_unlocked:
        return overview
    try:
        saved = set(os.listdir(_covers_dir()))
    except OSError:
        return overview
    for item in overview.get("adult") or []:
        item_id = str(item.get("id") or "")
        torrent_hash = item_id.removeprefix("qb:")
        if item.get("poster_url") or item_id == torrent_hash or not _HASH_RE.fullmatch(torrent_hash):
            continue
        if _cover_path(torrent_hash).name in saved:
            item["poster_url"] = f"/api/vault/x/cover/{item_id}"
    return overview


# ---------------------------------------------------------------------------
# Reading the video
# ---------------------------------------------------------------------------


class OneFileServer:
    """Loopback HTTP server that lets ffmpeg seek in one seedbox file.

    ffmpeg can't seek in a pipe, and the app's own stream route needs an unlocked Vault for
    adult files. This serves a single file on 127.0.0.1 at a random port and path, over the
    app's existing SFTP session, only while the ``async with`` block runs.
    """

    def __init__(self, raw_path: str) -> None:
        self._raw_path = raw_path
        self._target = f"/{secrets.token_urlsafe(32)}"
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[Any]] = set()

    async def __aenter__(self) -> str:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0, limit=8192)
        port = self._server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}{self._target}"

    async def __aexit__(self, *_exc: object) -> None:
        if self._server is None:
            return
        self._server.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        try:
            await self._respond(reader, writer)
        except ConnectionError, asyncio.IncompleteReadError, asyncio.LimitOverrunError:
            pass  # ffmpeg closes the connection each time it seeks
        except Exception as exc:
            logger.debug("Cover range request failed: %s", type(exc).__name__)
        finally:
            writer.close()

    async def _respond(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
        method, _, rest = head[0].partition(" ")
        if method != "GET" or not hmac.compare_digest(rest.split(" ")[0].encode("latin-1"), self._target.encode()):
            writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return
        wanted = next((h.split(":", 1)[1].strip() for h in head[1:] if h.lower().startswith("range:")), None)
        opened = await streaming.open_sftp_range_stream(self._raw_path, wanted)
        if opened is None:
            raise ConnectionError("seedbox is unavailable")
        status, headers, mime, body = opened
        await self._send(writer, status, {**headers, "Content-Type": mime, "Connection": "close"}, body)

    @staticmethod
    async def _send(
        writer: asyncio.StreamWriter, status: int, headers: dict[str, str], body: AsyncIterator[bytes]
    ) -> None:
        async with contextlib.aclosing(body) as chunks:  # type: ignore[type-var]
            # Start the body first: its cleanup (which frees the SFTP handle) only runs once started.
            first = await anext(chunks, b"")
            lines = [f"HTTP/1.1 {status} OK", *(f"{k}: {v}" for k, v in headers.items())]
            writer.write("\r\n".join(lines).encode("latin-1") + b"\r\n\r\n" + first)
            await writer.drain()
            async for chunk in chunks:
                writer.write(chunk)
                await writer.drain()


async def _run_tool(args: list[str], stdin: bytes = b"") -> bytes:
    """Run ffprobe/ffmpeg and return stdout. The process never outlives this call."""
    proc = await asyncio.create_subprocess_exec(
        "sh",
        "-c",
        _TOOL_WRAPPER,
        "sh",
        *args,
        stdin=asyncio.subprocess.PIPE if stdin else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await proc.communicate(stdin or None)
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    return out


async def _grab_frame(source: list[str], seconds: float, crop: str) -> bytes:
    # Keyframes only: decoding every frame of an 8K video needs about three times the memory.
    decode = ["-threads", "1", "-skip_frame", "nokey", "-noaccurate_seek"]
    encode = [
        "-frames:v",
        "1",
        "-an",
        "-sn",
        "-dn",
        "-fps_mode",
        "passthrough",
        "-filter_threads",
        "1",
        "-threads",
        "1",
    ]
    jpeg = ["-pix_fmt", "yuvj420p", "-q:v", "5", "-f", "mjpeg", "pipe:1"]
    seek = ["-ss", str(round(seconds, 1))]
    scale = ["-vf", f"{crop}scale=720:-2"]
    data = await _run_tool(["ffmpeg", "-nostdin", "-v", "error", *decode, *seek, *source, *encode, *scale, *jpeg])
    return data if len(data) <= MAX_COVER_BYTES and sniff_image_mime(data) == "image/jpeg" else b""


async def _best_frame(source: list[str], side_by_side: bool, best: list[bytes]) -> None:
    options = "-v error -threads 1 -select_streams v:0 -show_entries stream=width,height:format=duration -of json"
    probe = json.loads(await _run_tool(["ffprobe", *options.split(), *source]) or b"{}")
    stream = (probe.get("streams") or [{}])[0]
    duration = float((probe.get("format") or {}).get("duration") or 0)
    # Side-by-side VR holds two copies of the scene; keep the left eye.
    wide = int(stream.get("width") or 0) >= 1.9 * int(stream.get("height") or 1)
    crop = "crop=iw/2:ih:0:0," if side_by_side and wide else ""
    for position in _FRAME_POSITIONS:
        data = await _grab_frame(source, duration * position, crop)
        if len(data) > len(best[0]):
            best[0] = data
        if len(best[0]) >= _DETAILED_FRAME_BYTES or not duration:
            return


async def extract_frame(media: subtitles.MediaFile, side_by_side: bool = False) -> bytes | None:
    """Return one JPEG frame of a video, skipping near-blank scenes, or None if that fails."""
    best = [b""]
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(EXTRACT_TIMEOUT_SECONDS):
            if media.local is not None:
                await _best_frame(["-protocol_whitelist", "file", "-i", str(media.local)], side_by_side, best)
            else:
                async with OneFileServer(media.raw_path) as url:
                    await _best_frame(["-protocol_whitelist", "http,tcp", "-i", url], side_by_side, best)
    return best[0] or None


# ---------------------------------------------------------------------------
# Photos from the torrent (backup)
# ---------------------------------------------------------------------------


async def shrink_photo(data: bytes) -> bytes | None:
    """Return a photo as a small JPEG, or None if it isn't a normal photo."""
    image_format = _PHOTO_FORMATS.get(sniff_image_mime(data) or "")
    if image_format is None:
        return None
    source = ["-protocol_whitelist", "pipe", "-f", image_format, "-i", "pipe:0"]
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(EXTRACT_TIMEOUT_SECONDS):
            options = "-v error -threads 1 -select_streams v:0 -show_entries stream=width,height -of json"
            probe = json.loads(await _run_tool(["ffprobe", *options.split(), *source], data) or b"{}")
            stream = (probe.get("streams") or [{}])[0]
            short, long = sorted((int(stream.get("width") or 0), int(stream.get("height") or 0)))
            # Check the size before decoding: a small file can hold a huge image.
            if short < _MIN_PHOTO_SIDE or long > 3 * short or short * long > _MAX_PHOTO_PIXELS:
                return None
            encode = "-frames:v 1 -vf scale=720:-2 -threads 1 -pix_fmt yuvj420p -q:v 5 -f mjpeg pipe:1"
            small = await _run_tool(["ffmpeg", "-v", "error", "-threads", "1", *source, *encode.split()], data)
            if len(small) <= MAX_COVER_BYTES and sniff_image_mime(small) == "image/jpeg":
                return small
    return None


def _photo_paths(torrent: Any, files: list[dict[str, Any]]) -> list[str]:
    """Seedbox paths of the photos most likely to be a cover, best first."""
    save_path = str(torrent.get("save_path") or "")
    ranked: list[tuple[int, str]] = []
    for entry in files:
        name = str(entry.get("name") or "")
        if not name.lower().endswith(_PHOTO_EXTENSIONS) or {"", ".."} & set(name.split("/")):
            continue
        if not _MIN_PHOTO_BYTES <= int(entry.get("size") or 0) <= _MAX_PHOTO_BYTES:
            continue
        if float(entry.get("progress") or 0) < 1:
            continue
        inside = name.partition("/")[2] or name  # the top folder is the release name
        rank = 2 if _POOR_COVER_WORDS_RE.search(inside) else 0 if _COVER_WORDS_RE.search(inside) else 1
        ranked.append((rank, name))
    return [posixpath.join(save_path, name) for _, name in sorted(ranked)] if save_path else []


async def _photo_from_torrent(torrent_hash: str, torrent: Any) -> bytes | None:
    paths = _photo_paths(torrent, await qb_client.get_torrent_files(torrent_hash))
    for path in paths[:_MAX_PHOTOS_TRIED]:
        try:
            data = await streaming.sftp_read_small_file(path, _MAX_PHOTO_BYTES)
        except FileNotFoundError, asyncssh.SFTPPermissionDenied:
            continue
        if data and (small := await shrink_photo(data)):
            return small
    return None


# ---------------------------------------------------------------------------
# Background job
# ---------------------------------------------------------------------------


async def _make_cover(torrent_hash: str, torrent: Any) -> bool:
    """Make and save one cover. Raises only when the seedbox itself can't be reached."""
    try:
        media = await subtitles.resolve_media_file(str(torrent.get("content_path") or ""))
    except FileNotFoundError, asyncssh.SFTPPermissionDenied:
        media = None  # this file's problem; anything else means the seedbox is unreachable
    data: bytes | None = None
    if media is not None:
        try:
            data = await extract_frame(media, side_by_side=bool(_RES_VR_RE.search(str(torrent.get("name") or ""))))
        except Exception as exc:
            logger.info("Vault cover extraction failed: %s", type(exc).__name__)
    if data is None:
        data = await _photo_from_torrent(torrent_hash, torrent)
    if data is None:
        await asyncio.to_thread(_record_failure, torrent_hash)
        return False
    await asyncio.to_thread(save_cover, torrent_hash, data)
    return True


async def run_cover_step() -> None:
    """Make up to MAX_COVERS_PER_RUN missing covers, one at a time, while nobody is watching."""
    if not subtitles.ffmpeg_available():
        return
    ok, torrents = await qb_client.get_queue_with_status(filter_status="all")
    if not ok or not torrents:
        return  # an unreadable or empty queue must never delete covers
    adult = {
        torrent_hash: t
        for t in torrents
        if is_adult_torrent(t) and _HASH_RE.fullmatch(torrent_hash := str(t.get("hash") or "").lower())
    }
    used = await asyncio.to_thread(_prune, adult.keys())
    tried = made = 0
    for torrent_hash, torrent in adult.items():
        if tried >= MAX_COVERS_PER_RUN or used >= MAX_TOTAL_BYTES:
            break
        if float(torrent.get("progress") or 0) < 0.999 or not await asyncio.to_thread(_is_due, torrent_hash):
            continue
        # All seedbox reads share one SSH session, so playback and subtitles go first.
        if streaming.playback_active() or subtitles.extraction_active():
            break
        tried += 1
        try:
            if await _make_cover(torrent_hash, torrent):
                made += 1
                used += (await asyncio.to_thread(_cover_path(torrent_hash).stat)).st_size
        except Exception as exc:
            logger.info("Vault covers paused until the next run: %s", type(exc).__name__)
            break
    if tried:
        logger.info("Vault covers: %d made, %d failed", made, tried - made)


async def run_cover_loop(interval_seconds: int = 300) -> None:
    from backend.app.services.loop_supervisor import supervise_loop

    await supervise_loop("vault_covers", run_cover_step, interval_seconds=interval_seconds, initial_delay_seconds=120.0)
