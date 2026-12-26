"""Tests for merging direct qBittorrent adult/movie torrents into /api/library."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from backend.app.services.library_mirror import merge_qbit_torrents_into_library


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
            }
        ],
        "shows": [],
        "adult": [
            {
                "id": 2,
                "title": "HobbyPorn: Sumiko Smile",
                "clean_title": "hobbypornsumikosmile",
                "year": 2026,
                "has_file": False,
                "monitored": True,
                "poster_url": None,
            }
        ],
        "total_movies": 1,
        "total_shows": 0,
        "total_adult": 1,
    }


def test_merge_qbit_adult_and_movie_torrents_vault_isolated():
    """Direct qBittorrent adult grabs show only when vault is unlocked; movies dedupe against Radarr."""
    torrents = [
        # Duplicate of Radarr "Shrek 2" -> skipped
        {
            "hash": "aaa111",
            "name": "Shrek.2.2004.1080p.BluRay",
            "category": "Movies",
            "progress": 1.0,
        },
        # New direct movie grab -> included in movies
        {
            "hash": "bbb222",
            "name": "Interstellar.2014.2160p.UHD",
            "category": "Movies",
            "progress": 1.0,
        },
        # Manual adult grab -> only visible when vault_unlocked=True
        {
            "hash": "ccc333",
            "name": "Studio.Sample.Scene.2025.1080p.XXX",
            "category": "adult-manual",
            "progress": 1.0,
        },
        # Incomplete manual adult grab -> visible when unlocked with has_file=False
        {
            "hash": "ddd444",
            "name": "Another.Adult.Clip.2026.720p",
            "category": "adult",
            "progress": 0.45,
        },
        # TV torrent -> not added to movies or adult
        {
            "hash": "eee555",
            "name": "Dexter.S01E01.1080p",
            "category": "TV Shows",
            "progress": 1.0,
        },
    ]

    locked = merge_qbit_torrents_into_library(_base_overview(), torrents, vault_unlocked=False)
    assert locked["total_adult"] == 0
    assert locked["adult"] == []
    assert [m["id"] for m in locked["movies"]] == [1, "qb:bbb222"]
    assert locked["total_movies"] == 2
    assert locked["movies"][1]["has_file"] is True
    assert locked["movies"][1]["year"] == 2014
    assert locked["movies"][1]["resolution"] == "2160p"

    unlocked = merge_qbit_torrents_into_library(_base_overview(), torrents, vault_unlocked=True)
    assert [m["id"] for m in unlocked["movies"]] == [1, "qb:bbb222"]
    assert [a["id"] for a in unlocked["adult"]] == [2, "qb:ccc333", "qb:ddd444"]
    assert unlocked["total_adult"] == 3
    assert unlocked["adult"][1]["has_file"] is True
    assert unlocked["adult"][1]["type"] == "adult"
    assert unlocked["adult"][2]["has_file"] is False


@pytest.mark.asyncio
async def test_library_endpoint_merges_qbit_torrents():
    """get_library_overview merges direct qBittorrent torrents with strict Vault gating."""
    from backend.app.routers.library import get_library_overview

    fake_torrents = [
        {
            "hash": "abc123def456",
            "name": "Blade.Runner.2049.2017.1080p",
            "category": "Movies",
            "progress": 1.0,
        },
        {
            "hash": "deadbeef0001",
            "name": "Secret.Adult.Movie.2025.1080p.XXX",
            "category": "adult-manual",
            "progress": 1.0,
        },
    ]
    empty = AsyncMock(
        return_value={
            "movies": [],
            "shows": [],
            "adult": [],
            "total_movies": 0,
            "total_shows": 0,
            "total_adult": 0,
        }
    )
    with (
        patch("backend.app.routers.library.get_library_overview_from_mirror", new=empty),
        patch("backend.app.routers.library.qb_client.get_queue", new=AsyncMock(return_value=fake_torrents)),
    ):
        with patch("backend.app.routers.library.check_vault_unlocked", return_value=False):
            locked = await get_library_overview(session={})
        assert locked["total_movies"] == 1
        assert locked["movies"][0]["id"] == "qb:abc123def456"
        assert locked["total_adult"] == 0
        assert locked["adult"] == []

        with patch("backend.app.routers.library.check_vault_unlocked", return_value=True):
            unlocked = await get_library_overview(session={})
        assert unlocked["total_movies"] == 1
        assert unlocked["total_adult"] == 1
        assert unlocked["adult"][0]["id"] == "qb:deadbeef0001"


@pytest.mark.asyncio
async def test_attach_adult_preview_tokens_vault_gated():
    """attach_adult_preview_tokens returns untouched overview when locked and mints token when unlocked."""
    import json
    from unittest.mock import MagicMock

    from backend.app.services.library_mirror import attach_adult_preview_tokens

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
