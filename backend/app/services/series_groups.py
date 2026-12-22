"""Group parsed series releases as show -> season -> packs/episodes (Netflix-style)."""

from __future__ import annotations

from backend.app.schemas import SearchResultItem, SeriesGroup, SeriesSeasonGroup
from backend.app.services.release_parse import resolution_rank


def _score(item: SearchResultItem) -> float:
    if item.muuvies_score is not None:
        return float(item.muuvies_score)
    return float(item.quality_score or 0)


def group_series(items: list[SearchResultItem]) -> list[SeriesGroup]:
    """Group releases that parsed a season; items without one (movies, games) are skipped."""
    shows: dict[str, list[SearchResultItem]] = {}
    for item in items:
        if item.season is None or not item.show_key:
            continue
        shows.setdefault(item.show_key, []).append(item)

    groups: list[tuple[float, SeriesGroup]] = []
    for show_key, rows in shows.items():
        by_season: dict[int, SeriesSeasonGroup] = {}
        for row in sorted(rows, key=_score, reverse=True):
            season = int(row.season or 0)
            bucket = by_season.setdefault(season, SeriesSeasonGroup(season=season))
            (bucket.packs if row.is_pack else bucket.episodes).append(row)
        best_res = max((r.resolution for r in rows), key=resolution_rank, default=None)
        group = SeriesGroup(
            show_key=show_key,
            title=show_key.title(),
            best_resolution=best_res if resolution_rank(best_res) else None,
            seasons=[by_season[n] for n in sorted(by_season)],
            total_releases=len(rows),
        )
        groups.append((max(_score(r) for r in rows), group))
    groups.sort(key=lambda pair: pair[0], reverse=True)
    return [g for _score_value, g in groups]
