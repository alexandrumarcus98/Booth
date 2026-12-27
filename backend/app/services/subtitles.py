"""Subtitles for the theater player: files next to the video and embedded text tracks.

Sources, cheapest first, all local to our own storage (nothing goes to third
parties, so adult items are handled the same way):

1. Subtitle files beside the video on the seedbox (`Movie.en.srt`,
   `Subs/2_English.srt`, ...): converted to WebVTT when first requested.
2. Text subtitle tracks inside the video (SRT/ASS/mov_text/WebVTT): ffprobe
   reads only the start of the file to list them; one ffmpeg pass then
   extracts every text track. That pass has to read the whole file, so it is
   fed straight from the SFTP stream (throttled so playback keeps priority)
   and writes cues as it goes: the player can use the part that is done
   while the rest is still extracting. Image subtitles (PGS/VobSub) are skipped.

Results are cached under DATA_DIR/subtitles/<file version>/.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import posixpath
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.app.config import settings
from backend.app.services import streaming

logger = logging.getLogger("muuvies.subtitles")

SUBTITLE_EXTENSIONS = frozenset({".srt", ".vtt", ".ass", ".ssa"})
TEXT_SUBTITLE_CODECS = frozenset({"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"})
SIDECAR_MAX_BYTES = 5 * 1024 * 1024
PROBE_BYTES = 16 * 1024 * 1024
# Extraction reads the whole file; cap it so a playing stream on the same
# SFTP session keeps enough bandwidth (a 4K file needs ~3-6 MB/s).
EXTRACT_MAX_BYTES_PER_SECOND = 16 * 1024 * 1024
CACHE_MAX_ENTRIES = 300
_INDEX_VERSION = 1

_LANGUAGES: dict[str, tuple[str, str]] = {}
for _code2, _code3s, _name in (
    ("en", ("eng",), "English"),
    ("ro", ("rum", "ron"), "Romanian"),
    ("fr", ("fre", "fra"), "French"),
    ("de", ("ger", "deu"), "German"),
    ("es", ("spa",), "Spanish"),
    ("it", ("ita",), "Italian"),
    ("pt", ("por",), "Portuguese"),
    ("nl", ("dut", "nld"), "Dutch"),
    ("pl", ("pol",), "Polish"),
    ("ru", ("rus",), "Russian"),
    ("uk", ("ukr",), "Ukrainian"),
    ("cs", ("cze", "ces"), "Czech"),
    ("sk", ("slo", "slk"), "Slovak"),
    ("hu", ("hun",), "Hungarian"),
    ("el", ("gre", "ell"), "Greek"),
    ("tr", ("tur",), "Turkish"),
    ("bg", ("bul",), "Bulgarian"),
    ("hr", ("hrv",), "Croatian"),
    ("sr", ("srp",), "Serbian"),
    ("sl", ("slv",), "Slovenian"),
    ("sv", ("swe",), "Swedish"),
    ("no", ("nor", "nob"), "Norwegian"),
    ("da", ("dan",), "Danish"),
    ("fi", ("fin",), "Finnish"),
    ("ar", ("ara",), "Arabic"),
    ("he", ("heb",), "Hebrew"),
    ("zh", ("chi", "zho"), "Chinese"),
    ("ja", ("jpn",), "Japanese"),
    ("ko", ("kor",), "Korean"),
    ("hi", ("hin",), "Hindi"),
):
    for _key in (_code2, *_code3s, _name.lower()):
        _LANGUAGES[_key] = (_code2, _name)
# Code pages most likely for legacy (non-UTF-8) subtitle files, by language.
_CP1250_LANGUAGES = frozenset({"ro", "hu", "pl", "cs", "sk", "hr", "sl", "sr"})
_SDH_TOKENS = frozenset({"sdh", "hi", "cc"})


def language_info(token: str | None) -> tuple[str, str] | None:
    """('en', 'English') for 'en', 'eng', 'English', ...; None if unknown."""
    return _LANGUAGES.get((token or "").strip().lower())


@dataclass
class _Job:
    total: int
    fed: int = 0
    task: asyncio.Task[None] | None = None


_jobs: dict[str, _Job] = {}
_extract_lock = asyncio.Lock()


def _cache_root() -> Path:
    return Path(settings.DATA_DIR) / "subtitles"


def _cache_key(file_path: str, size: int, mtime: int) -> str:
    return hashlib.sha256(f"{file_path}\0{size}\0{mtime}".encode()).hexdigest()[:32]


@dataclass
class MediaFile:
    """The resolved video behind a stream token: on the seedbox (SFTP) or under STREAM_MEDIA_ROOT."""

    raw_path: str
    path: str
    size: int
    mtime: int
    local: Path | None = None
    key: str = field(init=False)

    def __post_init__(self) -> None:
        self.key = _cache_key(self.path, self.size, self.mtime)


async def resolve_media_file(raw_path: str) -> MediaFile | None:
    local = streaming.resolve_local_media_path(raw_path)
    if local is not None:
        st = local.stat()
        return MediaFile(raw_path, str(local), st.st_size, int(st.st_mtime), local=local)
    info = await streaming.sftp_video_info(raw_path)
    if info is None:
        return None
    return MediaFile(raw_path, info[0], info[1], info[2])


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _sidecar_attrs(file_name: str, video_stem: str) -> dict[str, Any]:
    stem = posixpath.splitext(file_name)[0]
    rest = stem[len(video_stem) :] if stem.lower().startswith(video_stem.lower()) else stem
    tokens = [t for t in re.split(r"[\s._\-\[\]()]+", rest.lower()) if t]
    lang = next((info for t in tokens if (info := language_info(t))), None)
    sdh = any(t in _SDH_TOKENS for t in tokens)
    forced = "forced" in tokens
    return {
        "language": lang[0] if lang else None,
        "language_name": lang[1] if lang else None,
        "sdh": sdh,
        "forced": forced,
    }


def _local_under_root(path: str) -> Path | None:
    if not settings.STREAM_MEDIA_ROOT:
        return None
    root = Path(settings.STREAM_MEDIA_ROOT).resolve()
    target = Path(path).resolve()
    return target if target.is_relative_to(root) else None


def _local_list_dir(directory: str) -> list[tuple[str, bool, int]]:
    target = _local_under_root(directory)
    if target is None or not target.is_dir():
        return []
    return [
        (p.name, p.is_dir(), p.stat().st_size if p.is_file() else 0)
        for p in target.iterdir()
        if not p.name.startswith(".")
    ]


def _local_read_sidecar(path: str) -> bytes | None:
    src = _local_under_root(path)
    if src is None or not src.is_file() or src.stat().st_size > SIDECAR_MAX_BYTES:
        return None
    return src.read_bytes()


async def _list_dir(media: MediaFile, directory: str) -> list[tuple[str, bool, int]]:
    if media.local is not None:
        return await asyncio.to_thread(_local_list_dir, directory)
    try:
        return await streaming.sftp_list_dir(directory) or []
    except FileNotFoundError:
        return []


async def _discover_sidecars(media: MediaFile) -> list[dict[str, Any]]:
    """Subtitle files that belong to this video.

    In the video's own folder: files whose name starts with the video's name.
    In a `Subs`/`Subtitles` subfolder: everything when the folder holds a single
    video (a movie release), and `Subs/<video name>/` for episode packs.
    """
    video_dir = posixpath.dirname(media.path)
    video_name = posixpath.basename(media.path)
    video_stem = posixpath.splitext(video_name)[0]
    entries = await _list_dir(media, video_dir)
    videos_here = [n for n, is_dir, _ in entries if not is_dir and streaming.has_media_extension(n)]
    found: list[tuple[str, str]] = []  # (remote path, file name)
    for name, is_dir, size in entries:
        ext = posixpath.splitext(name)[1].lower()
        belongs = name.lower().startswith(video_stem.lower()) or len(videos_here) == 1
        if not is_dir and ext in SUBTITLE_EXTENSIONS and size <= SIDECAR_MAX_BYTES and belongs:
            found.append((posixpath.join(video_dir, name), name))
    for name, is_dir, _ in entries:
        if not is_dir or name.lower() not in ("subs", "subtitles", "sub"):
            continue
        subs_dir = posixpath.join(video_dir, name)
        sub_entries = await _list_dir(media, subs_dir)
        for sub_name, sub_is_dir, sub_size in sub_entries:
            ext = posixpath.splitext(sub_name)[1].lower()
            if (
                not sub_is_dir
                and ext in SUBTITLE_EXTENSIONS
                and sub_size <= SIDECAR_MAX_BYTES
                and len(videos_here) == 1
            ):
                found.append((posixpath.join(subs_dir, sub_name), sub_name))
            elif sub_is_dir and sub_name.lower() == video_stem.lower():
                ep_dir = posixpath.join(subs_dir, sub_name)
                for ep_name, ep_is_dir, ep_size in await _list_dir(media, ep_dir):
                    ep_ext = posixpath.splitext(ep_name)[1].lower()
                    if not ep_is_dir and ep_ext in SUBTITLE_EXTENSIONS and ep_size <= SIDECAR_MAX_BYTES:
                        found.append((posixpath.join(ep_dir, ep_name), ep_name))

    tracks: list[dict[str, Any]] = []
    for i, (remote_path, name) in enumerate(sorted(set(found))):
        attrs = _sidecar_attrs(name, video_stem)
        tracks.append(
            {
                "id": f"f{i}",
                "source": "file",
                "src": remote_path,
                "ext": posixpath.splitext(name)[1].lower(),
                "title": None,
                "codec": None,
                **attrs,
            }
        )
    return tracks


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


async def _feed_process(proc: asyncio.subprocess.Process, gen: Any, job: _Job | None = None) -> None:
    """Pipe an async byte iterator into a subprocess's stdin, stopping quietly if it exits early."""
    if proc.stdin is None:
        raise RuntimeError("subprocess has no stdin pipe")
    started = time.monotonic()
    try:
        async for chunk in gen:
            try:
                proc.stdin.write(chunk)
                await proc.stdin.drain()
            except BrokenPipeError, ConnectionResetError:
                break
            if job is not None:
                job.fed += len(chunk)
                # Throttle: never run ahead of EXTRACT_MAX_BYTES_PER_SECOND on average.
                ahead = job.fed / EXTRACT_MAX_BYTES_PER_SECOND - (time.monotonic() - started)
                if ahead > 0:
                    await asyncio.sleep(ahead)
    finally:
        with contextlib.suppress(Exception):
            await gen.aclose()
        with contextlib.suppress(Exception):
            proc.stdin.close()


