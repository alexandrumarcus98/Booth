"""Tests for persisted title facts and poster colours refreshed during library sync."""

from __future__ import annotations

import logging

import pytest
from sqlalchemy import text

from backend.app.config import settings
from backend.app.database import engine
from backend.app.services import library_mirror as lm
from backend.app.services import title_facts as tf
from backend.app.services.tmdb import TitleLookup, TmdbLookupError


@pytest.fixture(autouse=True)
async def _clean_tables(monkeypatch):
    monkeypatch.setattr(settings, "TMDB_READ_ONLY_API_KEY", "test-key")
    await lm.ensure_library_mirror_schema(force=True)
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM library_items"))
        await conn.execute(text("DELETE FROM title_facts"))
        await conn.execute(text("DELETE FROM movie_posters"))
    yield


def _lookup_result(tmdb_id: int = 10, title: str = "Example Film", **extra) -> TitleLookup:
    defaults = {
        "tmdb_id": tmdb_id,
        "title": title,
        "year": 2021,
        "runtime_min": 120,
        "director": "Jane Doe",
        "overview": "Full overview text.",
        "poster": "poster.jpg",
        "backdrop": "still.jpg",
    }
    defaults.update(extra)
    return TitleLookup(**defaults)


def test_key_handles_accents_and_empty_names():
    assert tf.title_key("movie", "Părinții", 2020) == ("movie", "parintii", 2020)
    assert tf.title_key("movie", "千と千尋の神隠し", 2001) is None
    assert tf.title_key("movie", "The Example", 2021) == ("movie", "theexample", 2021)


async def test_facts_are_saved_once(monkeypatch):
    calls: list[tuple[str, str, int, int]] = []

    async def fake_lookup(kind, title, year=0, tmdb_id=0):
        calls.append((kind, title, year, tmdb_id))
        return _lookup_result(tmdb_id=42, title=title, runtime_min=118, director="A Director", overview="Summary")

    monkeypatch.setattr(tf, "lookup_title_facts", fake_lookup)
    items = [("movie", {"title": "Example Film", "year": 2021, "tmdb_id": 42})]

    await tf.refresh_title_facts(items)
    await tf.refresh_title_facts(items)
    assert len(calls) == 1

    key = tf.title_key("movie", "Example Film", 2021)
    assert key is not None
    loaded = await tf.load_facts([key])
    facts = loaded[key]
    assert facts.runtime_min == 118
    assert facts.director == "A Director"
    assert facts.overview == "Summary"
    assert await tf.load_facts_by_tmdb("movie", 42) == facts


async def test_at_most_twenty_lookups_per_run(monkeypatch):
    calls = 0

    async def fake_lookup(kind, title, year=0, tmdb_id=0):
        nonlocal calls
        calls += 1
        return _lookup_result(tmdb_id=calls, title=title)

    monkeypatch.setattr(tf, "lookup_title_facts", fake_lookup)
    items = [("movie", {"title": f"Example Film {i}", "year": 2021}) for i in range(25)]

    await tf.refresh_title_facts(items)
    assert calls == 20

    await tf.refresh_title_facts(items)
    assert calls == 25


async def test_not_found_waits_seven_days(monkeypatch):
    calls = 0

    async def fake_lookup(kind, title, year=0, tmdb_id=0):
        nonlocal calls
        calls += 1
        return None

    monkeypatch.setattr(tf, "lookup_title_facts", fake_lookup)
    items = [("movie", {"title": "Obscure Film", "year": 2021})]

    await tf.refresh_title_facts(items)
    assert calls == 1

    async with engine.begin() as conn:
        await conn.execute(text("UPDATE title_facts SET checked_at = checked_at - :s"), {"s": 6 * 86400})
    await tf.refresh_title_facts(items)
    assert calls == 1

    async with engine.begin() as conn:
        await conn.execute(text("UPDATE title_facts SET checked_at = checked_at - :s"), {"s": 2 * 86400 + 60})
    await tf.refresh_title_facts(items)
    assert calls == 2


async def test_outage_keeps_what_was_saved_and_stops(monkeypatch):
    seen: list[str] = []

    async def fake_lookup(kind, title, year=0, tmdb_id=0):
        seen.append(title)
        if len(seen) == 3:
            raise TmdbLookupError("HTTP 503")
        return _lookup_result(tmdb_id=len(seen), title=title)

    monkeypatch.setattr(tf, "lookup_title_facts", fake_lookup)
    items = [("movie", {"title": f"Film {w}", "year": 2021}) for w in ("One", "Two", "Three", "Four")]
    await tf.refresh_title_facts(items)
    assert seen == ["Film One", "Film Two", "Film Three"]

    async with engine.connect() as conn:
        rows = (await conn.execute(text("SELECT name_key FROM title_facts ORDER BY name_key"))).scalars().all()
    assert rows == ["filmone", "filmtwo"]

    async def ok_lookup(kind, title, year=0, tmdb_id=0):
        seen.append(title)
        return _lookup_result(tmdb_id=99, title=title)

    seen.clear()
    monkeypatch.setattr(tf, "lookup_title_facts", ok_lookup)
    await tf.refresh_title_facts(items)
    assert seen == ["Film Three", "Film Four"]


