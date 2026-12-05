"""Composing a 9:16 frame out of a landscape source.

Three ways to fill a vertical frame, in ``filter_complex`` form:

``blur``  the whole source fitted to the width, over a blurred, oversized copy
          of itself filling the rest of the frame. Nothing is cropped.
``crop``  the source scaled until it covers the frame, with the sides cut off.
``pad``   the whole source fitted inside the frame, letterboxed in black.

All three keep audio untouched and end in ``yuv420p``, which is what the
players on every social platform expect.
"""

from __future__ import annotations

from pathlib import Path

from .tools import Tools, ensure_parent, ffmpeg

MODES = ("blur", "crop", "pad")

BLUR_RADIUS = 24


def _even(value: int) -> int:
    return max(2, value - (value % 2))


def graph(mode: str, width: int, height: int) -> str:
    """The ``filter_complex`` body, from ``[0:v]`` to ``[v]``."""
    w, h = _even(width), _even(height)
    if mode == "crop":
        return (
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},setsar=1,format=yuv420p[v]"
        )
    if mode == "pad":
        return (
            f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"setsar=1,format=yuv420p[v]"
        )
    if mode != "blur":
        raise ValueError(f"unknown render mode: {mode}")
    # The foreground is scaled to the frame width and kept even in height, so
    # the overlay offset is a whole pixel and the pair stays aligned.
    return (
        f"[0:v]split=2[backdrop][foreground];"
        f"[backdrop]scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},boxblur=luma_radius={BLUR_RADIUS}:luma_power=2[soft];"
        f"[foreground]scale={w}:-2[sharp];"
        f"[soft][sharp]overlay=(W-w)/2:(H-h)/2:shortest=1,"
        f"setsar=1,format=yuv420p[v]"
    )


def compose(
    source: Path | str,
    destination: Path | str,
    tools: Tools,
    *,
    mode: str = "blur",
    width: int = 1080,
    height: int = 1920,
    crf: int = 20,
    preset: str = "veryfast",
    timeout: float = 1800.0,
) -> Path:
    destination = ensure_parent(destination)
    ffmpeg(
        tools,
        [
            "-i", str(source),
            "-filter_complex", graph(mode, width, height),
            "-map", "[v]",
            "-map", "0:a:0?",
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", str(crf),
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            str(destination),
        ],
        timeout=timeout,
    )
    return destination
