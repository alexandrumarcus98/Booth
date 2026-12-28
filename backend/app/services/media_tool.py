"""Safe subprocess runner for ffmpeg and ffprobe."""

from __future__ import annotations

import asyncio
import contextlib

PHOTO_FORMATS: dict[str, str] = {
    "image/jpeg": "jpeg_pipe",
    "image/png": "png_pipe",
    "image/webp": "webp_pipe",
}

# If the container runs out of memory, the kernel should stop the video tool and not the app.
_TOOL_WRAPPER = 'echo 1000 2>/dev/null >/proc/self/oom_score_adj; exec nice -n 10 "$@"'


async def run_tool(args: list[str], stdin: bytes = b"") -> bytes:
    """Run ffprobe/ffmpeg and return stdout. The process never outlives this call."""
    proc = await asyncio.create_subprocess_exec(
        "sh",
        "-c",
        _TOOL_WRAPPER,
        "sh",
        *args,
        stdin=asyncio.subprocess.PIPE if stdin else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await proc.communicate(stdin or None)
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    return out
