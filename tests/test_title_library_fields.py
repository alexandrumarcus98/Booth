"""Tests for library dates, episode counts, TMDB ids, and torrent description helpers."""

from __future__ import annotations

import httpx
import pytest
import respx
from sqlalchemy import text

from backend.app.database import engine
from backend.app.services import arr_client as arr_mod
from backend.app.services import http_clients
from backend.app.services import library_mirror as lm
from backend.app.services.arr_client import ArrClient, iso_to_epoch


@pytest.fixture(autouse=True)
async def _clean_clients():
    await http_clients.close_http_clients()
    yield
    await http_clients.close_http_clients()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-01T10:00:00Z", 1796119200.0),
        ("0001-01-01T00:00:00Z", 0.0),
        ("", 0.0),
        (None, 0.0),
        ("soon", 0.0),
    ],
)
def test_iso_to_epoch(value, expected):
    assert iso_to_epoch(value) == expected


@respx.mock
async def test_radarr_uses_the_file_date_then_the_added_date():
    client = ArrClient("Radarr", base_url="http://radarr.test:7878", api_key="test-key")
    respx.get("http://radarr.test:7878/api/v3/movie").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 1,
                    "title": "Example One",
                    "cleanTitle": "exampleone",
                    "year": 2021,
                    "hasFile": True,
                    "monitored": True,
                    "added": "2026-11-01T10:00:00Z",
                    "tmdbId": 101,
                    "movieFile": {
                        "path": "/media/one.mkv",
                        "size": 1000,
                        "dateAdded": "2026-12-01T10:00:00Z",
                    },
                },
                {
                    "id": 2,
                    "title": "Example Two",
                    "cleanTitle": "exampletwo",
                    "year": 2022,
                    "hasFile": False,
                    "monitored": True,
                    "added": "2026-11-01T10:00:00Z",
                },
            ],
        )
    )
    ok, items = await client.fetch_library_titles_with_status()
    assert ok is True
    assert items[0]["added_at"] == iso_to_epoch("2026-12-01T10:00:00Z")
    assert items[1]["added_at"] == iso_to_epoch("2026-11-01T10:00:00Z")
    assert [i["tmdb_id"] for i in items] == [101, 0]
    assert [i["episode_count"] for i in items] == [0, 0]


@respx.mock
async def test_sonarr_counts_files_then_all_episodes():
    client = ArrClient("Sonarr", base_url="http://sonarr.test:8989", api_key="test-key")
    respx.get("http://sonarr.test:8989/api/v3/series").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 10,
                    "title": "Example Show A",
                    "cleanTitle": "exampleshowa",
                    "year": 2020,
                    "monitored": True,
                    "added": "2026-10-01T08:00:00Z",
                    "tmdbId": 55,
                    "statistics": {"episodeFileCount": 4, "totalEpisodeCount": 10, "sizeOnDisk": 5000},
                },
                {
                    "id": 11,
                    "title": "Example Show B",
                    "cleanTitle": "exampleshowb",
                    "year": 2021,
                    "monitored": True,
                    "added": "2026-10-02T08:00:00Z",
                    "statistics": {"episodeFileCount": 0, "totalEpisodeCount": 10, "sizeOnDisk": 0},
                },
            ],
        )
    )
    respx.get("http://sonarr.test:8989/api/v3/episodefile").mock(
        return_value=httpx.Response(200, json=[{"path": "/media/showa/ep1.mkv"}])
    )
    ok, items = await client.fetch_library_titles_with_status()
    assert ok is True
    assert [i["episode_count"] for i in items] == [4, 10]
    assert [i["tmdb_id"] for i in items] == [55, 0]
    assert items[0]["added_at"] == iso_to_epoch("2026-10-01T08:00:00Z")
    assert items[1]["added_at"] == iso_to_epoch("2026-10-02T08:00:00Z")


@respx.mock
async def test_whisparr_never_records_tmdb_id():
    client = ArrClient("Whisparr", base_url="http://whisparr.test:6969", api_key="test-key")
    respx.get("http://whisparr.test:6969/api/v3/movie").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 3,
                    "title": "Sample Adult Entry",
                    "cleanTitle": "sampleadultentry",
                    "year": 2024,
                    "hasFile": False,
                    "monitored": True,
                    "tmdbId": 999,
                    "added": "2026-11-01T10:00:00Z",
                }
            ],
        )
    )
    ok, items = await client.fetch_library_titles_with_status()
    assert ok is True
    assert items[0]["tmdb_id"] == 0


async def test_new_fields_survive_a_sync_and_an_old_table():
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS library_items"))
        await conn.execute(
            text(
                """
                CREATE TABLE library_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    service TEXT NOT NULL,
                    external_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    clean_title TEXT NOT NULL,
                    year INTEGER DEFAULT 0,
                    has_file INTEGER DEFAULT 0,
                    monitored INTEGER DEFAULT 1,
                    updated_at REAL NOT NULL,
                    UNIQUE(service, external_id)
                )
                """
            )
        )
    await lm.ensure_library_mirror_schema(force=True)
    await lm.replace_service_library_items(
        "sonarr",
        [
            {
                "id": 5,
                "title": "Example Show",
                "added_at": 100.0,
                "episode_count": 8,
                "tmdb_id": 9,
            }
        ],
    )
    show = (await lm.get_library_overview_from_mirror())["shows"][0]
    assert (show["added_at"], show["episode_count"], show["tmdb_id"]) == (100.0, 8, 9)


