import logging

import httpx
import pytest
import respx

from backend.app.config import settings
from backend.app.services import opensubtitles as osub

BASE = "https://api.opensubtitles.com/api/v1"
SECRET_KEY = "key-should-never-be-logged"  # noqa: S105


@pytest.fixture(autouse=True)
def _configured(monkeypatch):
    monkeypatch.setattr(settings, "OPENSUBTITLES_API_KEY", SECRET_KEY)
    monkeypatch.setattr(settings, "OPENSUBTITLES_USERNAME", "user")
    monkeypatch.setattr(settings, "OPENSUBTITLES_PASSWORD", "pass")
    osub.reset_state()
    yield
    osub.reset_state()


def _search_payload():
    return {
        "data": [
            {
                "attributes": {
                    "language": "en",
                    "release": "Severance.S02E03.1080p.WEB-DL",
                    "download_count": 120,
                    "hearing_impaired": False,
                    "ai_translated": False,
                    "fps": 23.976,
                    "files": [{"file_id": 777}],
                }
            },
            {"attributes": {"language": "fr", "release": "x", "files": []}},
        ]
    }


@pytest.mark.asyncio
@respx.mock
async def test_search_builds_sorted_params_and_parses_hits():
    route = respx.get(f"{BASE}/subtitles").mock(return_value=httpx.Response(200, json=_search_payload()))
    hits = await osub.search_subtitles(tmdb_id=95396, query=None, season=2, episode=3, languages="en")
    assert [h.file_id for h in hits] == [777]  # hit without a file is dropped
    assert hits[0].language == "en" and hits[0].downloads == 120 and hits[0].fps == 23.976
    req = route.calls.last.request
    assert req.headers["Api-Key"] == SECRET_KEY
    assert req.headers["User-Agent"]
    q = dict(req.url.params)
    assert q["tmdb_id"] == "95396" and q["season_number"] == "2" and q["episode_number"] == "3"
    assert q["languages"] == "en"
    assert list(req.url.params.keys()) == sorted(req.url.params.keys())


@pytest.mark.asyncio
@respx.mock
async def test_search_is_cached():
    route = respx.get(f"{BASE}/subtitles").mock(return_value=httpx.Response(200, json=_search_payload()))
    for _ in range(2):
        await osub.search_subtitles(tmdb_id=1, query=None, season=None, episode=None, languages="en")
    assert route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_unconfigured_raises_without_http(monkeypatch):
    monkeypatch.setattr(settings, "OPENSUBTITLES_API_KEY", "")
    assert osub.is_configured() is False
    with pytest.raises(osub.OpenSubtitlesDisabled):
        await osub.search_subtitles(tmdb_id=1, query=None, season=None, episode=None, languages="en")
    with pytest.raises(osub.OpenSubtitlesDisabled):
        await osub.download_vtt(1)
    assert not respx.calls


@pytest.mark.asyncio
@respx.mock
async def test_download_logs_in_converts_srt_and_tracks_quota():
    respx.post(f"{BASE}/login").mock(
        return_value=httpx.Response(200, json={"token": "tok", "user": {"allowed_downloads": 1}})
    )
    respx.post(f"{BASE}/download").mock(
        return_value=httpx.Response(200, json={"link": "https://dl.example/sub.srt", "remaining": 0})
    )
    respx.get("https://dl.example/sub.srt").mock(
        return_value=httpx.Response(200, content=b"1\n00:00:01,000 --> 00:00:02,000\nHello\n")
    )
    vtt = await osub.download_vtt(777)
    assert vtt.startswith("WEBVTT")
    assert "00:00:01.000 --> 00:00:02.000" in vtt
    with pytest.raises(osub.OpenSubtitlesQuota):
        await osub.download_vtt(778)  # remaining is 0: no further upstream call


@pytest.mark.asyncio
@respx.mock
async def test_upstream_error_is_mapped_and_key_not_logged(caplog):
    respx.get(f"{BASE}/subtitles").mock(return_value=httpx.Response(500, text="boom"))
    caplog.set_level(logging.DEBUG)
    with pytest.raises(osub.OpenSubtitlesError):
        await osub.search_subtitles(tmdb_id=2, query=None, season=None, episode=None, languages="en")
    assert SECRET_KEY not in caplog.text
    assert "pass" not in caplog.text.replace("passkey", "")


@pytest.mark.asyncio
@respx.mock
async def test_download_406_means_quota():
    respx.post(f"{BASE}/login").mock(
        return_value=httpx.Response(200, json={"token": "tok", "user": {"allowed_downloads": 5}})
    )
    respx.post(f"{BASE}/download").mock(return_value=httpx.Response(406, json={"message": "limit"}))
    with pytest.raises(osub.OpenSubtitlesQuota):
        await osub.download_vtt(1)
