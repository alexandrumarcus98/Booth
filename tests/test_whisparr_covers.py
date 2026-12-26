"""Tests for PR 1: Vault-gated Whisparr local MediaCover proxy."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app.main import app
from backend.app.services.arr_client import ArrClient, _extract_local_media_cover_path

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def test_extract_local_media_cover_path_only_allows_safe_relative_url():
    """Accepts Whisparr local MediaCover paths and strictly rejects remoteUrl or unsafe paths."""
    # Prefers poster's local url over fanart and ignores remoteUrl.
    assert (
        _extract_local_media_cover_path(
            [
                {"coverType": "fanart", "url": "/MediaCover/1/fanart.jpg", "remoteUrl": "https://cdn.example/f.jpg"},
                {"coverType": "poster", "url": "/MediaCover/1/poster.jpg", "remoteUrl": "https://cdn.example/p.jpg"},
            ]
        )
        == "/MediaCover/1/poster.jpg"
    )
    # Never falls back to remoteUrl when local url is absent.
    assert _extract_local_media_cover_path([{"coverType": "poster", "remoteUrl": "https://cdn.example/p.jpg"}]) is None
    # Rejects absolute, protocol-relative, backslash, and traversal paths.
    for bad in (
        "https://cdn.example/p.jpg",
        "http://cdn.example/p.jpg",
        "//cdn.example/p.jpg",
        "/MediaCover/../secrets",
        "/MediaCover\\poster.jpg",
        "MediaCover/1/poster.jpg",
    ):
        assert _extract_local_media_cover_path([{"coverType": "poster", "url": bad}]) is None


@pytest.mark.asyncio
async def test_fetch_whisparr_cover_uses_local_url_and_no_redirects():
    client = ArrClient("Whisparr", settings_prefix="WHISPARR")
    client.api_key = "test-key"
    client.base_url = "http://whisparr.local"

    meta_res = MagicMock()
    meta_res.status_code = 200
    meta_res.json.return_value = {
        "images": [
            {"coverType": "poster", "url": "/MediaCover/7/poster.jpg", "remoteUrl": "https://evil.example/p.jpg"}
        ]
    }

    async def _aiter():
        yield JPEG_BYTES

    img_res = MagicMock()
    img_res.status_code = 200
    img_res.aiter_bytes = _aiter
    stream_ctx = AsyncMock()
    stream_ctx.__aenter__.return_value = img_res

    fake_http = MagicMock()
    fake_http.get = AsyncMock(return_value=meta_res)
    fake_http.stream = MagicMock(return_value=stream_ctx)

    with patch("backend.app.services.arr_client.get_search_client", return_value=fake_http):
        out = await client.fetch_whisparr_cover(7)

    assert out == (JPEG_BYTES, "image/jpeg")
    fake_http.get.assert_awaited_once()
    assert fake_http.get.call_args.kwargs["follow_redirects"] is False
    assert fake_http.stream.call_args.args[1] == "http://whisparr.local/MediaCover/7/poster.jpg"
    assert fake_http.stream.call_args.kwargs["follow_redirects"] is False


@pytest.mark.asyncio
async def test_vault_cover_endpoint_locked_invalid_and_ok():
    import time

    from backend.app.config import settings
    from backend.app.security import create_session_token, get_current_session

    locked_tok = create_session_token("u1", role="user", vault_unlocked=False)
    unlocked_tok = create_session_token("u1", role="user", vault_unlocked=True, vault_exp=int(time.time()) + 600)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Unauthenticated -> 404 stealth.
        assert (await ac.get("/api/vault/x/cover/whisparr:7")).status_code == 404
        # Authenticated but Vault locked -> 404 stealth.
        ac.cookies.set(settings.COOKIE_NAME, locked_tok)
        assert (await ac.get("/api/vault/x/cover/whisparr:7")).status_code == 404

        # Authenticated + Vault unlocked -> strict ID check + proxied local cover.
        ac.cookies.set(settings.COOKIE_NAME, unlocked_tok)
        app.dependency_overrides[get_current_session] = lambda: {
            "sub": "u1",
            "role": "user",
            "vault_unlocked": True,
            "vault_exp": int(time.time()) + 600,
        }
        try:
            for bad_id in ("radarr:1", "whisparr:0", "whisparr:abc", "qb:abc"):
                assert (await ac.get(f"/api/vault/x/cover/{bad_id}")).status_code == 404

            with patch(
                "backend.app.routers.vault_covers.whisparr_client.fetch_whisparr_cover",
                new=AsyncMock(return_value=(JPEG_BYTES, "image/jpeg")),
            ):
                res_ok = await ac.get("/api/vault/x/cover/whisparr:7")
            assert res_ok.status_code == 200
            assert res_ok.content == JPEG_BYTES
            assert res_ok.headers["content-type"] == "image/jpeg"
            assert res_ok.headers["cache-control"] == "no-store, private"
            assert res_ok.headers["x-content-type-options"] == "nosniff"
            assert res_ok.headers["referrer-policy"] == "no-referrer"

            with patch(
                "backend.app.routers.vault_covers.whisparr_client.fetch_whisparr_cover",
                new=AsyncMock(return_value=None),
            ):
                res_miss = await ac.get("/api/vault/x/cover/whisparr:999")
            assert res_miss.status_code == 404
        finally:
            app.dependency_overrides.clear()
