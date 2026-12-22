from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.config import settings
from backend.app.database import init_db
from backend.app.main import app
from backend.app.services import queue_safety
from backend.app.services.file_safety import assess_files, looks_like_media, torrent_files

GB = 1024**3


def _bstr(s: str) -> bytes:
    raw = s.encode()
    return str(len(raw)).encode() + b":" + raw


def _single_file_torrent(name: str, length: int) -> bytes:
    return (
        b"d4:infod6:lengthi" + str(length).encode() + b"e4:name" + _bstr(name) + b"12:piece lengthi16384e6:pieces0:ee"
    )


def _multi_file_torrent(name: str, files: list[tuple[list[str], int]]) -> bytes:
    body = b"l"
    for parts, size in files:
        body += b"d6:lengthi" + str(size).encode() + b"e4:pathl" + b"".join(_bstr(p) for p in parts) + b"ee"
    body += b"e"
    return b"d4:infod5:files" + body + b"4:name" + _bstr(name) + b"12:piece lengthi16384e6:pieces0:ee"


def test_fake_episode_that_is_only_an_exe_is_blocking():
    name = "Show Name S02E08 1080p WEB H264-GRP"
    verdict = assess_files(name, "shows", [(f"{name}/{name}.exe", int(1.45 * GB))])
    assert verdict is not None and verdict.blocking
    assert ".exe" in verdict.reason and name not in verdict.reason


def test_program_disguised_as_video_is_blocking_even_with_a_video():
    files = [("Movie.2024.1080p/movie.mkv", 2 * GB), ("Movie.2024.1080p/movie.mkv.exe", 900_000)]
    verdict = assess_files("Movie.2024.1080p.WEB-DL", "Movies", files)
    assert verdict is not None and verdict.blocking and "disguised" in verdict.reason


def test_program_next_to_video_is_a_warning_and_rarbg_marker_is_ignored():
    files = [("R/video.mp4", 6 * GB), ("R/setup_codec.exe", 5_000)]
    verdict = assess_files("Some.Release.2160p.MP4", "adult", files)
    assert verdict is not None and not verdict.blocking

    marker = [("R/video.mp4", 6 * GB), ("R/RARBG_DO_NOT_MIRROR.exe", 99), ("R/RARBG.txt", 30)]
    assert assess_files("Some.Release.2160p.MP4", "adult", marker) is None


def test_games_and_clean_releases_are_not_flagged():
    game = [("Game/bin64/Game.exe", 200_000_000), ("Game/data.pak", 50 * GB)]
    assert assess_files("Game.Deluxe.Edition-GRP", "Games", game) is None
    assert assess_files("Game.Deluxe.Edition-GRP", "", game) is None  # name doesn't look like video
    clean = [("Show S01E01 1080p/ep.mkv", 3 * GB), ("Show S01E01 1080p/ep.nfo", 4_000)]
    assert assess_files("Show S01E01 1080p", "shows", clean) is None
    assert looks_like_media("Anything", "TV Shows") and not looks_like_media("Tool v2", "")


def test_torrent_files_reads_single_and_multi_file_torrents():
    assert torrent_files(_single_file_torrent("ep.exe", 1234)) == [("ep.exe", 1234)]
    multi = _multi_file_torrent("Rel", [(["video.mkv"], 5 * GB), (["extras", "x.exe"], 10)])
    assert torrent_files(multi) == [("Rel/video.mkv", 5 * GB), ("Rel/extras/x.exe", 10)]
    assert torrent_files(b"not bencode") is None
    assert torrent_files(b"d4:infoi1ee") is None


@pytest_asyncio.fixture
async def _db():
    await init_db()


@pytest.mark.asyncio
async def test_quick_grab_refuses_a_torrent_that_is_only_a_program(monkeypatch, _db):
    from backend.app.services import qbittorrent as qb_mod

    name = "Show Name S02E08 1080p WEB H264-GRP"
    payload = _multi_file_torrent(name, [([f"{name}.exe"], int(1.45 * GB))])
    monkeypatch.setattr(qb_mod.qb_client, "_resolve_torrent_payload", AsyncMock(return_value=(None, payload, None)))
    post = AsyncMock()
    monkeypatch.setattr(qb_mod, "get_search_client", lambda: type("C", (), {"post": post})())

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        res = await client.post(
            "/api/grab/quick",
            json={
                "title": name,
                "category": "TV Shows",
                "indexer": "Mock",
                "download_url": "http://seedbox-tunnel:9696/prowlarr/1/download?apikey=x",
                "size": 1,
            },
        )
    assert res.status_code == 422
    assert "Likely a fake release" in res.json()["detail"]
    post.assert_not_called()  # never reached qBittorrent


@pytest.mark.asyncio
async def test_queue_marks_unsafe_torrents_and_caches_file_lists(monkeypatch, _db):
    from backend.app.routers import queue as queue_router

    queue_safety.clear_cache()
    torrents = [
        {"hash": "a" * 40, "name": "Show S02E08 1080p WEB", "category": "shows", "size": GB, "state": "stoppedUP"},
        {"hash": "b" * 40, "name": "Show S02E09 1080p WEB", "category": "shows", "size": GB, "state": "uploading"},
        {"hash": "c" * 40, "name": "New S01E01 1080p", "category": "shows", "size": 0, "state": "metaDL"},
    ]
    files = {
        "a" * 40: [{"name": "Show S02E08.exe", "size": GB}],
        "b" * 40: [{"name": "Show S02E09.mkv", "size": GB}],
    }
    get_files = AsyncMock(side_effect=lambda h: files.get(h, []))
    monkeypatch.setattr(queue_router.qb_client, "get_queue", AsyncMock(return_value=torrents))
    monkeypatch.setattr(queue_safety.qb_client, "get_torrent_files", get_files)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        first = await client.get("/api/queue")
        second = await client.get("/api/queue")

    rows = {r["hash"]: r for r in first.json()}
    assert "Likely a fake release" in rows["a" * 40]["file_warning"]
    assert rows["b" * 40]["file_warning"] is None
    assert rows["c" * 40]["file_warning"] is None
    assert second.json() == first.json()
    # Only the two torrents with metadata were looked up, and only once each.
    assert sorted(c.args[0] for c in get_files.await_args_list) == ["a" * 40, "b" * 40]
    queue_safety.clear_cache()
