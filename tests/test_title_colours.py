"""Tests for poster colour extraction and set fallback colours."""

from __future__ import annotations

import shutil

import pytest
from hypothesis import given
from hypothesis import strategies as st

from backend.app.services import title_colours as tc
from backend.app.services.title_colours import (
    INK,
    NEUTRAL,
    SET_COLOURS,
    contrast,
    pick_colour,
    poster_colour,
    set_colour,
)


@given(st.binary(max_size=3 * 600))
def test_every_colour_is_readable(rgb):
    assert contrast(pick_colour(rgb), INK) >= 5.5


@pytest.mark.parametrize(
    ("pixel", "expected"),
    [
        ((200, 20, 20), "#ef5d5d"),
        ((20, 30, 200), "#7d84f2"),
        ((232, 171, 31), "#e7a818"),
        ((255, 255, 255), NEUTRAL),
        ((0, 0, 0), NEUTRAL),
        ((128, 128, 128), NEUTRAL),
    ],
)
def test_plain_pictures(pixel, expected):
    assert pick_colour(bytes(pixel) * 3456) == expected


def test_a_tiny_logo_does_not_colour_a_white_poster():
    red, white = bytes((200, 20, 20)), bytes((250, 250, 250))
    assert pick_colour(red * 4 + white * 96) == NEUTRAL
    assert pick_colour(red * 6 + white * 94) == "#ef5d5d"


def test_set_colour_never_changes_for_a_name():
    assert [set_colour(n) for n in ("metropolis", "lesvampires", "parintii")] == [
        "#b79be0",
        "#55b3a6",
        "#d99e72",
    ]
    assert set_colour("") in SET_COLOURS


async def test_unreadable_poster_gives_none(monkeypatch):
    called = False

    async def fake_run(args, stdin=b""):
        nonlocal called
        called = True
        return b""

    monkeypatch.setattr(tc, "run_tool", fake_run)
    assert await poster_colour(b"<html>") is None
    assert called is False

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 128
    assert await poster_colour(jpeg) is None
    assert called is True

    async def short_run(args, stdin=b""):
        return b"\x00" * 100

    monkeypatch.setattr(tc, "run_tool", short_run)
    assert await poster_colour(jpeg) is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
async def test_real_picture():
    jpeg = await tc.run_tool(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=#c81414:s=342x513",
            "-frames:v",
            "1",
            "-f",
            "mjpeg",
            "pipe:1",
        ]
    )
    colour = await poster_colour(jpeg)
    assert colour is not None
    assert contrast(colour, INK) >= 5.5
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    assert r > g and r > b
