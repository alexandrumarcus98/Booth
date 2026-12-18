from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.config import settings
from backend.app.database import init_db
from backend.app.main import app
from backend.app.services import opensubtitles as osub
from backend.app.services import subtitle_store as store

RESOLVE = "backend.app.routers.opensubtitles.resolve_media_item"
FILE = "/movies/Shrek.2.2004.1080p.BluRay.x264-GRP/Shrek.2.2004.1080p.BluRay.x264-GRP.mkv"
SRT = "1\n00:00:01,000 --> 00:00:02,000\nHello\n"


def _hit(fid: int, release: str, fps: float | None = 23.976) -> osub.SubtitleHit:
    return osub.SubtitleHit(
        file_id=fid,
        language="en",
        release=release,
        downloads=1,
        hearing_impaired=False,
        ai_translated=False,
        fps=fps,
    )


def _item(*, adult: bool = False, path: str = FILE) -> AsyncMock:
    return AsyncMock(return_value={"id": "radarr:7", "title": "Shrek 2", "is_adult": adult, "file_path": path})


@pytest_asyncio.fixture(autouse=True)
async def _db(tmp_path, monkeypatch):
    await init_db()
    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path))
    store.reset_schema_flag()
    osub.reset_state()


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(settings, "OPENSUBTITLES_API_KEY", "k")
    monkeypatch.setattr(settings, "OPENSUBTITLES_USERNAME", "u")
    monkeypatch.setattr(settings, "OPENSUBTITLES_PASSWORD", "p")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        login = await c.post(
            "/api/auth/login",
            json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        yield c


def test_match_percent_prefers_same_release():
    name = "Shrek.2.2004.1080p.BluRay.x264-GRP.mkv"
    same = store.match_percent(name, "Shrek.2.2004.1080p.BluRay.x264-GRP")
    other = store.match_percent(name, "Shrek 2 2004 720p WEB-DL AAC-OTHER")
    assert same == 100
    assert other < same
    assert store.match_percent("", "anything") == 0


@pytest.mark.asyncio
async def test_search_ranks_by_release_match_and_marks_saved(client):
    hits = [_hit(1, "Shrek 2 2004 720p WEB-DL"), _hit(2, "Shrek.2.2004.1080p.BluRay.x264-GRP", 25.0)]
    await store.save("radarr:7", 3, "en", "old", None, SRT)
    with (
        patch(RESOLVE, _item()),
        patch("backend.app.routers.opensubtitles.osub.search_subtitles", AsyncMock(return_value=hits)),
    ):
        res = await client.get("/api/subtitles/library/radarr:7", params={"lang": "en"})
    assert res.status_code == 200
    data = res.json()
    assert data["file_name"].endswith("GRP.mkv")
    assert [h["file_id"] for h in data["hits"]] == [2, 1]
    assert data["hits"][0]["match"] == 100 and data["hits"][0]["fps"] == 25.0
    assert data["hits"][0]["token"] and data["hits"][0]["srt_url"] is None
    assert [s["file_id"] for s in data["saved"]] == [3]
    assert data["saved"][0]["saved"] is True and data["saved"][0]["srt_url"].endswith("/file/3.srt")


@pytest.mark.asyncio
async def test_save_downloads_once_then_serves_from_disk(client):
    dl = AsyncMock(return_value=SRT)
    body = {"file_id": 2, "token": osub.sign_file(2), "language": "en", "release": "Rel", "fps": 25.0}
    with patch(RESOLVE, _item()), patch("backend.app.routers.opensubtitles.osub.download_srt", dl):
        first = await client.post("/api/subtitles/library/radarr:7/save", json=body)
        second = await client.post("/api/subtitles/library/radarr:7/save", json=body)
        srt = await client.get("/api/subtitles/library/radarr:7/file/2.srt")
        vtt = await client.get("/api/subtitles/library/radarr:7/file/2.vtt")
        other = await client.get("/api/subtitles/library/radarr:7/file/99.srt")
    assert first.status_code == 200 and second.status_code == 200
    assert dl.await_count == 1  # the second save came from disk
    assert srt.status_code == 200 and srt.text == SRT
    assert "attachment" in srt.headers["content-disposition"]
    assert vtt.status_code == 200 and vtt.text.startswith("WEBVTT")
    assert other.status_code == 404
    assert (store.store_dir() / "2.srt").is_file()


@pytest.mark.asyncio
async def test_refuses_adult_bad_id_and_bad_token(client):
    body = {"file_id": 2, "token": osub.sign_file(2)}
    with patch(RESOLVE, _item(adult=True)):
        assert (await client.get("/api/subtitles/library/radarr:7")).status_code == 404
        assert (await client.post("/api/subtitles/library/radarr:7/save", json=body)).status_code == 404
    with patch(RESOLVE, _item()):
        assert (await client.get("/api/subtitles/library/qb:abc")).status_code == 404
        assert (await client.get("/api/subtitles/library/whisparr:1")).status_code == 404
        bad = await client.post("/api/subtitles/library/radarr:7/save", json={"file_id": 2, "token": "1.bad"})
        assert bad.status_code == 404


@pytest.mark.asyncio
async def test_non_admin_daily_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "SUBTITLE_USER_DAILY_LIMIT", 1)
    monkeypatch.setattr("backend.app.routers.opensubtitles._is_admin", lambda _s: False)
    monkeypatch.setattr("backend.app.routers.opensubtitles._user_downloads", {})
    dl = AsyncMock(return_value=SRT)
    with patch(RESOLVE, _item()), patch("backend.app.routers.opensubtitles.osub.download_srt", dl):
        ok = await client.post(
            "/api/subtitles/library/radarr:7/save", json={"file_id": 10, "token": osub.sign_file(10)}
        )
        limited = await client.post(
            "/api/subtitles/library/radarr:7/save", json={"file_id": 11, "token": osub.sign_file(11)}
        )
    assert ok.status_code == 200
    assert limited.status_code == 429
    assert dl.await_count == 1
