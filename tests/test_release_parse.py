from backend.app.services.release_parse import ParsedRelease, parse_release


def test_complete_season_pack():
    p = parse_release("Dune.Prophecy.S01.COMPLETE.2160p.MAX.WEB-DL.H265")
    assert p.season == 1
    assert p.episode is None
    assert p.is_pack is True
    assert p.resolution == "2160p"
    assert p.show_key == "dune prophecy"


def test_single_episode():
    p = parse_release("Severance.S02E03.1080p.WEB-DL")
    assert (p.season, p.episode, p.episode_end) == (2, 3, None)
    assert p.is_pack is False
    assert p.resolution == "1080p"
    assert p.show_key == "severance"


def test_multi_episode_range_is_pack():
    p = parse_release("Dune.Prophecy.S01E01-E06.1080p.WEB-DL.DDP5.1")
    assert (p.season, p.episode, p.episode_end) == (1, 1, 6)
    assert p.is_pack is True


def test_movie_has_no_series_fields():
    p = parse_release("Dune.2021.BluRay")
    assert isinstance(p, ParsedRelease)
    assert p.resolution is None
    assert p.season is None and p.episode is None
    assert p.is_pack is False
    assert p.show_key == ""
    assert p.subtitle_langs == ()


def test_4k_and_uhd_map_to_2160p():
    assert parse_release("Movie.2024.UHD.BluRay").resolution == "2160p"
    assert parse_release("Movie 2024 4K HDR").resolution == "2160p"


def test_subtitle_languages_need_a_subs_marker():
    p = parse_release("Movie.2024.2160p.MULTi.SUBS.ENG.FRE")
    assert p.subtitle_langs == ("en", "fr")
    # Audio language tags without a subs marker are not subtitles.
    assert parse_release("Movie.2024.1080p.ENG.FRE").subtitle_langs == ()


def test_show_key_is_spelling_independent():
    a = parse_release("The.Witcher.S03.1080p")
    b = parse_release("The Witcher S03 2160p")
    assert a.show_key == b.show_key == "the witcher"


def test_empty_and_garbage_never_raise():
    assert parse_release("").season is None
    assert parse_release("!!!").show_key == ""


def test_resolution_rank_orders_unknown_last():
    from backend.app.services.release_parse import resolution_rank

    assert resolution_rank("2160p") > resolution_rank("1080p") > resolution_rank("720p") > resolution_rank("480p")
    assert resolution_rank("480p") > resolution_rank(None)


def test_sort_by_resolution_desc_orders_rows():
    from backend.app.services.release_parse import sort_by_resolution_desc

    rows = [
        {"title": "A.1080p", "muuvies_score": 0.9},
        {"title": "B.NoRes", "muuvies_score": 1.0},
        {"title": "C.2160p", "muuvies_score": 0.1},
        {"title": "D.2160p", "muuvies_score": 0.5},
    ]
    sort_by_resolution_desc(rows)
    assert [r["title"][0] for r in rows] == ["D", "C", "A", "B"]
