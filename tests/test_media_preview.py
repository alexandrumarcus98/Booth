"""Tests for TMDB movie/TV still-frame preview lookup, caching, adult guard, and image proxy."""

from __future__ import annotations

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.config import settings
from backend.app.database import init_db
from backend.app.main import app
from backend.app.services import tmdb as tmdb_svc


def _fake_jpeg() -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + (b"\x00" * 512)


@pytest_asyncio.fixture(autouse=True)
async def _reset_tmdb_state(monkeypatch):
    await init_db()
    tmdb_svc.clear_tmdb_caches()
    monkeypatch.setattr(settings, "TMDB_READ_ONLY_API_KEY", "tmdb-test-token.abc.def")
    monkeypatch.setattr(settings, "ADULT_INDEXER_KEYWORDS", "secretvault,pornolab,xxxclub")
    yield
    tmdb_svc.clear_tmdb_caches()


def test_parse_release_query_movies_tv_and_year_titles():
    m1 = tmdb_svc.parse_release_query(
        "Dune.Part.Two.2024.2160p.UHD.BluRay.Remux.HEVC-FraMeSToR",
        category="Movies",
    )
    assert m1.title == "Dune Part Two"
    assert m1.year == 2024
    assert m1.kind == "movie"

    m2 = tmdb_svc.parse_release_query(
        "Dune.Part.Two.2024.2160p.WEB-DL.DDP5.1.Atmos.H.265",
        category="All",
    )
    assert m2.title == "Dune Part Two"
    assert m2.year == 2024
    assert m2.kind == "multi"

    tv1 = tmdb_svc.parse_release_query(
        "Dexter.Resurrection.S02E01.Risky.Business.2160p.ATV.WEB-DL.DDP5.1.DV.HDR.H.265-NTb.mkv",
        category="All",
    )
    assert tv1.title == "Dexter Resurrection"
    assert tv1.year is None
    assert tv1.kind == "tv"

    y_title = tmdb_svc.parse_release_query("1917.2019.2160p.BluRay", category="Movies")
    assert y_title.title == "1917"
    assert y_title.year == 2019
    assert y_title.kind == "movie"


