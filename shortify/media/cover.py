"""A cover frame, pulled out of a finished clip.

Publishing wants an image next to the video, and the platform will make a bad
one from the first frame. Taking a frame a third of the way in usually lands on
a face or on what the clip is about.
"""

from __future__ import annotations

from pathlib import Path

from .tools import Tools, ensure_parent, ffmpeg

DEFAULT_AT = 0.35
DEFAULT_WIDTH = 720


def grab(
    source: Path | str,
    destination: Path | str,
    tools: Tools,
    *,
    duration: float | None = None,
    at: float = DEFAULT_AT,
    width: int = DEFAULT_WIDTH,
    timeout: float = 120.0,
) -> Path:
    """Write one JPEG frame of ``source``; raises when the frame cannot be read."""
    destination = ensure_parent(destination)
    moment = max(0.0, float(duration or 0.0) * at)
    ffmpeg(
        tools,
        [
            "-ss", f"{moment:.3f}",
            "-i", str(source),
            "-frames:v", "1",
            "-vf", f"scale={int(width)}:-2",
            "-q:v", "3",
            str(destination),
        ],
        timeout=timeout,
    )
    if not destination.exists() or destination.stat().st_size == 0:
        raise FileNotFoundError("no frame was written")
    return destination
