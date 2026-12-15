from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.config import settings
from backend.app.database import init_db
from backend.app.main import app
from backend.app.services import opensubtitles as osub

HIT = osub.SubtitleHit(
    file_id=777,
    language="en",
    release="Severance.S02E03",
    downloads=5,
    hearing_impaired=False,
    ai_translated=False,
    fps=23.976,
)


@pytest_asyncio.fixture(autouse=True)
async def _db():
    await init_db()


@pytest_asyncio.fixture
async def client(monkeypatch):
    monkeypatch.setattr(settings, "OPENSUBTITLES_API_KEY", "k")
    monkeypatch.setattr(settings, "OPENSUBTITLES_USERNAME", "u")
    monkeypatch.setattr(settings, "OPENSUBTITLES_PASSWORD", "p")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        login = await c.post(
            "/api/auth/login",
            json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        yield c


@pytest.mark.asyncio
async def test_requires_session():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        res = await c.get("/api/subtitles/search", params={"q": "severance"})
    assert res.status_code in (401, 403)


@pytest.mark.asyncio
async def test_search_returns_hits(client):
    with patch("backend.app.routers.opensubtitles.osub.search_subtitles", new=AsyncMock(return_value=[HIT])) as m:
        res = await client.get(
            "/api/subtitles/search",
            params={"tmdb_id": 95396, "season": 2, "episode": 3, "lang": "en"},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["enabled"] is True
    assert body["hits"][0]["file_id"] == 777
    assert body["hits"][0]["url"] == "/api/subtitles/file/777.vtt"
    m.assert_awaited_once()


@pytest.mark.asyncio
async def test_search_disabled_reports_enabled_false(client, monkeypatch):
    monkeypatch.setattr(settings, "OPENSUBTITLES_API_KEY", "")
    res = await client.get("/api/subtitles/search", params={"q": "severance"})
    assert res.status_code == 200
    assert res.json() == {"enabled": False, "hits": []}


@pytest.mark.asyncio
async def test_adult_requests_404_without_upstream_call(client):
    with patch("backend.app.routers.opensubtitles.osub.search_subtitles", new=AsyncMock()) as search:
        r1 = await client.get("/api/subtitles/search", params={"q": "anything", "adult": 1})
        r2 = await client.get("/api/subtitles/search", params={"q": "Some.Title.XXX.2160p"})
        r3 = await client.get("/api/subtitles/file/777.vtt", params={"adult": 1})
    assert (r1.status_code, r2.status_code, r3.status_code) == (404, 404, 404)
    search.assert_not_awaited()


@pytest.mark.asyncio
async def test_file_returns_vtt_and_maps_errors(client):
    with patch("backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(return_value="WEBVTT\n\nx\n")):
        ok = await client.get("/api/subtitles/file/777.vtt")
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("text/vtt")
    assert ok.text.startswith("WEBVTT")
    assert "private" in ok.headers["cache-control"]

    with patch(
        "backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(side_effect=osub.OpenSubtitlesQuota())
    ):
        assert (await client.get("/api/subtitles/file/777.vtt")).status_code == 429
    with patch(
        "backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(side_effect=osub.OpenSubtitlesError())
    ):
        assert (await client.get("/api/subtitles/file/777.vtt")).status_code == 502
    with patch(
        "backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(side_effect=osub.OpenSubtitlesDisabled())
    ):
        assert (await client.get("/api/subtitles/file/777.vtt")).status_code == 404


@pytest.mark.asyncio
async def test_search_quota_and_upstream_error_mapping(client):
    with patch(
        "backend.app.routers.opensubtitles.osub.search_subtitles", new=AsyncMock(side_effect=osub.OpenSubtitlesError())
    ):
        res = await client.get("/api/subtitles/search", params={"q": "severance"})
    assert res.status_code == 502


@pytest.mark.asyncio
async def test_search_needs_some_identifier(client):
    res = await client.get("/api/subtitles/search")
    assert res.status_code == 422
