"""Tests for the merged library_view service (ids, colours, facts, and vault isolation)."""

from __future__ import annotations

import json
import time

import pytest
import respx
from sqlalchemy import text

from backend.app.database import engine
from backend.app.services import library_mirror as lm
from backend.app.services import library_view as lv
from backend.app.services.title_colours import SET_COLOURS, set_colour


@pytest.fixture(autouse=True)
async def _clean_state(monkeypatch):
    lm.reset_last_good_qbit_torrents()
    await lm.ensure_library_mirror_schema(force=True)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM library_items"))
        await conn.execute(text("DELETE FROM title_facts"))
        await conn.execute(text("DELETE FROM movie_posters"))

    async def no_sync():
        return {}

    monkeypatch.setattr(lv, "sync_library_mirror", no_sync)
    monkeypatch.setattr(lm, "sync_library_mirror", no_sync)
    yield
    lm.reset_last_good_qbit_torrents()


async def _seed_facts(
    kind: str,
    name_key: str,
    year: int,
    *,
    tmdb_id: int = 10,
    title: str = "Example",
    runtime_min: int = 120,
    director: str = "Jane Doe",
    overview: str = "Summary",
    poster: str = "fact_poster.jpg",
    backdrop: str = "fact_still.jpg",
    colour: str = "#ef5d5d",
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT OR REPLACE INTO title_facts
                    (kind, name_key, year, tmdb_id, title, facts_year, runtime_min,
                     director, overview, poster, backdrop, colour, checked_at, colour_checked_at)
                VALUES
                    (:kind, :name_key, :year, :tmdb_id, :title, :year, :runtime_min,
                     :director, :overview, :poster, :backdrop, :colour, :now, :now)
                """
            ),
            {
                "kind": kind,
                "name_key": name_key,
                "year": year,
                "tmdb_id": tmdb_id,
                "title": title,
                "runtime_min": runtime_min,
                "director": director,
                "overview": overview,
                "poster": poster,
                "backdrop": backdrop,
                "colour": colour,
                "now": time.time(),
            },
        )


def _mock_queue(monkeypatch, ok: bool, torrents: list[dict]):
    async def queue(filter_status="all", force_refresh=False):
        return ok, torrents

    monkeypatch.setattr(lv.qb_client, "get_queue_with_status", queue)


async def test_every_item_has_an_id_and_a_colour(monkeypatch):
    await lm.replace_service_library_items(
        "radarr", [{"id": 7, "title": "Example Film", "year": 2021, "has_file": True}]
    )
    await lm.replace_service_library_items(
        "sonarr", [{"id": 5, "title": "Example Show", "year": 2020, "has_file": True}]
    )
    await lm.replace_service_library_items(
        "whisparr", [{"id": 3, "title": "Private Item", "year": 2024, "has_file": False}]
    )
    await _seed_facts("movie", "examplefilm", 2021, colour="#ef5d5d", runtime_min=115, backdrop="still1.jpg")
    direct_hash = "a" * 40
    _mock_queue(
        monkeypatch,
        True,
        [{"hash": direct_hash, "name": "Other.Film.2022.1080p", "category": "Movies", "progress": 1.0}],
    )

    data = await lv.load_library(vault_unlocked=True)
    by_id = {it["title_id"]: it for bucket in ("movies", "shows", "adult") for it in data[bucket]}
    assert set(by_id) == {"radarr:7", "sonarr:5", "whisparr:3", f"qb:{direct_hash}"}
    assert by_id["radarr:7"]["colour"] == "#ef5d5d"
    assert by_id["radarr:7"]["runtime_min"] == 115
    assert by_id["radarr:7"]["backdrop_url"] == "/api/media/preview/img/still1.jpg?size=w1280"
    assert by_id["sonarr:5"]["colour"] == set_colour("exampleshow")
    assert by_id["sonarr:5"]["runtime_min"] is None
    assert by_id["sonarr:5"]["backdrop_url"] is None
    assert by_id["whisparr:3"]["colour"] == set_colour("privateitem")
    assert by_id[f"qb:{direct_hash}"]["colour"] == set_colour("otherfilm")


async def test_adult_items_only_ever_get_set_colours(monkeypatch):
    await lm.replace_service_library_items(
        "whisparr", [{"id": 3, "title": "Shared Title", "year": 2024, "has_file": True}]
    )
    await _seed_facts("movie", "sharedtitle", 2024, colour="#ef5d5d", runtime_min=99, backdrop="leak.jpg")
    adult_hash = "b" * 40
    _mock_queue(
        monkeypatch,
        True,
        [{"hash": adult_hash, "name": "Shared.Title.2024.XXX.1080p", "category": "adult", "progress": 1.0}],
    )

    data = await lv.load_library(vault_unlocked=True)
    for item in data["adult"]:
        assert item["colour"] == set_colour("sharedtitle")
        assert item["colour"] in SET_COLOURS
        assert item["runtime_min"] is None
        assert item["backdrop_url"] is None
        assert item["poster_url"] is None


async def test_missing_poster_is_filled_from_facts(monkeypatch):
    await lm.replace_service_library_items(
        "radarr", [{"id": 7, "title": "No Poster Film", "year": 2021, "has_file": True, "poster_url": ""}]
    )
    await _seed_facts("movie", "noposterfilm", 2021, poster="from_facts.jpg")
    _mock_queue(monkeypatch, True, [])

    data = await lv.load_library(vault_unlocked=False)
    assert data["movies"][0]["poster_url"] == "/api/media/preview/img/from_facts.jpg?size=w342"


async def test_existing_poster_is_kept(monkeypatch):
    await lm.replace_service_library_items(
        "radarr",
        [{"id": 7, "title": "Has Poster Film", "year": 2021, "has_file": True, "poster_url": "/existing.jpg"}],
    )
    await _seed_facts("movie", "hasposterfilm", 2021, poster="from_facts.jpg")
    _mock_queue(monkeypatch, True, [])

    data = await lv.load_library(vault_unlocked=False)
    assert data["movies"][0]["poster_url"] == "/existing.jpg"


async def test_locked_library_has_no_trace_of_the_vault(monkeypatch):
    adult_hash = "c" * 40
    await lm.replace_service_library_items(
        "radarr", [{"id": 1, "title": "Normal Film", "year": 2021, "has_file": True}]
    )
    await lm.replace_service_library_items(
        "whisparr", [{"id": 9, "title": "SecretVaultTitle", "year": 2024, "has_file": True}]
    )
    _mock_queue(
        monkeypatch,
        True,
        [{"hash": adult_hash, "name": "SecretTorrentClip.2025.XXX.1080p", "category": "adult", "progress": 1.0}],
    )

    data = await lv.load_library(vault_unlocked=False)
    dumped = json.dumps(data)
    assert data["adult"] == []
    assert data["total_adult"] == 0
    assert "SecretVaultTitle" not in dumped
    assert "SecretTorrentClip" not in dumped
    assert adult_hash not in dumped
    assert "/api/vault/" not in dumped


async def test_library_works_with_qbittorrent_down(monkeypatch):
    direct_hash = "d" * 40
    lm.remember_qbit_torrents(
        [{"hash": direct_hash, "name": "Cached.Film.2020.1080p", "category": "Movies", "progress": 1.0}]
    )
    _mock_queue(monkeypatch, False, [])

    data = await lv.load_library(vault_unlocked=False)
    assert data["qbit_stale"] is True
    assert [m["title_id"] for m in data["movies"]] == [f"qb:{direct_hash}"]
    assert data["movies"][0]["colour"] in SET_COLOURS


@respx.mock
async def test_reading_the_library_never_calls_tmdb(monkeypatch):
    await lm.replace_service_library_items(
        "radarr", [{"id": 1, "title": "Unlooked Film", "year": 2021, "has_file": True}]
    )
    _mock_queue(
        monkeypatch,
        True,
        [{"hash": "e" * 40, "name": "Unlooked.Direct.2022.1080p", "category": "Movies", "progress": 1.0}],
    )
    data = await lv.load_library(vault_unlocked=False)
    assert len(data["movies"]) == 2
