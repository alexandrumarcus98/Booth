from backend.app.schemas import SearchResultItem
from backend.app.services.series_groups import group_series


def _item(title: str, guid: str, score: float = 0.5, seeders: int = 10) -> SearchResultItem:
    return SearchResultItem(
        guid=guid,
        title=title,
        category="TV Shows",
        indexer="idx",
        size=1,
        size_formatted="1 B",
        seeders=seeders,
        leechers=0,
        muuvies_score=score,
    )


def test_packs_and_episodes_group_by_show_and_season():
    items = [
        _item("The.Witcher.S01.COMPLETE.1080p", "a"),
        _item("The Witcher S01 2160p WEB-DL", "b"),
        _item("The.Witcher.S02E01.1080p", "c"),
        _item("Dune.2021.BluRay", "movie"),
    ]
    groups = group_series(items)
    assert len(groups) == 1
    g = groups[0]
    assert g.show_key == "the witcher"
    assert g.title == "The Witcher"
    assert g.total_releases == 3
    assert g.best_resolution == "2160p"
    assert [s.season for s in g.seasons] == [1, 2]
    assert {i.guid for i in g.seasons[0].packs} == {"a", "b"}
    assert g.seasons[0].episodes == []
    assert [i.guid for i in g.seasons[1].episodes] == ["c"]


def test_groups_ordered_by_best_score_and_empty_input():
    items = [
        _item("Alpha.S01.1080p", "a1", score=0.2),
        _item("Beta.S01.1080p", "b1", score=0.9),
    ]
    assert [g.show_key for g in group_series(items)] == ["beta", "alpha"]
    assert group_series([]) == []


def test_multi_episode_range_counts_as_pack():
    g = group_series([_item("Show.S01E01-E06.1080p", "x")])[0]
    assert [i.guid for i in g.seasons[0].packs] == ["x"]
