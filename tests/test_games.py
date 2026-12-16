from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.app.services.search_scoring import _compute_wsm_components, _normalize_category_bucket


def test_category_bucket_recognises_games():
    assert _normalize_category_bucket("Games") == "games"
    assert _normalize_category_bucket("PC/Games") == "games"
    assert _normalize_category_bucket("Other", {"category_id": 4050}) == "games"
    assert _normalize_category_bucket("Movies") == "movie"


def test_game_size_and_iso_are_not_penalised_like_movies():
    game = {
        "title": "Dune.Spice.Wars.Complete.Edition.v2.4-RUNE.ISO",
        "size": 20 * 1024**3,
        "seeders": 100,
        "leechers": 5,
        "indexer": "Knaben",
        "magnet_url": "magnet:?xt=urn:btih:AA",
        "category_id": 4050,
    }
    as_game = _compute_wsm_components(game, 1.0, "Games")
    as_movie = _compute_wsm_components(game, 1.0, "Movies")
    assert as_game > as_movie
    assert as_game > 0.7


@pytest.mark.asyncio
async def test_games_category_queries_prowlarr_category_4000(monkeypatch):
    from backend.app.services.prowlarr import ProwlarrClient

    client = ProwlarrClient()
    seen_params: list[dict] = []

    async def fake_get(url, headers=None, params=None, timeout=None):  # noqa: ASYNC109
        resp = MagicMock()
        resp.status_code = 200
        if url.endswith("/api/v1/indexer"):
            resp.json.return_value = [
                {"id": 1, "name": "GameIdx", "enable": True, "capabilities": {"categories": [{"id": 4000}]}},
                {"id": 2, "name": "MovieIdx", "enable": True, "capabilities": {"categories": [{"id": 2000}]}},
            ]
            return resp
        if url.endswith("/api/v1/indexerstatus"):
            resp.json.return_value = []
            return resp
        seen_params.append(dict(params or {}))
        resp.json.return_value = [
            {
                "guid": "g-1",
                "title": "Starfall.Protocol.v2.1.Repack",
                "categories": [{"id": 4050, "name": "PC/Games"}],
                "indexer": "GameIdx",
                "size": 64_000_000_000,
                "seeders": 40,
                "leechers": 2,
                "infoHash": "AABB",
                "magnetUrl": "magnet:?xt=urn:btih:AABB",
            }
        ]
        return resp

    mock_http = MagicMock()
    mock_http.get = AsyncMock(side_effect=fake_get)
    monkeypatch.setattr("backend.app.services.prowlarr.get_search_client", lambda: mock_http)

    results = await client.search("starfall", category="Games", vault_unlocked=False)
    assert [r["guid"] for r in results] == ["g-1"]
    assert results[0]["is_adult"] is False
    assert seen_params, "no search request was made"
    assert {p.get("indexerIds") for p in seen_params} == {1}
    assert all(4000 in (p.get("categories") or []) for p in seen_params)


def test_release_cache_category_filter_keeps_games_in_their_own_tab():
    from backend.app.services.release_cache import _matches_category_filter

    game = {"title": "Starfall.Protocol", "category": "PC/Games", "category_id": 4050}
    movie = {"title": "Dune.2021", "category": "Movies", "category_id": 2040}
    assert _matches_category_filter(game, "games") is True
    assert _matches_category_filter(movie, "games") is False
    assert _matches_category_filter(game, "all") is False
    assert _matches_category_filter(movie, "all") is True
    assert _matches_category_filter(game, "movies") is False
