"""Group parsed film releases by normalized title and year across all search results."""

from __future__ import annotations

import re

from backend.app.ai_assistant import is_adult_item
from backend.app.schemas import FilmGroup, SearchResultItem
from backend.app.services.arr_client import _clean_release_title
from backend.app.services.release_parse import resolution_rank
from backend.app.services.title_facts import title_key

_YEAR_SUFFIX_RE = re.compile(r"\s+(?:19|20)\d{2}$")


def _score(item: SearchResultItem) -> float:
    if item.muuvies_score is not None:
        return float(item.muuvies_score)
    return float(item.quality_score or 0)


def _is_game_item(item: SearchResultItem) -> bool:
    return "game" in (item.category or "").strip().lower()


def _parse_film_identity(raw_title: str) -> tuple[str, str, int] | None:
    """Return `(film_key, display_title, year)` for a movie release, or None if ambiguous."""
    cleaned, year = _clean_release_title(raw_title)
    if not cleaned or not year:
        return None
    display = _YEAR_SUFFIX_RE.sub("", cleaned).strip()
    if len(display) < 2:
        return None
    key = title_key("movie", display, int(year))
    if key is None:
        return None
    return f"{key[1]}:{key[2]}", display, key[2]


def group_films(items: list[SearchResultItem]) -> list[FilmGroup]:
    """Group non-adult, non-game movie releases by normalized name and year.

    Series releases (parsed `season`), adult rows, games, and releases without a clear
    title + year are skipped so they stay in "Files without a title".
    """
    buckets: dict[str, tuple[str, int, list[SearchResultItem]]] = {}
    for item in items:
        if item.season is not None or item.show_key:
            continue
        if is_adult_item(item.model_dump()):
            continue
        if _is_game_item(item):
            continue
        parsed = _parse_film_identity(item.title)
        if parsed is None:
            continue
        film_key, display, year = parsed
        if film_key in buckets:
            buckets[film_key][2].append(item)
        else:
            buckets[film_key] = (display, year, [item])

    groups: list[tuple[float, FilmGroup]] = []
    for film_key, (display, year, rows) in buckets.items():
        sorted_rows = sorted(rows, key=lambda r: (_score(r), int(r.seeders or 0)), reverse=True)
        best_res = max((r.resolution for r in sorted_rows), key=resolution_rank, default=None)
        group = FilmGroup(
            film_key=film_key,
            title=display,
            year=year,
            best_resolution=best_res if resolution_rank(best_res) else None,
            total_releases=len(sorted_rows),
            results=sorted_rows,
        )
        groups.append((max(_score(r) for r in sorted_rows), group))

    groups.sort(key=lambda pair: pair[0], reverse=True)
    return [g for _score_value, g in groups]