@pytest.mark.asyncio
async def test_media_preview_auth_caching_adult_guard_and_image_proxy(monkeypatch):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if "/3/search/movie" in url:
            if "Dune" in url:
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": 693134,
                                "title": "Dune: Part Two",
                                "release_date": "2024-02-27",
                                "vote_average": 8.16,
                                "vote_count": 5000,
                                "popularity": 120.0,
                                "overview": "Paul Atreides unites with Chani and the Fremen while seeking revenge.",
                                "poster_path": "/poster123.jpg",
                                "backdrop_path": "/frame01.jpg",
                                "adult": False,
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"results": []})
        if "/3/movie/693134/images" in url:
            return httpx.Response(
                200,
                json={
                    "backdrops": [
                        {
                            "file_path": "/frame02.jpg",
                            "vote_average": 5.5,
                            "vote_count": 20,
                            "width": 1920,
                        },
                        {
                            "file_path": "/frame03.jpg",
                            "vote_average": 5.4,
                            "vote_count": 10,
                            "width": 1920,
                        },
                        {
                            "file_path": "/frame04.jpg",
                            "vote_average": 5.3,
                            "vote_count": 8,
                            "width": 1920,
                        },
                        {
                            "file_path": "/frame05.jpg",
                            "vote_average": 5.2,
                            "vote_count": 5,
                            "width": 1920,
                        },
                        {
                            "file_path": "/frame06.jpg",
                            "vote_average": 5.1,
                            "vote_count": 2,
                            "width": 1920,
                        },
                    ]
                },
            )
        if "image.tmdb.org/t/p/w780/frame01.jpg" in url:
            return httpx.Response(200, headers={"Content-Type": "image/jpeg"}, content=_fake_jpeg())
        if "image.tmdb.org/t/p/w342/poster123.jpg" in url:
            return httpx.Response(200, headers={"Content-Type": "image/jpeg"}, content=_fake_jpeg())
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tmdb_svc, "get_search_client", lambda: mock_client)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Unauthenticated requests are rejected (401)
            assert (await client.get("/api/media/preview?title=Dune")).status_code == 401
            assert (await client.get("/api/media/preview/img/frame01.jpg")).status_code == 401

            # Sign in
            assert (
                await client.post(
                    "/api/auth/login",
                    json={
                        "username": settings.ADMIN_USERNAME,
                        "password": settings.ADMIN_PASSWORD,
                    },
                )
            ).status_code == 200

            # 2. Adult title or category never hits TMDB
            calls.clear()
            adult_cat = await client.get("/api/media/preview?title=Some+Title&category=Adult")
            assert adult_cat.status_code == 200
            assert adult_cat.json() == {"found": False, "preview": None}

            adult_kw = await client.get("/api/media/preview?title=Studio.XXX.Release.2160p&category=All")
            assert adult_kw.status_code == 200
            assert adult_kw.json() == {"found": False, "preview": None}

            adult_custom = await client.get("/api/media/preview?title=secretvault.release&category=All")
            assert adult_custom.status_code == 200
            assert adult_custom.json() == {"found": False, "preview": None}
            assert calls == []

            # 3. Valid movie query resolves metadata + 5 frames and caches positively
            res1 = await client.get(
                "/api/media/preview",
                params={
                    "title": "Dune.Part.Two.2024.2160p.BluRay.x265",
                    "category": "Movies",
                },
            )
            assert res1.status_code == 200
            body1 = res1.json()
            assert body1["found"] is True
            prev = body1["preview"]
            assert prev["tmdb_id"] == 693134
            assert prev["media_type"] == "movie"
            assert prev["title"] == "Dune: Part Two"
            assert prev["year"] == "2024"
            assert prev["rating"] == 8.2
            assert prev["poster"] == "poster123.jpg"
            assert prev["frames"] == [
                "frame01.jpg",
                "frame02.jpg",
                "frame03.jpg",
                "frame04.jpg",
                "frame05.jpg",
            ]
            assert len(calls) == 2

            # Different release string of same movie -> cache hit, 0 new TMDB calls
            res2 = await client.get(
                "/api/media/preview",
                params={
                    "title": "Dune.Part.Two.2024.1080p.WEB-DL",
                    "category": "Movies",
                },
            )
            assert res2.status_code == 200
            assert res2.json() == body1
            assert len(calls) == 2

            # 4. Misses are negative-cached
            calls.clear()
            miss1 = await client.get("/api/media/preview?title=NonexistentFilmTitleXYZ&category=Movies")
            assert miss1.status_code == 200
            assert miss1.json() == {"found": False, "preview": None}
            assert len(calls) == 1

            miss2 = await client.get("/api/media/preview?title=NonexistentFilmTitleXYZ&category=Movies")
            assert miss2.status_code == 200
            assert miss2.json() == {"found": False, "preview": None}
            assert len(calls) == 1

            # 5. Same-origin image proxy + security headers + in-memory cache + invalid validation
            calls.clear()
            img_ok = await client.get("/api/media/preview/img/frame01.jpg?size=w780")
            assert img_ok.status_code == 200
            assert img_ok.headers.get("content-type", "").startswith("image/jpeg")
            assert img_ok.headers.get("x-content-type-options") == "nosniff"
            assert img_ok.headers.get("referrer-policy") == "no-referrer"
            assert len(calls) == 1

            img_cached = await client.get("/api/media/preview/img/frame01.jpg?size=w780")
            assert img_cached.status_code == 200
            assert len(calls) == 1

            assert (await client.get("/api/media/preview/img/frame01.jpg?size=original")).status_code == 404
            assert (await client.get("/api/media/preview/img/bad..name.jpg")).status_code == 404

            # 6. Missing API key fails closed cleanly
            tmdb_svc.clear_tmdb_caches()
            monkeypatch.setattr(settings, "TMDB_READ_ONLY_API_KEY", "")
            calls.clear()
            no_key = await client.get("/api/media/preview?title=Dune&category=Movies")
            assert no_key.status_code == 200
            assert no_key.json() == {"found": False, "preview": None}
            assert calls == []
    finally:
        await mock_client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("size", "expected_status"),
    [
        ("w342", 200),
        ("w780", 200),
        ("w1280", 200),
        ("original", 404),
        ("w500", 404),
        ("../w780", 404),
    ],
)
async def test_image_route_sizes(monkeypatch, size, expected_status):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, headers={"Content-Type": "image/jpeg"}, content=_fake_jpeg())

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(tmdb_svc, "get_search_client", lambda: mock_client)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (
                await client.post(
                    "/api/auth/login",
                    json={"username": settings.ADMIN_USERNAME, "password": settings.ADMIN_PASSWORD},
                )
            ).status_code == 200
            res = await client.get("/api/media/preview/img/frame01.jpg", params={"size": size})
            assert res.status_code == expected_status
            if expected_status == 200:
                assert len(calls) == 1
            else:
                assert calls == []
    finally:
        await mock_client.aclose()
