"""Tests for TMDB title facts lookup (runtime, director, overview, poster, backdrop)."""

from __future__ import annotations

import httpx
import pytest
import respx

from backend.app.config import settings
from backend.app.services import http_clients
from backend.app.services import tmdb as tmdb_mod

MOVIE_SEARCH = "https://api.themoviedb.org/3/search/movie"
TV_SEARCH = "https://api.themoviedb.org/3/search/tv"
MOVIE_DETAIL = "https://api.themoviedb.org/3/movie/{id}"
TV_DETAIL = "https://api.themoviedb.org/3/tv/{id}"


@pytest.fixture(autouse=True)
async def _clean_state(monkeypatch):
    await http_clients.close_http_clients()
    tmdb_mod.clear_tmdb_caches()
    monkeypatch.setattr(settings, "TMDB_READ_ONLY_API_KEY", "test-key")
    yield
    await http_clients.close_http_clients()


def _movie_hit(tmdb_id: int, title: str, year: int, **extra) -> dict:
    return {"id": tmdb_id, "title": title, "release_date": f"{year}-05-01", "poster_path": "/p.jpg", **extra}


def _tv_hit(tmdb_id: int, name: str, year: int, **extra) -> dict:
    return {"id": tmdb_id, "name": name, "first_air_date": f"{year}-09-01", "poster_path": "/p.jpg", **extra}


def _movie_detail(tmdb_id: int = 11, **extra) -> dict:
    return {
        "id": tmdb_id,
        "title": "Example Film",
        "release_date": "2021-05-01",
        "runtime": 121,
        "overview": "A" * 400,
        "poster_path": "/poster.jpg",
        "backdrop_path": "/still.jpg",
        "adult": False,
        "credits": {"crew": [{"job": "Director", "name": "Jane Doe"}, {"job": "Writer", "name": "Other"}]},
        **extra,
    }


@respx.mock
async def test_known_id_skips_the_search():
    search_route = respx.get(MOVIE_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))
    detail_route = respx.get(MOVIE_DETAIL.format(id=11)).mock(return_value=httpx.Response(200, json=_movie_detail(11)))

    facts = await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021, tmdb_id=11)
    assert search_route.call_count == 0
    assert detail_route.call_count == 1
    req = detail_route.calls[0].request
    assert req.url.params.get("append_to_response") == "credits"
    assert req.url.params.get("language") == "en-US"
    assert facts == tmdb_mod.TitleLookup(
        tmdb_id=11,
        title="Example Film",
        year=2021,
        runtime_min=121,
        director="Jane Doe",
        overview="A" * 400,
        poster="poster.jpg",
        backdrop="still.jpg",
    )


@respx.mock
@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["A Person", "B Person"], "A Person and B Person"),
        (["A Person", "B Person", "C Person"], "A Person, B Person and C Person"),
    ],
)
async def test_two_directors_are_joined(names, expected):
    crew = [{"job": "Director", "name": n} for n in names]
    respx.get(MOVIE_DETAIL.format(id=12)).mock(
        return_value=httpx.Response(200, json=_movie_detail(12, credits={"crew": crew}))
    )
    facts = await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021, tmdb_id=12)
    assert facts is not None
    assert facts.director == expected


@respx.mock
@pytest.mark.parametrize(("found_year", "matched"), [(2022, True), (1984, False)])
async def test_year_must_be_within_one(found_year, matched):
    respx.get(MOVIE_SEARCH).mock(
        return_value=httpx.Response(200, json={"results": [_movie_hit(21, "Example Film", found_year)]})
    )
    respx.get(MOVIE_DETAIL.format(id=21)).mock(
        return_value=httpx.Response(200, json=_movie_detail(21, release_date=f"{found_year}-05-01"))
    )
    facts = await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021)
    assert (facts is not None) is matched


@respx.mock
async def test_near_name_is_not_a_match():
    respx.get(MOVIE_SEARCH).mock(
        return_value=httpx.Response(200, json={"results": [_movie_hit(31, "Example Film: The Sequel", 2021)]})
    )
    assert await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021) is None