async def _open_bytes(media: MediaFile, range_header: str | None) -> Any:
    res = await streaming.open_sftp_range_stream(media.raw_path, range_header)
    if res is None:
        raise FileNotFoundError("SFTP unavailable")
    return res[3]


async def _probe_streams(media: MediaFile) -> list[dict[str, Any]]:
    """Subtitle streams declared at the start of the file (ffprobe; reads at most PROBE_BYTES)."""
    if not ffmpeg_available():
        return []
    base = [
        "ffprobe",
        "-v",
        "error",
        "-probesize",
        str(PROBE_BYTES),
        "-analyzeduration",
        "0",
        "-select_streams",
        "s",
        "-show_entries",
        "stream=index,codec_name:stream_tags=language,title:stream_disposition=forced,hearing_impaired",
        "-of",
        "json",
    ]
    if media.local is not None:
        proc = await asyncio.create_subprocess_exec(
            *base, "-i", str(media.local), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    else:
        proc = await asyncio.create_subprocess_exec(
            *base,
            "-i",
            "pipe:0",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        gen = await _open_bytes(media, f"bytes=0-{min(PROBE_BYTES, media.size) - 1}")
        if proc.stdout is None:
            raise RuntimeError("ffprobe has no stdout pipe")
        feeder = asyncio.create_task(_feed_process(proc, gen))
        try:
            out = await asyncio.wait_for(proc.stdout.read(), timeout=30)
            await asyncio.wait_for(proc.wait(), timeout=10)
        finally:
            feeder.cancel()
            with contextlib.suppress(BaseException):
                await feeder
    try:
        return list(json.loads(out or b"{}").get("streams") or [])
    except ValueError:
        return []


def _embedded_tracks(streams: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tracks = []
    for s in streams:
        codec = str(s.get("codec_name") or "").lower()
        if codec not in TEXT_SUBTITLE_CODECS:
            continue
        idx = int(s.get("index", -1))
        if idx < 0:
            continue
        tags = s.get("tags") or {}
        disp = s.get("disposition") or {}
        title = str(tags.get("title") or "").strip() or None
        lang = language_info(str(tags.get("language") or ""))
        title_l = (title or "").lower()
        tracks.append(
            {
                "id": f"e{idx}",
                "source": "embedded",
                "stream_index": idx,
                "codec": codec,
                "title": title,
                "language": lang[0] if lang else None,
                "language_name": lang[1] if lang else None,
                "sdh": bool(disp.get("hearing_impaired")) or "sdh" in title_l,
                "forced": bool(disp.get("forced")) or "forced" in title_l,
            }
        )
    return tracks


def _prune_cache(root: Path) -> None:
    try:
        dirs = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime)
    except OSError:
        return
    for old in dirs[: max(0, len(dirs) - CACHE_MAX_ENTRIES)]:
        shutil.rmtree(old, ignore_errors=True)


async def _load_index(media: MediaFile, *, include_embedded: bool) -> dict[str, Any]:
    cache_dir = _cache_root() / media.key
    index_file = cache_dir / "index.json"
    if index_file.is_file():
        try:
            data = json.loads(index_file.read_text())
            if data.get("version") == _INDEX_VERSION:
                return dict(data)
        except ValueError:
            pass
    tracks = await _discover_sidecars(media)
    embedded: list[dict[str, Any]] = []
    if include_embedded:
        try:
            embedded = _embedded_tracks(await _probe_streams(media))
        except Exception as exc:  # a probe failure must not hide the sidecar files
            logger.warning("Subtitle probe failed: %s (%r)", type(exc).__name__, exc)
    data = {"version": _INDEX_VERSION, "tracks": tracks + embedded, "embedded_probed": include_embedded}
    cache_dir.mkdir(parents=True, exist_ok=True)
    if include_embedded:
        # Only persist a full index; one built for an unfinished download is redone later.
        index_file.write_text(json.dumps(data))
        _prune_cache(_cache_root())
    return data


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def _embedded_paths(cache_dir: Path, stream_index: int) -> tuple[Path, Path]:
    return cache_dir / f"e{stream_index}.vtt", cache_dir / f"e{stream_index}.vtt.part"


async def _extract_embedded(media: MediaFile, stream_indexes: list[int]) -> None:
    """One ffmpeg pass that writes every text track to WebVTT as it reads the file."""
    job = _jobs[media.key]
    cache_dir = _cache_root() / media.key
    try:
        async with _extract_lock:  # one extraction at a time on this small VPS
            args = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
            args += ["-i", str(media.local) if media.local is not None else "pipe:0"]
            for idx in stream_indexes:
                _done, part = _embedded_paths(cache_dir, idx)
                args += ["-map", f"0:{idx}", "-c:s", "webvtt", "-flush_packets", "1", "-f", "webvtt", str(part)]
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.PIPE if media.local is None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            if proc.stderr is None:
                raise RuntimeError("ffmpeg has no stderr pipe")
            stderr_task = asyncio.create_task(proc.stderr.read())
            try:
                if media.local is None:
                    await _feed_process(proc, await _open_bytes(media, None), job)
                else:
                    job.fed = job.total
                rc = await proc.wait()
            except BaseException:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                raise
            err = (await stderr_task).decode("utf-8", "replace")[-500:]
            for idx in stream_indexes:
                done, part = _embedded_paths(cache_dir, idx)
                if rc == 0 and part.exists():
                    part.replace(done)
            if rc != 0:
                (cache_dir / "failed").write_text(err or f"ffmpeg exited with {rc}")
                logger.warning("Subtitle extraction failed (rc=%s): %s", rc, err)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "failed").write_text(f"{type(exc).__name__}: {exc}")
        logger.warning("Subtitle extraction failed: %s (%r)", type(exc).__name__, exc)
    finally:
        _jobs.pop(media.key, None)


def _start_extraction(media: MediaFile, tracks: list[dict[str, Any]]) -> None:
    cache_dir = _cache_root() / media.key
    if media.key in _jobs or (cache_dir / "failed").exists() or not ffmpeg_available():
        return
    pending = [
        int(t["stream_index"])
        for t in tracks
        if t["source"] == "embedded" and not _embedded_paths(cache_dir, int(t["stream_index"]))[0].exists()
    ]
    if not pending:
        return
    job = _Job(total=media.size)
    _jobs[media.key] = job
    job.task = asyncio.get_running_loop().create_task(_extract_embedded(media, pending))


def extraction_active() -> bool:
    """True while a subtitle extraction is running or queued."""
    return bool(_jobs)


async def cancel_extractions() -> None:
    """Stop running extractions (application shutdown)."""
    tasks = [j.task for j in _jobs.values() if j.task is not None]
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(BaseException):
            await task
    _jobs.clear()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _track_label(t: dict[str, Any]) -> str:
    base = t.get("language_name") or t.get("title") or ("Subtitles" if t["source"] == "embedded" else "Subtitle file")
    if t.get("title") and t.get("language_name") and t["title"].lower() not in (t["language_name"].lower(), "sdh"):
        base = f"{t['language_name']} ({t['title']})"
    extras = [x for x, on in (("SDH", t.get("sdh")), ("forced", t.get("forced"))) if on]
    if extras and not any(x.lower() in base.lower() for x in extras):
        base = f"{base} [{', '.join(extras)}]"
    return f"{base} · {'file' if t['source'] == 'file' else 'built-in'}"


async def list_tracks(raw_path: str, *, downloading: bool) -> list[dict[str, Any]]:
    """Tracks for a stream token's file, starting background extraction of embedded ones.

    Returns dicts with id, label, language, source, sdh, forced, status, progress.
    An unfinished torrent only lists sidecar files: its tail is still zeros.
    """
    media = await resolve_media_file(raw_path)
    if media is None:
        return []
    index = await _load_index(media, include_embedded=not downloading)
    tracks: list[dict[str, Any]] = index["tracks"]
    if not downloading:
        _start_extraction(media, tracks)
    cache_dir = _cache_root() / media.key
    job = _jobs.get(media.key)
    failed = (cache_dir / "failed").exists()
    out = []
    for t in tracks:
        status, progress = "ready", None
        if t["source"] == "embedded":
            done, _part = _embedded_paths(cache_dir, int(t["stream_index"]))
            if done.exists():
                status = "ready"
            elif job is not None:
                status = "extracting"
                progress = round(min(1.0, job.fed / job.total) * 100.0, 1) if job.total else None
            elif failed:
                status = "failed"
            else:
                status = "queued"
        out.append(
            {
                "id": t["id"],
                "label": _track_label(t),
                "language": t.get("language"),
                "source": t["source"],
                "sdh": bool(t.get("sdh")),
                "forced": bool(t.get("forced")),
                "status": status,
                "progress": progress,
            }
        )
    return out


def srt_to_vtt(text: str) -> str:
    """Convert SubRip to WebVTT: header, '.' millisecond separator, two-digit hours."""
    body = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")

    def _ts(m: re.Match[str]) -> str:
        return f"{int(m.group(1)):02d}:{m.group(2)}:{m.group(3)}.{m.group(4)}"

    body = re.sub(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})", _ts, body)
    return "WEBVTT\n\n" + body.strip() + "\n"