def test_direct_download_uses_the_date_from_qbittorrent():
    merged = lm.merge_qbit_torrents_into_library(
        {"movies": [], "shows": [], "adult": []},
        [{"hash": "a" * 40, "added_on": 1700000000, "name": "Example.Film.2021.1080p", "progress": 1.0}],
    )
    assert merged["movies"][0]["added_at"] == 1700000000.0


def test_unfinished_download_is_noted_on_the_radarr_title():
    overview = {
        "movies": [
            {
                "id": 7,
                "title": "Example Film",
                "clean_title": "examplefilm",
                "year": 2021,
                "has_file": False,
                "monitored": True,
                "poster_url": "/api/media/preview/img/example.jpg?size=w342",
                "tmdb_id": 42,
            }
        ],
        "shows": [],
        "adult": [],
    }
    torrents = [
        {
            "hash": "a" * 40,
            "name": "Example.Film.2021.1080p.WEB-DL",
            "category": "Movies",
            "progress": 0.62,
            "added_on": 1700000000,
        }
    ]
    merged = lm.merge_qbit_torrents_into_library(overview, torrents)
    movie = merged["movies"][0]
    assert (movie["id"], movie["download_id"], movie["download_pct"]) == (7, f"qb:{'a' * 40}", 62)
    assert "progress_pct" not in movie


def test_finished_copy_that_replaces_a_radarr_title_keeps_its_details():
    overview = {
        "movies": [
            {
                "id": 7,
                "title": "Example Film",
                "clean_title": "examplefilm",
                "year": 2021,
                "has_file": False,
                "monitored": True,
                "poster_url": "/api/media/preview/img/example.jpg?size=w342",
                "tmdb_id": 42,
                "episode_count": 3,
            }
        ],
        "shows": [],
        "adult": [],
    }
    torrents = [
        {
            "hash": "b" * 40,
            "name": "Example.Film.2021.1080p.BluRay",
            "category": "Movies",
            "progress": 1.0,
            "added_on": 1700001000,
        }
    ]
    merged = lm.merge_qbit_torrents_into_library(overview, torrents)
    movie = merged["movies"][0]
    assert movie["id"] == f"qb:{'b' * 40}"
    assert movie["poster_url"] == "/api/media/preview/img/example.jpg?size=w342"
    assert movie["tmdb_id"] == 42
    assert movie["episode_count"] == 3


def test_clean_torrent_display_title_strips_edition_and_cut_words():
    assert lm._clean_torrent_display_title("Example.Film.2021.Theatrical.Cut.1080p") == "Example Film"
    assert lm._clean_torrent_display_title("Example.Film.2007.Theatrical.Cut.1080p.BluRay") == "Example Film"
    assert lm._clean_torrent_display_title("Sample.Film.2021.Directors.Cut.2160p.WEB-DL") == "Sample Film"
    assert lm._clean_torrent_display_title("Sample.Film.2021.Director's.Cut.1080p") == "Sample Film"
    assert lm._clean_torrent_display_title("Other.Film.2019.Final.Cut.1080p") == "Other Film"
    assert lm._clean_torrent_display_title("Other.Film.2019.Special.Edition.1080p") == "Other Film"
    assert lm._clean_torrent_display_title("Other.Film.2019.Remastered.1080p") == "Other Film"
    assert lm._clean_torrent_display_title("Special.Ops.2023.1080p.WEB-DL") == "Special Ops"
    assert lm._clean_torrent_display_title("The.Ultimate.Weapon.2020.1080p") == "The Ultimate Weapon"


@pytest.mark.parametrize(
    ("raw_name", "expected"),
    [
        ("The.Final.Cut.2004.1080p", "The Final Cut"),
        ("Final.Cut.2004.1080p", "Final Cut"),
        ("Uncut.Gems.2019.1080p", "Uncut Gems"),
        ("Remastered.2020.1080p", "Remastered"),
        ("Theatrical.2022.1080p", "Theatrical"),
        ("2001.A.Space.Odyssey.1968.Remastered.1080p", "2001 A Space Odyssey"),
    ],
)
def test_edition_words_in_film_names_are_preserved(raw_name, expected):
    assert lm._clean_torrent_display_title(raw_name) == expected


def test_describe_torrent_filters_invalid_and_non_media():
    assert lm.describe_torrent({}) is None
    assert lm.describe_torrent({"hash": "a" * 40, "name": ""}) is None
    assert lm.describe_torrent({"hash": "", "name": "Example.Film.2021.1080p"}) is None
    assert lm.describe_torrent({"hash": "a" * 40, "name": "Some.Game.v1.0", "category": "games"}) is None

    movie = lm.describe_torrent(
        {"hash": "A" * 40, "name": "Example.Film.2021.1080p", "category": "Movies", "progress": 0.5, "added_on": 123}
    )
    assert isinstance(movie, lm.TorrentTitle)
    assert movie.hash == "a" * 40
    assert movie.kind == "movie"
    assert movie.title == "Example Film"
    assert movie.match_key == "examplefilm"
    assert movie.year == 2021
    assert movie.resolution == "1080p"
    assert movie.progress == 0.5
    assert movie.added_at == 123.0

    tv = lm.describe_torrent({"hash": "b" * 40, "name": "Example.Show.S01E02.720p", "category": ""})
    assert tv is not None and tv.kind == "tv"

    adult = lm.describe_torrent({"hash": "c" * 40, "name": "Sample.Title.XXX.1080p", "category": "adult"})
    assert adult is not None and adult.kind == "adult"
    assert arr_mod.iso_to_epoch is iso_to_epoch