@respx.mock
async def test_film_without_year_or_id_is_never_searched():
    route = respx.get(MOVIE_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))
    assert await tmdb_mod.lookup_title_facts("movie", "Example Film", 0, tmdb_id=0) is None
    assert route.call_count == 0


@respx.mock
async def test_show_without_year_needs_a_single_exact_match():
    search = respx.get(TV_SEARCH).mock(
        return_value=httpx.Response(200, json={"results": [_tv_hit(41, "Example Show", 2020)]})
    )
    respx.get(TV_DETAIL.format(id=41)).mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 41,
                "name": "Example Show",
                "first_air_date": "2020-09-01",
                "overview": "Show overview",
                "poster_path": "/s.jpg",
                "backdrop_path": "/b.jpg",
                "adult": False,
            },
        )
    )
    facts = await tmdb_mod.lookup_title_facts("tv", "Example Show", 0)
    assert facts is not None and facts.tmdb_id == 41

    search.mock(
        return_value=httpx.Response(
            200,
            json={"results": [_tv_hit(41, "Example Show", 2020), _tv_hit(42, "Example Show", 2015)]},
        )
    )
    assert await tmdb_mod.lookup_title_facts("tv", "Example Show", 0) is None


@respx.mock
async def test_show_has_no_director_or_runtime():
    respx.get(TV_DETAIL.format(id=51)).mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 51,
                "name": "Example Show",
                "first_air_date": "2022-01-01",
                "episode_run_time": [52],
                "overview": "Text",
                "poster_path": "/p.jpg",
                "backdrop_path": "/b.jpg",
                "adult": False,
                "credits": {"crew": [{"job": "Director", "name": "Someone"}]},
            },
        )
    )
    facts = await tmdb_mod.lookup_title_facts("tv", "Example Show", 2022, tmdb_id=51)
    assert facts is not None
    assert facts.director == ""
    assert facts.runtime_min == 0


@respx.mock
async def test_adult_results_and_adult_names_are_refused():
    detail = respx.get(MOVIE_DETAIL.format(id=61)).mock(
        return_value=httpx.Response(200, json=_movie_detail(61, adult=True))
    )
    assert await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021, tmdb_id=61) is None
    assert detail.call_count == 1

    search = respx.get(MOVIE_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))
    detail2 = respx.get(MOVIE_DETAIL.format(id=62)).mock(return_value=httpx.Response(200, json=_movie_detail(62)))
    assert await tmdb_mod.lookup_title_facts("movie", "Studio Title XXX", 2024, tmdb_id=0) is None
    assert await tmdb_mod.lookup_title_facts("movie", "Studio Title XXX", 2024, tmdb_id=62) is None
    assert await tmdb_mod.lookup_title_facts("movie", "Studio_XXX_2024", 2024, tmdb_id=62) is None
    assert tmdb_mod.is_blocked_adult_query("Example Title", "porn") is True
    assert tmdb_mod.is_blocked_adult_query("Studio_XXX_2024", "movies") is True
    assert search.call_count == 0
    assert detail2.call_count == 0


@respx.mock
@pytest.mark.parametrize("reply", [httpx.Response(429), httpx.Response(500), httpx.ReadTimeout("slow")])
async def test_outage_raises(reply):
    respx.get(MOVIE_SEARCH).mock(side_effect=[reply])
    with pytest.raises(tmdb_mod.TmdbLookupError):
        await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021)

    respx.get(MOVIE_DETAIL.format(id=71)).mock(side_effect=[reply])
    with pytest.raises(tmdb_mod.TmdbLookupError):
        await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021, tmdb_id=71)


@respx.mock
async def test_details_404_returns_none():
    respx.get(MOVIE_DETAIL.format(id=72)).mock(return_value=httpx.Response(404))
    assert await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021, tmdb_id=72) is None


async def test_no_key_raises(monkeypatch):
    monkeypatch.setattr(settings, "TMDB_READ_ONLY_API_KEY", "")
    with pytest.raises(tmdb_mod.TmdbLookupError):
        await tmdb_mod.lookup_title_facts("movie", "Example Film", 2021, tmdb_id=11)