def _decode_subtitle(raw: bytes, language: str | None) -> str:
    for enc in ("utf-8-sig", "cp1250" if language in _CP1250_LANGUAGES else "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


async def _ass_to_vtt(text: str) -> str:
    if not ffmpeg_available():
        raise FileNotFoundError("ffmpeg is not installed")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "ass",
        "-i",
        "pipe:0",
        "-f",
        "webvtt",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await asyncio.wait_for(proc.communicate(text.encode("utf-8")), timeout=30)
    if proc.returncode != 0:
        raise ValueError("Could not convert the subtitle file")
    return out.decode("utf-8", "replace")


async def read_track(raw_path: str, track_id: str) -> tuple[str, bool] | None:
    """(WebVTT text, complete) for a track; partial text while an embedded track is still extracting."""
    media = await resolve_media_file(raw_path)
    if media is None:
        return None
    cache_dir = _cache_root() / media.key
    index = await _load_index(media, include_embedded=(cache_dir / "index.json").exists())
    track = next((t for t in index["tracks"] if t["id"] == track_id), None)
    if track is None:
        return None
    if track["source"] == "embedded":
        done, part = _embedded_paths(cache_dir, int(track["stream_index"]))
        if done.exists():
            return done.read_text("utf-8", "replace"), True
        if part.exists():
            return part.read_text("utf-8", "replace"), False
        return "WEBVTT\n\n", False

    converted = cache_dir / f"{track_id}.vtt"
    if converted.exists():
        return converted.read_text("utf-8", "replace"), True
    if media.local is not None:
        local_raw = await asyncio.to_thread(_local_read_sidecar, track["src"])
        if local_raw is None:
            return None
        raw = local_raw
    else:
        raw = await streaming.sftp_read_small_file(track["src"], SIDECAR_MAX_BYTES) or b""
    text = _decode_subtitle(raw, track.get("language"))
    if track["ext"] == ".vtt":
        vtt = text.lstrip("﻿") if text.lstrip("﻿").startswith("WEBVTT") else srt_to_vtt(text)
    elif track["ext"] == ".srt":
        vtt = srt_to_vtt(text)
    else:
        vtt = await _ass_to_vtt(text)
    cache_dir.mkdir(parents=True, exist_ok=True)
    converted.write_text(vtt, "utf-8")
    return vtt, True
