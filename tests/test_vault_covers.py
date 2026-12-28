"""Adult Vault covers: frames taken from finished adult downloads, served only while unlocked."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import asyncssh
import httpx
import pytest

from backend.app.config import settings
from backend.app.security import create_session_token
from backend.app.services import streaming, subtitles
from backend.app.services import vault_covers as vc

JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 9000
H1, H2, H3 = "a" * 40, "b" * 40, "c" * 40
HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path / "data"))


def _torrent(h: str = H1, **extra) -> dict:
    return {
        "hash": h,
        "name": f"Studio.Title.{h[0]}",
        "category": "adult",
        "progress": 1.0,
        "content_path": f"/downloads/{h[0]}.mkv",
        **extra,
    }


@pytest.fixture
def job(monkeypatch):
    """The background job with a fake queue and a fake frame grabber."""

    state = SimpleNamespace(ok=True, torrents=[_torrent()], grabbed=[], result=JPEG)

    async def queue(filter_status="all", force_refresh=False):
        return state.ok, state.torrents

    async def resolve(raw_path):
        return subtitles.MediaFile(raw_path, raw_path, 1000, 1)

    async def grab(media, side_by_side=False):
        state.grabbed.append(media.raw_path)
        if isinstance(state.result, Exception):
            raise state.result
        return state.result

    monkeypatch.setattr(vc.qb_client, "get_queue_with_status", queue)
    monkeypatch.setattr(vc.subtitles, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(vc.subtitles, "resolve_media_file", resolve)
    monkeypatch.setattr(vc, "extract_frame", grab)
    return state


def _files() -> list[Path]:
    root = Path(settings.DATA_DIR) / "covers"
    return sorted(root.iterdir()) if root.is_dir() else []


# --- Storage ---------------------------------------------------------------


def test_saved_cover_is_private_and_its_name_reveals_nothing():
    vc.save_cover(H1, JPEG)
    [saved] = _files()
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert stat.S_IMODE(saved.parent.stat().st_mode) == 0o700
    assert H1 not in saved.name
    assert vc.read_cover(H1) == JPEG
    assert vc.read_cover(H2) is None


# --- Background job --------------------------------------------------------


async def test_job_saves_a_cover_once(job):
    await vc.run_cover_step()
    await vc.run_cover_step()
    assert vc.read_cover(H1) == JPEG
    assert len(job.grabbed) == 1


async def test_job_ignores_non_adult_and_unfinished_torrents(job):
    job.torrents = [_torrent(H1, category="movies", name="Dune.2021.1080p"), _torrent(H2, progress=0.6)]
    await vc.run_cover_step()
    assert job.grabbed == []


async def test_job_makes_at_most_five_covers_per_run(job):
    job.torrents = [_torrent(c * 40) for c in "0123456"]
    await vc.run_cover_step()
    assert len(job.grabbed) == 5


@pytest.mark.parametrize("busy", ["playback", "subtitles"])
async def test_job_waits_while_the_seedbox_link_is_in_use(job, monkeypatch, busy):
    if busy == "playback":
        monkeypatch.setattr(streaming._sftp_pool, "_active_streams", 1)
    else:
        monkeypatch.setitem(subtitles._jobs, "k", subtitles._Job(total=1))
    await vc.run_cover_step()
    assert job.grabbed == []


async def test_failed_file_is_retried_after_a_day_then_weekly(job):
    job.result = None
    await vc.run_cover_step()
    await vc.run_cover_step()
    assert len(job.grabbed) == 1

    def age(days: float) -> None:
        [marker] = _files()
        then = time.time() - days * 86400
        os.utime(marker, (then, then))

    age(1.1)
    await vc.run_cover_step()
    assert len(job.grabbed) == 2
    age(1.1)
    await vc.run_cover_step()
    assert len(job.grabbed) == 2
    age(7.1)
    job.result = JPEG
    await vc.run_cover_step()
    assert vc.read_cover(H1) == JPEG
    assert len(_files()) == 1


async def test_unreachable_seedbox_stops_the_run_without_blaming_the_files(job, monkeypatch):
    calls = []

    async def resolve(raw_path):
        calls.append(raw_path)
        raise ConnectionError("seedbox down")

    monkeypatch.setattr(vc.subtitles, "resolve_media_file", resolve)
    job.torrents = [_torrent(H1), _torrent(H2)]
    await vc.run_cover_step()
    assert len(calls) == 1
    assert _files() == []


@pytest.mark.parametrize("error", [FileNotFoundError("gone"), asyncssh.SFTPPermissionDenied("denied")])
async def test_one_bad_file_does_not_stop_the_others(job, monkeypatch, error):
    async def resolve(raw_path):
        if raw_path == "/downloads/a.mkv":
            raise error
        return subtitles.MediaFile(raw_path, raw_path, 1000, 1)

    monkeypatch.setattr(vc.subtitles, "resolve_media_file", resolve)
    job.torrents = [_torrent(H1), _torrent(H2)]
    await vc.run_cover_step()
    assert vc.read_cover(H2) == JPEG


async def test_cover_is_deleted_only_after_a_successful_queue_read(job):
    vc.save_cover(H1, JPEG)
    vc.save_cover(H2, JPEG)
    job.ok, job.torrents = False, []
    await vc.run_cover_step()
    job.ok, job.torrents = True, []
    await vc.run_cover_step()
    assert vc.read_cover(H1) and vc.read_cover(H2)

    job.torrents = [_torrent(H1)]
    await vc.run_cover_step()
    assert vc.read_cover(H1) == JPEG
    assert vc.read_cover(H2) is None


async def test_job_stops_at_the_storage_limit(job, monkeypatch):
    monkeypatch.setattr(vc, "MAX_TOTAL_BYTES", len(JPEG))
    job.torrents = [_torrent(H1), _torrent(H2), _torrent(H3)]
    await vc.run_cover_step()
    assert len(job.grabbed) == 1


async def test_logs_never_contain_names_or_hashes(job, caplog):
    caplog.set_level("DEBUG")
    job.torrents = [_torrent(H1), _torrent(H2)]
    job.result = RuntimeError("/downloads/a.mkv exploded")
    await vc.run_cover_step()
    assert len(job.grabbed) == 2
    ours = " ".join(r.getMessage() for r in caplog.records if r.name == "muuvies.vault_covers")
    assert ours
    assert not re.search(r"Studio|downloads|a{40}|b{40}", ours)


# --- One-file range server -------------------------------------------------


@pytest.fixture
def remote_file(monkeypatch):
    """Serve bytes through the real range parsing, as the SFTP stream does."""
    data = bytes(range(256)) * 40
    closed: list[bool] = []

    async def open_stream(raw_path, range_header, if_range=None):
        start, end = streaming.parse_range_header(range_header, len(data))

        async def body():
            try:
                for pos in range(start, end + 1, 1000):
                    yield data[pos : min(pos + 1000, end + 1)]
            finally:
                closed.append(True)

        headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1)}
        if range_header:
            headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
        return (206 if range_header else 200), headers, "video/x-matroska", body()

    monkeypatch.setattr(streaming, "open_sftp_range_stream", open_stream)
    return data, closed


async def test_range_server_serves_one_secret_path_on_loopback_then_closes(remote_file):
    data, closed = remote_file
    async with vc.OneFileServer("/downloads/a.mkv") as url, httpx.AsyncClient() as client:
        assert url.startswith("http://127.0.0.1:")
        full = await client.get(url)
        assert (full.status_code, full.content) == (200, data)
        part = await client.get(url, headers={"Range": "bytes=100-2199"})
        assert (part.status_code, part.content) == (206, data[100:2200])
        assert part.headers["content-range"] == f"bytes 100-2199/{len(data)}"
        base = url.rsplit("/", 1)[0]
        for wrong in (f"{base}/", f"{base}/wrong", f"{url}x"):
            assert (await client.get(wrong)).status_code == 404
        assert (await client.post(url)).status_code == 404
    assert len(closed) == 2
    async with httpx.AsyncClient() as client:
        with pytest.raises(httpx.ConnectError):
            await client.get(url)


async def test_range_server_releases_the_stream_when_closed_mid_transfer(monkeypatch):
    closed = asyncio.Event()

    async def open_stream(raw_path, range_header, if_range=None):
        async def body():
            try:
                yield b"x"
                await asyncio.Event().wait()
            finally:
                closed.set()

        return 200, {"Content-Length": "10"}, "video/mp4", body()

    monkeypatch.setattr(streaming, "open_sftp_range_stream", open_stream)
    async with vc.OneFileServer("/x.mp4") as url:
        host, port = url.split("/")[2].split(":")
        _reader, writer = await asyncio.open_connection(host, int(port))
        writer.write(f"GET /{url.rsplit('/', 1)[1]} HTTP/1.1\r\n\r\n".encode())
        await _reader.readuntil(b"\r\n\r\nx")
    await asyncio.wait_for(closed.wait(), 2)
    writer.close()


# --- Frame extraction ------------------------------------------------------


@pytest.fixture
def fake_tools(monkeypatch):
    """Replace ffprobe/ffmpeg with canned output and record the commands."""

    probe = b'{"streams":[{"width":3840,"height":1920}],"format":{"duration":"1000"}}'
    tools = SimpleNamespace(probe=probe, frames=[JPEG], calls=[])

    async def run(args, stdin=b""):
        tools.calls.append(args)
        if args[0] == "ffprobe":
            return tools.probe
        return tools.frames[min(len([c for c in tools.calls if c[0] == "ffmpeg"]), len(tools.frames)) - 1]

    monkeypatch.setattr(vc, "_run_tool", run)
    return tools


def _media(tmp_path) -> subtitles.MediaFile:
    return subtitles.MediaFile("v.mkv", str(tmp_path / "v.mkv"), 10, 1, local=tmp_path / "v.mkv")


def _option(cmd: list[str], name: str) -> str:
    return cmd[cmd.index(name) + 1]


async def test_blank_frame_moves_on_to_a_later_scene(tmp_path, fake_tools):
    blank = b"\xff\xd8\xff" + b"\x00" * 900
    fake_tools.frames = [blank, JPEG]
    assert await vc.extract_frame(_media(tmp_path)) == JPEG
    assert [_option(c, "-ss") for c in fake_tools.calls if c[0] == "ffmpeg"] == ["100.0", "250.0"]


async def test_dark_video_keeps_its_most_detailed_frame(tmp_path, fake_tools):
    frames = [b"\xff\xd8\xff" + b"\x00" * n for n in (900, 1500, 700)]
    fake_tools.frames = frames
    assert await vc.extract_frame(_media(tmp_path)) == frames[1]


async def test_output_that_is_not_an_image_is_rejected(tmp_path, fake_tools):
    fake_tools.frames = [b"<html>" * 2000]
    assert await vc.extract_frame(_media(tmp_path)) is None


@pytest.mark.parametrize(("side_by_side", "cropped"), [(True, True), (False, False)])
async def test_vr_video_uses_one_eye(tmp_path, fake_tools, side_by_side, cropped):
    await vc.extract_frame(_media(tmp_path), side_by_side=side_by_side)
    ffmpeg = next(c for c in fake_tools.calls if c[0] == "ffmpeg")
    assert ("crop=iw/2" in _option(ffmpeg, "-vf")) is cropped


async def test_slow_tool_is_killed(monkeypatch, tmp_path):
    pid_file = tmp_path / "pid"
    task = asyncio.create_task(vc._run_tool(["sh", "-c", f"echo $$ > {pid_file}; exec sleep 30"]))
    while not (pid_file.exists() and pid_file.read_text().strip()):  # noqa: ASYNC110
        await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


async def test_extraction_gives_up_after_the_timeout(tmp_path, monkeypatch):
    async def stuck(args):
        await asyncio.Event().wait()

    monkeypatch.setattr(vc, "_run_tool", stuck)
    monkeypatch.setattr(vc, "EXTRACT_TIMEOUT_SECONDS", 0.05)
    assert await asyncio.wait_for(vc.extract_frame(_media(tmp_path)), 2) is None


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg is not installed")
@pytest.mark.parametrize("name", ["v.mkv", "v.mp4"])
async def test_real_frame_from_a_remote_file(tmp_path, monkeypatch, name):
    """MP4 keeps its index at the end here, so this only works if seeking works."""
    video = tmp_path / name
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=20:r=5",
        "-c:v", "libx264", "-g", "10", str(video),
    )  # fmt: skip
    assert await proc.wait() == 0
    size = video.stat().st_size

    async def open_stream(raw_path, range_header, if_range=None):
        start, end = streaming.parse_range_header(range_header, size)
        headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1)}
        if range_header:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        body = streaming.iter_file_range(video, start, end - start + 1)
        return (206 if range_header else 200), headers, "video/mp4", body

    monkeypatch.setattr(streaming, "open_sftp_range_stream", open_stream)
    data = await vc.extract_frame(subtitles.MediaFile(str(video), str(video), size, 1))
    assert data is not None
    assert data[:3] == b"\xff\xd8\xff"
    assert 2000 < len(data) < 200_000


# --- Photos from the torrent, used only when no frame can be made ----------


def _photo(name: str, size: int = 300_000, progress: float = 1.0) -> dict:
    return {"name": f"Root/{name}", "size": size, "progress": progress}


@pytest.fixture
def photos(job, monkeypatch):
    """A torrent whose video gives no frame, plus the photo files qBittorrent lists for it."""
    job.result = None
    job.torrents = [_torrent(H1, save_path="/downloads", content_path="/downloads/Root")]
    state = SimpleNamespace(files=[], read=[], content={}, listed=0)

    async def listing(torrent_hash):
        state.listed += 1
        return state.files

    async def read(path, max_bytes):
        state.read.append(path)
        found = state.content.get(path, JPEG)
        if isinstance(found, Exception):
            raise found
        return found

    async def shrink(data):
        return data if data.startswith(b"\xff\xd8\xff") else None

    monkeypatch.setattr(vc.qb_client, "get_torrent_files", listing)
    monkeypatch.setattr(vc.streaming, "sftp_read_small_file", read)
    monkeypatch.setattr(vc, "shrink_photo", shrink)
    return state


async def test_photo_is_not_looked_at_when_the_frame_works(job, photos):
    job.result = JPEG
    photos.files = [_photo("cover.jpg")]
    await vc.run_cover_step()
    assert vc.read_cover(H1) == JPEG
    assert photos.listed == 0


@pytest.mark.parametrize("failure", [None, RuntimeError("bad video")])
async def test_photo_is_used_when_the_frame_fails(job, photos, failure):
    job.result = failure
    photos.files = [_photo("video.mp4", 10**9), _photo("a.jpg")]
    await vc.run_cover_step()
    assert vc.read_cover(H1) == JPEG
    assert photos.read == ["/downloads/Root/a.jpg"]
    assert len(_files()) == 1


async def test_photo_is_used_when_the_torrent_has_no_video(job, photos, monkeypatch):
    async def resolve(raw_path):
        raise FileNotFoundError("no video")

    monkeypatch.setattr(vc.subtitles, "resolve_media_file", resolve)
    photos.files = [_photo("a.jpg")]
    await vc.run_cover_step()
    assert vc.read_cover(H1) == JPEG


async def test_covers_are_tried_first_and_contact_sheets_last(photos):
    names = ["contact.jpg", "02.jpg", "Screens/01.jpg", "10.png", "Folder-Cover.JPG"]
    photos.files = [_photo(n) for n in names]
    photos.content = {f"/downloads/Root/{n}": b"not an image" for n in names}
    await vc.run_cover_step()
    assert [p.removeprefix("/downloads/Root/") for p in photos.read] == ["Folder-Cover.JPG", "02.jpg", "10.png"]
    assert vc.read_cover(H1) is None


async def test_unsuitable_files_are_never_read(photos):
    photos.files = [
        _photo("icon.jpg", 5_000),
        _photo("huge.jpg", 50_000_000),
        _photo("partial.jpg", progress=0.5),
        _photo("page.html"),
        _photo("../../secret.jpg"),
    ]
    await vc.run_cover_step()
    assert photos.read == []


@pytest.mark.parametrize("error", [FileNotFoundError("gone"), asyncssh.SFTPPermissionDenied("denied")])
async def test_unreadable_photo_moves_on_to_the_next(photos, error):
    photos.files = [_photo("a.jpg"), _photo("b.jpg")]
    photos.content = {"/downloads/Root/a.jpg": error}
    await vc.run_cover_step()
    assert vc.read_cover(H1) == JPEG


async def test_lost_seedbox_during_the_photo_step_does_not_blame_the_file(photos):
    photos.files = [_photo("a.jpg")]
    photos.content = {"/downloads/Root/a.jpg": ConnectionError("seedbox down")}
    await vc.run_cover_step()
    assert _files() == []


async def test_photo_step_logs_no_names(photos, caplog):
    caplog.set_level("DEBUG")
    photos.files = [_photo("Studio-Title-cover.jpg")]
    photos.content = {"/downloads/Root/Studio-Title-cover.jpg": FileNotFoundError("Studio-Title-cover.jpg")}
    await vc.run_cover_step()
    ours = " ".join(r.getMessage() for r in caplog.records if r.name == "muuvies.vault_covers")
    assert ours
    assert not re.search(r"Studio|downloads|Root|a{40}", ours)


@pytest.mark.parametrize(
    ("width", "height", "ok"),
    [(1200, 1800, True), (6000, 4000, True), (200, 300, False), (2400, 300, False), (20000, 20000, False)],
)
async def test_photo_must_have_a_sensible_shape(fake_tools, width, height, ok):
    fake_tools.probe = b'{"streams":[{"width":%d,"height":%d}]}' % (width, height)
    assert (await vc.shrink_photo(JPEG) is not None) is ok
    assert len([c for c in fake_tools.calls if c[0] == "ffmpeg"]) == int(ok)


async def test_file_that_only_claims_to_be_a_photo_never_reaches_the_tools(fake_tools):
    assert await vc.shrink_photo(b"#EXTM3U\nhttp://example.com/x\n" * 20) is None
    assert fake_tools.calls == []


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg is not installed")
@pytest.mark.parametrize("ext", ["jpg", "png", "webp"])
async def test_real_photo_is_shrunk_to_a_small_jpeg(tmp_path, ext):
    photo = tmp_path / f"p.{ext}"
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1600x2400", "-frames:v", "1",
        str(photo),
    )  # fmt: skip
    assert await proc.wait() == 0
    data = await vc.shrink_photo(photo.read_bytes())
    assert data is not None
    small = tmp_path / "small.jpg"
    small.write_bytes(data)
    probe = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height", "-of", "csv=p=0", str(small),
        stdout=asyncio.subprocess.PIPE,
    )  # fmt: skip
    out, _ = await probe.communicate()
    assert out.decode().strip() == "mjpeg,720,1080"


# --- HTTP ------------------------------------------------------------------


def _session(unlocked: bool) -> str:
    exp = int(time.time()) + 600 if unlocked else 0
    return create_session_token("u1", role="user", vault_unlocked=unlocked, vault_exp=exp)


@pytest.fixture
async def client(monkeypatch):
    from backend.app.main import app
    from backend.app.routers import library as library_router
    from backend.app.security import get_current_session

    async def queue(filter_status="all", force_refresh=False):
        return True, [_torrent(H1), _torrent(H2)]

    monkeypatch.setattr(library_router.qb_client, "get_queue_with_status", queue)

    def as_user(unlocked: bool) -> None:
        c.cookies.set(settings.COOKIE_NAME, _session(unlocked))
        exp = int(time.time()) + 600 if unlocked else 0
        app.dependency_overrides[get_current_session] = lambda: {
            "sub": "u1",
            "role": "user",
            "vault_unlocked": unlocked,
            "vault_exp": exp,
        }

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        c.as_user = as_user  # type: ignore[attr-defined]
        yield c
    app.dependency_overrides.pop(get_current_session, None)


async def test_cover_needs_a_session_and_an_unlocked_vault(client):
    vc.save_cover(H1, JPEG)
    url = f"/api/vault/x/cover/qb:{H1}"
    assert (await client.get(url)).status_code == 404
    client.as_user(False)
    assert (await client.get(url)).status_code == 404
    client.as_user(True)
    res = await client.get(url)
    assert (res.status_code, res.content) == (200, JPEG)
    assert res.headers["content-type"] == "image/jpeg"
    assert res.headers["cache-control"] == "no-store, private"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize("bad", ["qb:abc", f"qb:{'A' * 40}", f"qb:{H1}0", f"qb:{H1}%0A", "whisparr:1", f"qb:{H2}"])
async def test_unknown_cover_ids_are_404(client, bad):
    vc.save_cover(H1, JPEG)
    client.as_user(True)
    assert (await client.get(f"/api/vault/x/cover/{bad}")).status_code == 404


async def test_library_lists_covers_only_while_unlocked(client):
    vc.save_cover(H1, JPEG)
    client.as_user(True)
    adult = {i["id"]: i["poster_url"] for i in (await client.get("/api/library")).json()["adult"]}
    assert adult[f"qb:{H1}"] == f"/api/vault/x/cover/qb:{H1}"
    assert adult[f"qb:{H2}"] is None
    client.as_user(False)
    locked = await client.get("/api/library")
    assert locked.status_code == 200
    assert "/api/vault" not in locked.text
    assert H1 not in locked.text
