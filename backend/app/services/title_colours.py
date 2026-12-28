"""Pick one readable accent colour per title poster, or a stable set fallback."""

from __future__ import annotations

import asyncio
import colorsys
import contextlib
import hashlib
import math

from backend.app.services.adult_preview import sniff_image_mime
from backend.app.services.media_tool import PHOTO_FORMATS, run_tool

INK = "#141414"
NEUTRAL = "#d8cfc0"
SET_COLOURS = ("#b79be0", "#55b3a6", "#d8cfc0", "#d99e72")
MIN_CONTRAST = 5.5

_SAMPLE_W = 48
_SAMPLE_H = 72
_SAMPLE_BYTES = _SAMPLE_W * _SAMPLE_H * 3
_COLOUR_TIMEOUT_SECONDS = 20.0


def _luminance(hex_colour: str) -> float:
    channels: list[float] = []
    for i in (1, 3, 5):
        v = int(hex_colour[i : i + 2], 16) / 255.0
        channels.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(a: str, b: str) -> float:
    """WCAG relative luminance contrast ratio between two #rrggbb hex colours."""
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def set_colour(name_key: str) -> str:
    """Stable fallback colour from the approved set for a normalised title key."""
    return SET_COLOURS[hashlib.sha256(name_key.encode()).digest()[0] % len(SET_COLOURS)]


def pick_colour(rgb: bytes) -> str:
    """The most common strong hue, made light enough for ink text."""
    bins = [[0.0, 0.0, 0.0, 0.0] for _ in range(24)]
    total, strong = len(rgb) // 3, 0
    for i in range(0, total * 3, 3):
        h, light, s = colorsys.rgb_to_hls(*(v / 255 for v in rgb[i : i + 3]))
        if s < 0.25 or not 0.12 <= light <= 0.92:
            continue
        strong += 1
        b = bins[int(h * 24) % 24]
        b[0] += s
        b[1] += s * math.cos(h * math.tau)
        b[2] += s * math.sin(h * math.tau)
        b[3] += s * s
    if not total or strong < total * 0.05:
        return NEUTRAL
    weight, x, y, squares = max(bins, key=lambda b: b[0])
    hue = math.atan2(y, x) / math.tau % 1
    sat = min(0.85, max(0.45, squares / weight))
    for step in range(50, 96):
        colour = "#" + "".join(f"{round(v * 255):02x}" for v in colorsys.hls_to_rgb(hue, step / 100, sat))
        if contrast(colour, INK) >= MIN_CONTRAST:
            return colour
    return NEUTRAL


async def poster_colour(image: bytes) -> str | None:
    """Decode poster bytes to a 48x72 RGB sample and return one readable colour, or None."""
    image_format = PHOTO_FORMATS.get(sniff_image_mime(image) or "")
    if image_format is None:
        return None
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "1",
        "-protocol_whitelist",
        "pipe",
        "-f",
        image_format,
        "-i",
        "pipe:0",
        "-frames:v",
        "1",
        "-vf",
        f"scale={_SAMPLE_W}:{_SAMPLE_H}",
        "-threads",
        "1",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    rgb = b""
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(_COLOUR_TIMEOUT_SECONDS):
            rgb = await run_tool(args, image)
    if len(rgb) != _SAMPLE_BYTES:
        return None
    return pick_colour(rgb)
