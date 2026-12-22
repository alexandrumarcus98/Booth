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


RESOLVE = "backend.app.routers.opensubtitles.resolve_media_item"


def _item(title: str = "Severance S02E03 1080p WEB-DL", *, adult: bool = False) -> AsyncMock:
    return AsyncMock(return_value={"id": "sonarr:5", "title": title, "is_adult": adult, "file_path": ""})


def _tok(file_id: int = 777) -> str:
    return osub.sign_file(file_id)


@pytest.mark.asyncio
async def test_search_returns_signed_hits(client):
    with (
        patch(RESOLVE, new=_item()),
        patch("backend.app.routers.opensubtitles.osub.search_subtitles", new=AsyncMock(return_value=[HIT])) as m,
    ):
        res = await client.get(
            "/api/subtitles/search",
            params={"item_id": "sonarr:5", "q": "Severance", "season": 2, "episode": 3, "lang": "en"},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["enabled"] is True
    assert body["hits"][0]["file_id"] == 777
    url = body["hits"][0]["url"]
    assert url.startswith("/api/subtitles/file/777.vtt?t=")
    assert osub.verify_file(777, url.split("?t=")[1])
    m.assert_awaited_once()


@pytest.mark.asyncio
async def test_search_disabled_reports_enabled_false(client, monkeypatch):
    monkeypatch.setattr(settings, "OPENSUBTITLES_API_KEY", "")
    with patch(RESOLVE, new=_item()):
        res = await client.get("/api/subtitles/search", params={"item_id": "sonarr:5", "q": "Severance"})
    assert res.status_code == 200
    assert res.json() == {"enabled": False, "hits": []}


@pytest.mark.asyncio
async def test_adult_items_404_without_upstream_call(client):
    """Adult, unknown, swapped-title and marker items all 404 with no upstream call."""
    from fastapi import HTTPException

    with patch("backend.app.routers.opensubtitles.osub.search_subtitles", new=AsyncMock()) as search:
        with patch(RESOLVE, new=_item("Studio Scene 2160p", adult=True)):
            adult = await client.get("/api/subtitles/search", params={"item_id": "whisparr:9", "q": "Studio Scene"})
        with patch(RESOLVE, new=AsyncMock(side_effect=HTTPException(status_code=404, detail="Media item not found"))):
            missing = await client.get("/api/subtitles/search", params={"item_id": "whisparr:9", "q": "x"})
        with patch(RESOLVE, new=_item("Severance S02E03")):
            swapped = await client.get("/api/subtitles/search", params={"item_id": "sonarr:5", "q": "Some Other Title"})
        with patch(RESOLVE, new=_item("Some.Title.XXX.2160p")):
            marker = await client.get("/api/subtitles/search", params={"item_id": "qb:abc", "q": "Some Title XXX"})
    assert (adult.status_code, missing.status_code, swapped.status_code, marker.status_code) == (404, 404, 404, 404)
    search.assert_not_awaited()


@pytest.mark.asyncio
async def test_file_needs_valid_signed_token(client):
    with patch("backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(return_value="WEBVTT\n")) as dl:
        none = await client.get("/api/subtitles/file/777.vtt")
        forged = await client.get("/api/subtitles/file/777.vtt", params={"t": "9999999999.deadbeef"})
        other = await client.get("/api/subtitles/file/778.vtt", params={"t": _tok(777)})
        expired = await client.get("/api/subtitles/file/777.vtt", params={"t": osub.sign_file(777, now=1.0)})
    assert (none.status_code, forged.status_code, other.status_code, expired.status_code) == (404, 404, 404, 404)
    dl.assert_not_awaited()


@pytest.mark.asyncio
async def test_file_returns_vtt_and_maps_errors(client):
    params = {"t": _tok()}
    with patch("backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(return_value="WEBVTT\n\nx\n")):
        ok = await client.get("/api/subtitles/file/777.vtt", params=params)
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("text/vtt")
    assert ok.text.startswith("WEBVTT")
    assert "private" in ok.headers["cache-control"]

    with patch(
        "backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(side_effect=osub.OpenSubtitlesQuota())
    ):
        assert (await client.get("/api/subtitles/file/777.vtt", params=params)).status_code == 429
    with patch(
        "backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(side_effect=osub.OpenSubtitlesError())
    ):
        assert (await client.get("/api/subtitles/file/777.vtt", params=params)).status_code == 502
    with patch(
        "backend.app.routers.opensubtitles.osub.download_vtt", new=AsyncMock(side_effect=osub.OpenSubtitlesDisabled())
    ):
        assert (await client.get("/api/subtitles/file/777.vtt", params=params)).status_code == 404


@pytest.mark.asyncio
async def test_search_upstream_error_mapping(client):
    with (
        patch(RESOLVE, new=_item()),
        patch(
            "backend.app.routers.opensubtitles.osub.search_subtitles",
            new=AsyncMock(side_effect=osub.OpenSubtitlesError()),
        ),
    ):
        res = await client.get("/api/subtitles/search", params={"item_id": "sonarr:5", "q": "Severance"})
    assert res.status_code == 502


@pytest.mark.asyncio
async def test_search_needs_item_and_query(client):
    assert (await client.get("/api/subtitles/search")).status_code == 422
    assert (await client.get("/api/subtitles/search", params={"q": "severance"})).status_code == 422


TMDB_PREVIEW = "backend.app.routers.opensubtitles.lookup_media_preview"
SEARCH = "backend.app.routers.opensubtitles.osub.search_subtitles"


@pytest.mark.asyncio
async def test_search_prefix_uses_tmdb_verified_movie(client):
    preview = AsyncMock(return_value={"title": "Scary Movie", "tmdb_id": 4247, "media_type": "movie"})
    with patch(TMDB_PREVIEW, new=preview), patch(SEARCH, new=AsyncMock(return_value=[HIT])) as m:
        res = await client.get(
            "/api/subtitles/search", params={"item_id": "search:Scary Movie", "q": "Scary Movie", "year": 2000}
        )
    assert res.status_code == 200
    assert res.json()["hits"][0]["file_id"] == 777
    assert m.await_args.kwargs["tmdb_id"] == 4247


@pytest.mark.asyncio
async def test_search_prefix_refuses_unresolved_adult_and_mismatched_titles(client):
    with patch(SEARCH, new=AsyncMock(return_value=[HIT])) as m:
        with patch(TMDB_PREVIEW, new=AsyncMock(return_value=None)):
            res = await client.get("/api/subtitles/search", params={"item_id": "search:Nope", "q": "Nope"})
            assert res.status_code == 404
        with patch(TMDB_PREVIEW, new=AsyncMock(return_value={"title": "Frozen", "tmdb_id": 1, "media_type": "movie"})):
            res = await client.get(
                "/api/subtitles/search", params={"item_id": "search:Scary Movie", "q": "Scary Movie"}
            )
            assert res.status_code == 404
        with patch(TMDB_PREVIEW, new=AsyncMock()) as preview:
            res = await client.get("/api/subtitles/search", params={"item_id": "search:xxx porn", "q": "xxx porn"})
            assert res.status_code == 404
            preview.assert_not_awaited()
    m.assert_not_awaited()


@pytest.mark.asyncio
async def test_srt_route_needs_token_and_serves_attachment(client):
    with patch("backend.app.routers.opensubtitles.osub.download_srt", new=AsyncMock(return_value="1\n")) as dl:
        forged = await client.get("/api/subtitles/file/777.srt", params={"t": "9999999999.deadbeef"})
        ok = await client.get("/api/subtitles/file/777.srt", params={"t": _tok()})
    assert forged.status_code == 404
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("application/x-subrip")
    assert "attachment" in ok.headers["content-disposition"]
    dl.assert_awaited_once()
