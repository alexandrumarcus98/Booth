from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from backend.app.services.file_safety import assess_files
from backend.app.services.search_scoring import deduplicate_and_score_results
from backend.app.services.streaming import resolve_media_item
from backend.app.services.title_page import _build_episodes, _build_pack_files, _copy_label
from backend.app.services.torrent_stream import (
    list_stream_files,
    parse_qb_item_id,
    pick_stream_file_by_index,
)

H = "a" * 40


def test_file_safety_blocks_rar_and_sample_only_but_skips_games():
    rar_files = [
        ("Show.S02E10.2160p/Sample/show-sample.mkv", 120 * 1024 * 1024),
        ("Show.S02E10.2160p/show.rar", 380 * 1024 * 1024),
        ("Show.S02E10.2160p/show.r00", 380 * 1024 * 1024),
    ]
    v = assess_files("Show.S02E10.2160p.WEB.H265-GRP", "shows", rar_files)
    assert v is not None and v.blocking is True and "archive" in v.reason.lower()

    sample_only = [("Movie.2026/Sample/movie-sample.mkv", 50 * 1024 * 1024)]
    vs = assess_files("Movie.2026.1080p.WEB-DL", "Movies", sample_only)
    assert vs is not None and vs.blocking is True and "sample" in vs.reason.lower()

    clean_mkv = [("Movie.2026.2160p.WEB-DL.mkv", 9 * 1024**3)]
    assert assess_files("Movie.2026.2160p.WEB-DL", "Movies", clean_mkv) is None

    # Games keep archives/ISOs allowed.
    assert assess_files("Some.Game-CODEX", "Games", [("game.iso", 20 * 1024**3), ("setup.exe", 1024)]) is None


def test_torrent_stream_pack_helpers():
    assert parse_qb_item_id(f"qb:{H}") == (H, None)
    assert parse_qb_item_id(f"qb:{H.upper()}:3") == (H, 3)
    assert parse_qb_item_id(f"qb:{H}:../evil") == (None, None)
    assert parse_qb_item_id("qb:short") == (None, None)

    files = [
        {"name": "Pack/Show.S01E10.mkv", "size": 2 * 1024**3, "progress": 1.0},
        {"name": "Pack/Sample/sample.mkv", "size": 100 * 1024**2, "progress": 1.0},
        {"name": "Pack/Show.S01E02.mkv", "size": 2 * 1024**3, "progress": 1.0},
        {"name": "Pack/Show.S01E01.mkv", "size": 2 * 1024**3, "progress": 1.0},
        {"name": "Pack/info.nfo", "size": 1024, "progress": 1.0},
    ]
    ordered = list_stream_files(files)
    assert [pos for pos, _ in ordered] == [3, 2, 0]
    assert pick_stream_file_by_index(files, 2) == (2, files[2])
    assert pick_stream_file_by_index(files, 1) is None  # sample blocked
    assert pick_stream_file_by_index(files, 4) is None  # nfo blocked
    assert pick_stream_file_by_index(files, 99) is None


def test_search_scoring_prefers_watchable_over_archive_or_bdmv():
    scored = deduplicate_and_score_results(
        "Hokum 2026",
        [
            {"title": "Hokum.2026.COMPLETE.UHD.BLURAY-GRP", "seeders": 100, "size": 9 * 1024**3, "indexer": "Idx1"},
            {
                "title": "Hokum.2026.2160p.AMZN.WEB-DL.DDP5.1.H.265-BYNDR",
                "seeders": 100,
                "size": 9 * 1024**3,
                "indexer": "Idx2",
            },
        ],
        category="Movies",
    )
    by_title = {r["title"]: float(r["muuvies_score"]) for r in scored}
    assert by_title["Hokum.2026.2160p.AMZN.WEB-DL.DDP5.1.H.265-BYNDR"] > by_title["Hokum.2026.COMPLETE.UHD.BLURAY-GRP"]

    games = deduplicate_and_score_results(
        "Cool Game 2026",
        [{"title": "Cool.Game.2026.ISO-GRP", "seeders": 100, "size": 20 * 1024**3, "indexer": "IdxG"}],
        category="Games",
    )
    assert float(games[0]["muuvies_score"]) > 50


def test_copy_label_formats_tv_episodes_and_packs():
    assert _copy_label("Dexter.Resurrection.S02E09.2160p.WEB-DL.mkv", "tv") == ("S02E09", 2, 9, False)
    assert _copy_label("Dexter.Resurrection.S01.1080p.WEB-DL", "tv") == ("Season 1 pack", 1, None, True)
    assert _copy_label("Dexter.Resurrection.Complete.Series.1080p", "tv") == ("Complete series pack", None, None, True)
    label, s_num, e_num, is_pack = _copy_label("Hokum.2026.2160p.AMZN.WEB-DL.mkv", "movie")
    assert label and "Hokum" in label and s_num is None and e_num is None and is_pack is False


