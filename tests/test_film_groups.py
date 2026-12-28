from backend.app.schemas import SearchResultItem
from backend.app.services.film_groups import group_films


def _item(
    guid: str,
    title: str,
    *,
    category: str = "Movies",
    resolution: str | None = "1080p",
    score: float = 50.0,
    seeders: int = 10,
    season: int | None = None,
    show_key: str | None = None,
) -> SearchResultItem:
    return SearchResultItem(
        guid=guid,
        title=title,
        indexer="MockTracker",
        size=1024**3,
        size_formatted="1.0 GB",
        leechers=2,
        category=category,
        resolution=resolution,
        muuvies_score=score,
        seeders=seeders,
        season=season,
        show_key=show_key,
    )


def test_group_films_groups_by_normalized_name_and_year():
    items = [
        _item("1", "Dune.Part.Two.2024.2160p.WEB-DL.H265-GRP", resolution="2160p", score=92, seeders=100),
        _item("2", "Dune Part Two 2024 1080p BluRay x264-OTH", resolution="1080p", score=80, seeders=40),
        _item("3", "Dune.1984.1080p.BluRay.x264-OLD", resolution="1080p", score=60, seeders=20),
    ]
    groups = group_films(items)
    assert len(groups) == 2
    assert groups[0].title == "Dune Part Two"
    assert groups[0].year == 2024
    assert groups[0].best_resolution == "2160p"
    assert groups[0].total_releases == 2
    assert [r.guid for r in groups[0].results] == ["1", "2"]
    assert groups[1].year == 1984


def test_group_films_skips_adult_games_series_and_yearless_files():
    items = [
        _item("adult", "Adult.Movie.2025.2160p.MP4", category="adult"),
        _item("game", "Great.Game.2025.REPACK-GRP", category="PC/Games"),
        _item("tv", "Great.Show.S01E01.1080p.WEB-DL", category="TV Shows", season=1, show_key="great show"),
        _item("noyear", "Mystery.Release.1080p.WEB-DL", category="Movies"),
        _item("ok", "Good.Film.2021.1080p.BluRay", category="Movies", score=75),
    ]
    groups = group_films(items)
    assert len(groups) == 1
    assert groups[0].title == "Good Film"
    assert groups[0].year == 2021