async def test_adult_items_are_never_looked_up(monkeypatch):
    calls: list[str] = []

    async def fake_lookup(kind, title, year=0, tmdb_id=0):
        calls.append(title)
        return _lookup_result(title=title)

    async def fake_poster(title, year):
        calls.append(title)
        return None

    async def no_sync():
        return {}

    async def queue(filter_status="all", force_refresh=False):
        return True, [
            {"hash": "a" * 40, "name": "Clip.One.2025.1080p", "category": "adult-manual", "progress": 1.0},
            {"hash": "b" * 40, "name": "Clip.Two.2025.XXX.1080p", "category": "", "progress": 1.0},
        ]

    await lm.replace_service_library_items("whisparr", [{"id": 1, "title": "Private Whisparr Item", "year": 2025}])
    monkeypatch.setattr(tf, "lookup_title_facts", fake_lookup)
    monkeypatch.setattr(lm, "lookup_movie_poster", fake_poster)
    monkeypatch.setattr(lm, "sync_library_mirror", no_sync)
    monkeypatch.setattr(lm.qb_client, "get_queue_with_status", queue)

    await lm._run_library_sync_step()
    assert calls == []
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT COUNT(*) FROM title_facts"))).scalar() == 0


async def test_colour_is_worked_out_once(monkeypatch):
    async def fake_lookup(kind, title, year=0, tmdb_id=0):
        return _lookup_result(tmdb_id=15, title=title, poster="abc.jpg")

    fetched: list[tuple[str, str]] = []

    async def fake_fetch(filename, size="w780"):
        fetched.append((filename, size))
        return b"\xff\xd8\xff\xe0" + b"\x00" * 32, "image/jpeg"

    async def fake_colour(image):
        return "#ef5d5d"

    monkeypatch.setattr(tf, "lookup_title_facts", fake_lookup)
    monkeypatch.setattr(tf, "fetch_tmdb_image", fake_fetch)
    monkeypatch.setattr(tf, "poster_colour", fake_colour)

    await tf.refresh_title_facts([("movie", {"title": "Example Film", "year": 2021})])
    await tf.refresh_title_colours()
    await tf.refresh_title_colours()

    assert fetched == [("abc.jpg", "w342")]
    key = tf.title_key("movie", "Example Film", 2021)
    assert key is not None
    assert (await tf.load_facts([key]))[key].colour == "#ef5d5d"


async def test_colour_failure_falls_back_and_waits(monkeypatch):
    async def fake_lookup(kind, title, year=0, tmdb_id=0):
        return _lookup_result(tmdb_id=16, title=title, poster="def.jpg")

    calls = 0

    async def fake_fetch(filename, size="w780"):
        return b"\xff\xd8\xff\xe0" + b"\x00" * 32, "image/jpeg"

    async def fake_colour(image):
        nonlocal calls
        calls += 1
        return None

    monkeypatch.setattr(tf, "lookup_title_facts", fake_lookup)
    monkeypatch.setattr(tf, "fetch_tmdb_image", fake_fetch)
    monkeypatch.setattr(tf, "poster_colour", fake_colour)

    await tf.refresh_title_facts([("movie", {"title": "Example Film", "year": 2021})])
    await tf.refresh_title_colours()
    await tf.refresh_title_colours()
    assert calls == 1

    key = tf.title_key("movie", "Example Film", 2021)
    assert key is not None
    assert (await tf.load_facts([key]))[key].colour == ""

    async with engine.begin() as conn:
        await conn.execute(text("UPDATE title_facts SET colour_checked_at = colour_checked_at - :s"), {"s": 8 * 86400})
    await tf.refresh_title_colours()
    assert calls == 2


async def test_a_colour_step_failure_does_not_stop_the_sync(monkeypatch, caplog):
    await lm.replace_service_library_items(
        "radarr",
        [{"id": 1, "title": "Secret Test Title", "year": 2021, "tmdb_id": 17}],
    )

    async def fake_lookup(kind, title, year=0, tmdb_id=0):
        return _lookup_result(tmdb_id=17, title=title, poster="boom.jpg")

    async def fake_fetch(filename, size="w780"):
        return b"\xff\xd8\xff\xe0" + b"\x00" * 32, "image/jpeg"

    async def boom_colour(image):
        raise RuntimeError("ffmpeg crashed")

    async def no_sync():
        return {}

    async def queue(filter_status="all", force_refresh=False):
        return True, []

    monkeypatch.setattr(tf, "lookup_title_facts", fake_lookup)
    monkeypatch.setattr(tf, "fetch_tmdb_image", fake_fetch)
    monkeypatch.setattr(tf, "poster_colour", boom_colour)
    monkeypatch.setattr(lm, "sync_library_mirror", no_sync)
    monkeypatch.setattr(lm.qb_client, "get_queue_with_status", queue)

    with caplog.at_level(logging.INFO):
        await lm._run_library_sync_step()

    assert "Secret Test Title" not in caplog.text