@pytest.mark.asyncio
async def test_resolve_media_item_supports_pack_index_and_vault_stealth(monkeypatch):
    from backend.app.services import qbittorrent as qb_mod

    adult_torrent = {
        "hash": H,
        "name": "Adult.Pack.2026",
        "category": "adult-manual",
        "save_path": "/downloads/adult",
        "content_path": "/downloads/adult/Adult.Pack.2026",
    }
    monkeypatch.setattr(qb_mod.qb_client, "get_queue", AsyncMock(return_value=[adult_torrent]))
    monkeypatch.setattr(
        qb_mod.qb_client,
        "get_torrent_files",
        AsyncMock(
            return_value=[
                {"name": "Adult.Pack.2026/clip1.mp4", "size": 500 * 1024**2},
                {"name": "Adult.Pack.2026/clip2.mp4", "size": 800 * 1024**2},
            ]
        ),
    )

    with pytest.raises(HTTPException) as exc:
        await resolve_media_item(f"qb:{H}:0", vault_unlocked=False)
    assert exc.value.status_code == 404

    resolved = await resolve_media_item(f"qb:{H}:0", vault_unlocked=True)
    assert resolved["id"] == f"qb:{H}:0"
    assert resolved["is_adult"] is True
    assert resolved["file_path"] == "/downloads/adult/Adult.Pack.2026/clip1.mp4"


@pytest.mark.asyncio
async def test_resolve_media_item_sonarr_episode(monkeypatch):
    from backend.app.services import arr_client as ac_mod

    monkeypatch.setattr(
        ac_mod.sonarr_client,
        "fetch_episode_by_id",
        AsyncMock(
            return_value={
                "id": 99,
                "seasonNumber": 2,
                "episodeNumber": 10,
                "title": "Now You See Me",
                "hasFile": True,
                "series": {"title": "Dexter: Resurrection"},
                "episodeFile": {"path": "/media/TV Shows/Dexter/S02E10.mkv"},
            }
        ),
    )
    resolved = await resolve_media_item("sonarr-ep:99", vault_unlocked=False)
    assert resolved["id"] == "sonarr-ep:99"
    assert resolved["title"] == "Dexter: Resurrection S02E10 - Now You See Me"
    assert resolved["file_path"] == "/media/TV Shows/Dexter/S02E10.mkv"


@pytest.mark.asyncio
async def test_build_episodes_and_pack_files(monkeypatch):
    from backend.app.services import arr_client as ac_mod
    from backend.app.services import qbittorrent as qb_mod

    monkeypatch.setattr(
        ac_mod.sonarr_client,
        "fetch_series_episodes",
        AsyncMock(
            return_value=[
                {
                    "id": 10,
                    "seasonNumber": 2,
                    "episodeNumber": 2,
                    "title": "Two",
                    "airDate": "2026-12-01",
                    "hasFile": True,
                    "episodeFile": {
                        "relativePath": "Show.S02E02.2160p.WEB-DL.mkv",
                        "size": 5 * 1024**3,
                        "mediaInfo": {"videoCodec": "h265", "audioCodec": "EAC3"},
                    },
                },
                {
                    "id": 9,
                    "seasonNumber": 2,
                    "episodeNumber": 1,
                    "title": "One",
                    "airDate": "2026-11-24",
                    "hasFile": False,
                },
            ]
        ),
    )
    eps = await _build_episodes("sonarr:2")
    assert [e.episode_number for e in eps] == [1, 2]
    assert eps[0].play_id is None
    assert eps[1].play_id == "sonarr-ep:10"
    assert eps[1].jellyfin_compatible is True

    monkeypatch.setattr(
        qb_mod.qb_client,
        "get_torrent_files",
        AsyncMock(
            return_value=[
                {"name": "Pack/Show.S01E02.mkv", "size": 2 * 1024**3, "progress": 0.5},
                {"name": "Pack/Show.S01E01.mkv", "size": 2 * 1024**3, "progress": 1.0},
            ]
        ),
    )
    pf = await _build_pack_files(f"qb:{H}", [])
    assert [f.play_id for f in pf] == [f"qb:{H}:1", f"qb:{H}:0"]
    assert pf[0].season_number == 1 and pf[0].episode_number == 1 and pf[0].complete is True
    assert pf[1].complete is False and pf[1].progress_pct == 50
