import logging
from unittest.mock import patch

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
async def test_search_follows_same_domain_301_redirect():
    route = respx.get(url__startswith=f"{BASE}/subtitles").mock(
        side_effect=[
            httpx.Response(
                301,
                headers={"Location": f"{BASE}/subtitles?languages=en&query=example+film"},
            ),
            httpx.Response(200, json=_search_payload()),
        ]
    )
    hits = await osub.search_subtitles(tmdb_id=None, query="Example Film", season=None, episode=None, languages="en")
    assert [h.file_id for h in hits] == [777]
    assert route.call_count == 2
    assert dict(route.calls[1].request.url.params) == {"languages": "en", "query": "example film"}
    assert route.calls[1].request.headers["Api-Key"] == SECRET_KEY


@pytest.mark.asyncio
@respx.mock
async def test_search_blocks_redirect_to_external_host():
    respx.get(f"{BASE}/subtitles").mock(
        return_value=httpx.Response(301, headers={"Location": "https://evil.example.com/subtitles"})
    )
    evil = respx.get("https://evil.example.com/subtitles").mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(osub.OpenSubtitlesError):
        await osub.search_subtitles(tmdb_id=9, query=None, season=None, episode=None, languages="en")
    assert not evil.called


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


SAFE = patch("backend.app.services.opensubtitles.validate_download_url", return_value=(True, ""))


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
    with SAFE:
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


def _login_ok(**extra):
    return httpx.Response(200, json={"token": "tok", "user": {"allowed_downloads": 5}, **extra})


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize(
    "host", ["169.254.169.254", "evil.example.com", "localhost", "api.opensubtitles.com.evil.io", "a/b"]
)
async def test_login_base_url_must_be_opensubtitles_host(host):
    respx.post(f"{BASE}/login").mock(return_value=_login_ok(base_url=host))
    downloads = respx.post(f"{BASE}/download").mock(return_value=httpx.Response(406))
    with pytest.raises(osub.OpenSubtitlesQuota):
        await osub.download_vtt(1)
    assert downloads.called  # went to the default host, never to the login-supplied one


@pytest.mark.asyncio
@respx.mock
async def test_login_base_url_on_opensubtitles_is_used():
    respx.post(f"{BASE}/login").mock(return_value=_login_ok(base_url="vip-api.opensubtitles.com"))
    vip = respx.post("https://vip-api.opensubtitles.com/api/v1/download").mock(return_value=httpx.Response(406))
    with pytest.raises(osub.OpenSubtitlesQuota):
        await osub.download_vtt(1)
    assert vip.called


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize(
    "link",
    [
        "http://dl.example/sub.srt",
        "https://127.0.0.1/sub.srt",
        "https://10.0.0.5/sub.srt",
        "https://dl.example:8443/sub.srt",
    ],
)
async def test_download_link_must_be_a_public_https_url(link):
    respx.post(f"{BASE}/login").mock(return_value=_login_ok())
    respx.post(f"{BASE}/download").mock(return_value=httpx.Response(200, json={"link": link, "remaining": 4}))
    with pytest.raises(osub.OpenSubtitlesError):
        await osub.download_vtt(1)


@pytest.mark.asyncio
@respx.mock
async def test_download_redirect_to_private_host_is_refused():
    respx.post(f"{BASE}/login").mock(return_value=_login_ok())
    respx.post(f"{BASE}/download").mock(
        return_value=httpx.Response(200, json={"link": "https://dl.example/sub.srt", "remaining": 4})
    )
    respx.get("https://dl.example/sub.srt").mock(
        return_value=httpx.Response(302, headers={"location": "https://127.0.0.1/secret"})
    )
    internal = respx.get("https://127.0.0.1/secret").mock(return_value=httpx.Response(200, content=b"x"))
    with pytest.raises(osub.OpenSubtitlesError):
        await osub.download_vtt(1)
    assert not internal.called


@pytest.mark.asyncio
@respx.mock
async def test_download_quota_expires_after_backoff(monkeypatch):
    respx.post(f"{BASE}/login").mock(return_value=_login_ok())
    dl = respx.post(f"{BASE}/download").mock(return_value=httpx.Response(406, json={"message": "limit"}))
    with pytest.raises(osub.OpenSubtitlesQuota):
        await osub.download_vtt(1)
    assert dl.call_count == 1
    with pytest.raises(osub.OpenSubtitlesQuota):
        await osub.download_vtt(2)  # inside the back-off: no upstream call
    assert dl.call_count == 1
    monkeypatch.setattr(osub, "_quota_until", 1.0)  # back-off elapsed
    with pytest.raises(osub.OpenSubtitlesQuota):
        await osub.download_vtt(3)
    assert dl.call_count == 2  # asked upstream again


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("status", [307, 308])
async def test_credentialed_calls_never_follow_redirects(status):
    other = respx.route(host="elsewhere.example").mock(return_value=httpx.Response(200, json={"token": "x"}))
    respx.post(f"{BASE}/login").mock(
        return_value=httpx.Response(status, headers={"location": "https://elsewhere.example/login"})
    )
    with pytest.raises(osub.OpenSubtitlesError):
        await osub.download_vtt(1)
    assert not other.called  # neither Api-Key nor the password body reached the redirect target


@pytest.mark.asyncio
@respx.mock
async def test_srt_and_vtt_share_one_upstream_download():
    respx.post(f"{BASE}/login").mock(
        return_value=httpx.Response(200, json={"token": "tok", "user": {"allowed_downloads": 5}})
    )
    dl = respx.post(f"{BASE}/download").mock(
        return_value=httpx.Response(200, json={"link": "https://dl.example/sub.srt", "remaining": 4})
    )
    respx.get("https://dl.example/sub.srt").mock(
        return_value=httpx.Response(200, content=b"1\n00:00:01,000 --> 00:00:02,000\nHello\n")
    )
    with SAFE:
        srt = await osub.download_srt(901)
        vtt = await osub.download_vtt(901)
    assert srt.startswith("1\n00:00:01,000 --> 00:00:02,000")
    assert vtt.startswith("WEBVTT")
    assert dl.call_count == 1
