"""Tests for merging direct qBittorrent torrents into /api/library."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.services.library_mirror import (
    _clean_torrent_display_title,
    attach_adult_preview_tokens,
    get_last_good_qbit_torrents,
    merge_qbit_torrents_into_library,
    remember_qbit_torrents,
    reset_last_good_qbit_torrents,
)


def _base_overview() -> dict:
    return {
        "movies": [
            {
                "id": 1,
                "title": "Shrek 2",
                "clean_title": "shrek2",
                "year": 2004,
                "has_file": True,
                "monitored": True,
                "poster_url": "/api/media/preview/img/shrek.jpg",
            },
            {
                "id": 2,
                "title": "Avatar",
                "clean_title": "avatar",
                "year": 2009,
                "has_file": True,
                "monitored": True,
                "poster_url": "/api/media/preview/img/avatar.jpg",
            },
            {
                "id": 3,
                "title": "Dune",
                "clean_title": "dune",
                "year": 2021,
                "has_file": False,
                "monitored": True,
                "poster_url": "/api/media/preview/img/dune.jpg",
            },
        ],
        "shows": [],
        "adult": [
            {
                "id": 4,
                "title": "HobbyPorn: Sumiko Smile",
                "clean_title": "hobbypornsumikosmile",
                "year": 2026,
                "has_file": False,
                "monitored": True,
                "poster_url": None,
            }
        ],
        "total_movies": 3,
        "total_shows": 0,
        "total_adult": 1,
    }


def test_clean_torrent_display_title():
    assert _clean_torrent_display_title("Interstellar.2014.2160p.UHD.BluRay.x265-GRP") == "Interstellar"
    assert _clean_torrent_display_title("Avatar.The.Way.of.Water.2022.1080p.WEB-DL") == "Avatar The Way of Water"
    assert _clean_torrent_display_title("Dexter.S01E01.1080p.HEVC") == "Dexter"


def test_merge_qbit_title_year_matching_and_tv_uncategorised():
    torrents = [
        # Duplicate of Radarr "Shrek 2" (2004) -> skipped
        {"hash": "aaa111", "name": "Shrek.2.2004.1080p.BluRay", "category": "Movies", "progress": 1.0},
        # Sequel must NOT be hidden by Radarr "Avatar" (2009)
        {"hash": "avt2022", "name": "Avatar.The.Way.of.Water.2022.2160p.UHD", "category": "Movies", "progress": 1.0},
        # Finished direct copy MUST replace missing Radarr "Dune" (2021) keeping poster_url
        {"hash": "dune21", "name": "Dune.2021.1080p.BluRay", "category": "Movies", "progress": 1.0},
        # Uncategorised film -> included in movies
        {"hash": "uncat1", "name": "Arrival.2016.1080p.WEB-DL", "category": "", "progress": 0.45},
        # Direct TV grab -> included in shows
        {"hash": "tv111", "name": "Severance.S02E01.1080p.WEB-DL", "category": "TV Shows", "progress": 1.0},
        # Non-media game category -> excluded
        {"hash": "game1", "name": "Some.Game.v1.2", "category": "Games", "progress": 1.0},
        # Manual adult grabs -> Vault gated
        {"hash": "ccc333", "name": "Studio.Sample.Scene.2025.1080p.XXX", "category": "adult-manual", "progress": 1.0},
        {"hash": "ddd444", "name": "Another.Adult.Clip.2026.720p", "category": "adult", "progress": 0.45},
    ]

    locked = merge_qbit_torrents_into_library(_base_overview(), torrents, vault_unlocked=False)
    assert locked["total_adult"] == 0
    assert locked["adult"] == []
    movie_ids = [m["id"] for m in locked["movies"]]
    assert movie_ids == [1, 2, "qb:dune21", "qb:avt2022", "qb:uncat1"]
    dune = next(m for m in locked["movies"] if m["id"] == "qb:dune21")
    assert dune["has_file"] is True
    assert dune["poster_url"] == "/api/media/preview/img/dune.jpg"
    avatar2 = next(m for m in locked["movies"] if m["id"] == "qb:avt2022")
    assert avatar2["title"] == "Avatar The Way of Water"
    assert avatar2["year"] == 2022
    arrival = next(m for m in locked["movies"] if m["id"] == "qb:uncat1")
    assert arrival["has_file"] is False
    assert arrival["progress_pct"] == 45
    assert [s["id"] for s in locked["shows"]] == ["qb:tv111"]
    assert locked["shows"][0]["title"] == "Severance"

    unlocked = merge_qbit_torrents_into_library(_base_overview(), torrents, vault_unlocked=True)
    assert [a["id"] for a in unlocked["adult"]] == [4, "qb:ccc333", "qb:ddd444"]
    assert unlocked["adult"][2]["progress_pct"] == 45


@pytest.mark.asyncio
async def test_library_endpoint_refresh_and_stale_fallback():
    """?refresh=1 forces live sync; qBittorrent timeout keeps last-good list with qbit_stale=True."""
    from backend.app.routers.library import get_library_overview

    reset_last_good_qbit_torrents()
    empty = AsyncMock(
        return_value={"movies": [], "shows": [], "adult": [], "total_movies": 0, "total_shows": 0, "total_adult": 0}
    )
    fake_torrents = [
        {"hash": "abc123def456", "name": "Blade.Runner.2049.2017.1080p", "category": "Movies", "progress": 1.0},
        {
            "hash": "deadbeef0001",
            "name": "Secret.Adult.Movie.2025.1080p.XXX",
            "category": "adult-manual",
            "progress": 1.0,
        },
    ]

    sync_mock = AsyncMock(return_value={})
    qb_mock = AsyncMock(return_value=(True, fake_torrents))
    with (
        patch("backend.app.services.library_view.sync_library_mirror", new=sync_mock),
        patch("backend.app.services.library_view.get_library_overview_from_mirror", new=empty),
        patch("backend.app.services.library_view.qb_client.get_queue_with_status", new=qb_mock),
        patch("backend.app.routers.library.check_vault_unlocked", return_value=False),
    ):
        res = await get_library_overview(refresh=True, session={})
    sync_mock.assert_awaited_once()
    qb_mock.assert_awaited_once_with(filter_status="all", force_refresh=True)
    assert res["qbit_stale"] is False
    assert [m["id"] for m in res["movies"]] == ["qb:abc123def456"]
    assert res["adult"] == []

    # Simulate qBittorrent timeout -> keeps last-good snapshot and marks qbit_stale=True
    remember_qbit_torrents(fake_torrents)
    assert len(get_last_good_qbit_torrents()) == 2
    with (
        patch("backend.app.services.library_view.get_library_overview_from_mirror", new=empty),
        patch(
            "backend.app.services.library_view.qb_client.get_queue_with_status",
            new=AsyncMock(return_value=(False, [])),
        ),
        patch("backend.app.routers.library.check_vault_unlocked", return_value=False),
    ):
        stale = await get_library_overview(refresh=False, session={})
    assert stale["qbit_stale"] is True
    assert [m["id"] for m in stale["movies"]] == ["qb:abc123def456"]
    assert stale["adult"] == []
    reset_last_good_qbit_torrents()


@pytest.mark.asyncio
async def test_attach_adult_preview_tokens_vault_gated():
    overview = {
        "movies": [],
        "shows": [],
        "adult": [{"id": "qb:abc", "title": "Studio Sample Scene 2025", "clean_title": "studiosamplescene2025"}],
        "total_movies": 0,
        "total_shows": 0,
        "total_adult": 1,
    }
    locked = await attach_adult_preview_tokens(overview, session={"sub": "u1"}, vault_unlocked=False)
    assert "preview_token" not in locked["adult"][0]

    fake_payload = json.dumps({"info_url": "https://pornolab.net/forum/viewtopic.php?t=12345"})
    fake_result = MagicMock()
    fake_result.fetchall.return_value = [("studio sample scene 2025", "PornoLab", fake_payload)]
    fake_conn = AsyncMock()
    fake_conn.execute.return_value = fake_result
    fake_ctx = AsyncMock()
    fake_ctx.__aenter__.return_value = fake_conn
    fake_engine = MagicMock()
    fake_engine.connect.return_value = fake_ctx
    expected_tok = "minted-preview-value"
    with (
        patch("backend.app.services.library_mirror.engine", fake_engine),
        patch("backend.app.services.library_mirror.resolve_effective_preview_indexer", return_value="pornolab"),
        patch("backend.app.services.library_mirror.is_allowed_page_url", return_value=True),
        patch("backend.app.services.streaming.create_preview_token", return_value=expected_tok) as mint_mock,
    ):
        unlocked = await attach_adult_preview_tokens(
            overview,
            session={"sub": "u1", "vault_exp": 9999999999},
            vault_unlocked=True,
        )
    assert unlocked["adult"][0]["preview_token"] == expected_tok
    mint_mock.assert_called_once()
