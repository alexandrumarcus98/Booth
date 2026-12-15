"""Parse resolution, season/episode and subtitle hints out of a release name."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from backend.app.services.search_scoring import (
    _NON_ALNUM_RE,
    _RES_480_RE,
    _RES_720_RE,
    _RES_1080_RE,
    _RES_2160_RE,
    _to_ascii_lower,
)

_SEASON_EP_RE = re.compile(
    r"\bs(?P<season>\d{1,2})(?:[ ._-]?e(?P<ep>\d{1,3})(?:[ ._-]?(?:-|to)?[ ._-]?e?(?P<ep_end>\d{1,3}))?)?\b",
    re.IGNORECASE,
)
_SEASON_WORD_RE = re.compile(r"\bseason[ ._-]?(?P<season>\d{1,2})\b", re.IGNORECASE)
_PACK_WORD_RE = re.compile(r"\b(?:complete|full[ ._-]?season|season[ ._-]?pack|batch)\b", re.IGNORECASE)
_SUBS_MARKER_RE = re.compile(r"\b(?:subs?|subbed|multi[ ._-]?subs?|msubs?|esubs?)\b", re.IGNORECASE)

_LANG_CODES = {
    "eng": "en",
    "en": "en",
    "fre": "fr",
    "fra": "fr",
    "fr": "fr",
    "ger": "de",
    "deu": "de",
    "de": "de",
    "spa": "es",
    "es": "es",
    "ita": "it",
    "it": "it",
    "por": "pt",
    "pt": "pt",
    "rus": "ru",
    "ru": "ru",
    "jpn": "ja",
    "jap": "ja",
    "kor": "ko",
    "chi": "zh",
    "zho": "zh",
    "dut": "nl",
    "nld": "nl",
    "pol": "pl",
    "rum": "ro",
    "ron": "ro",
    "swe": "sv",
    "nor": "no",
    "dan": "da",
    "fin": "fi",
    "tur": "tr",
    "ara": "ar",
    "heb": "he",
    "hun": "hu",
    "cze": "cs",
    "ces": "cs",
    "gre": "el",
    "ell": "el",
}
_LANG_TOKEN_RE = re.compile(r"[a-z]{2,3}")


@dataclass(frozen=True)
class ParsedRelease:
    resolution: str | None
    season: int | None
    episode: int | None
    episode_end: int | None
    is_pack: bool
    subtitle_langs: tuple[str, ...]
    show_key: str


def _resolution(text: str) -> str | None:
    if _RES_2160_RE.search(text):
        return "2160p"
    if _RES_1080_RE.search(text):
        return "1080p"
    if _RES_720_RE.search(text):
        return "720p"
    if _RES_480_RE.search(text):
        return "480p"
    return None


def _subtitle_langs(text: str) -> tuple[str, ...]:
    if not _SUBS_MARKER_RE.search(text):
        return ()
    found: list[str] = []
    for tok in _LANG_TOKEN_RE.findall(_to_ascii_lower(text)):
        code = _LANG_CODES.get(tok)
        if code and code not in found:
            found.append(code)
    return tuple(found)


def _show_key(text: str, season_start: int) -> str:
    head = text[:season_start]
    cleaned = _NON_ALNUM_RE.sub(" ", _to_ascii_lower(head)).strip()
    # Drop a trailing release year ("show 2024 s01").
    return re.sub(r"\s(?:19|20)\d{2}$", "", cleaned)


def parse_release(title: str) -> ParsedRelease:
    text = (title or "").replace("_", " ")
    resolution = _resolution(text)
    langs = _subtitle_langs(text)

    match = _SEASON_EP_RE.search(text)
    word = None if match else _SEASON_WORD_RE.search(text)
    hit = match or word
    if hit is None:
        return ParsedRelease(resolution, None, None, None, False, langs, "")

    season = int(hit.group("season"))
    episode = episode_end = None
    if match is not None and match.group("ep"):
        episode = int(match.group("ep"))
        if match.group("ep_end") and int(match.group("ep_end")) > episode:
            episode_end = int(match.group("ep_end"))
    is_pack = episode is None or episode_end is not None or bool(_PACK_WORD_RE.search(text))
    if episode is not None and episode_end is None:
        is_pack = bool(_PACK_WORD_RE.search(text))
    return ParsedRelease(resolution, season, episode, episode_end, is_pack, langs, _show_key(text, hit.start()))


_RESOLUTION_RANK = {"480p": 1, "720p": 2, "1080p": 3, "2160p": 4}


def resolution_rank(resolution: str | None) -> int:
    """Higher is sharper; unknown resolutions rank 0 so they sort last."""
    return _RESOLUTION_RANK.get(resolution or "", 0)


def _score_of(row: dict[str, Any]) -> float:
    value = row.get("muuvies_score")
    if value is None:
        value = row.get("quality_score")
    return float(value or 0)


def sort_by_resolution_desc(rows: list[dict[str, Any]]) -> None:
    """In place: highest resolution first, then quality score."""
    rows.sort(
        key=lambda r: (
            resolution_rank(parse_release(str(r.get("title") or "")).resolution),
            _score_of(r),
        ),
        reverse=True,
    )
