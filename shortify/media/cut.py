"""Cutting and audio extraction."""

from __future__ import annotations

from pathlib import Path

from .tools import Tools, ensure_parent, ffmpeg

CUT_PRESET = "veryfast"
CUT_CRF = 20


def cut(
    source: Path | str,
    destination: Path | str,
    start: float,
    end: float,
    tools: Tools,
    *,
    preset: str = CUT_PRESET,
    crf: int = CUT_CRF,
    timeout: float = 1800.0,
) -> Path:
    """Write ``source[start:end]`` to ``destination`` as an H.264/AAC mp4.

    The source is re-encoded rather than stream-copied: keyframes rarely line up
    with a moment someone picked, and a copy would give a clip that starts a
    second or two early with a frozen first frame.
    """
    start = max(0.0, float(start))
    length = max(0.1, float(end) - start)
    destination = ensure_parent(destination)
    ffmpeg(
        tools,
        [
            "-ss", f"{start:.3f}",
            "-i", str(source),
            "-t", f"{length:.3f}",
            "-map", "0:v:0",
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


def extract_audio(
    source: Path | str,
    destination: Path | str,
    tools: Tools,
    *,
    sample_rate: int = 16000,
    timeout: float = 1800.0,
) -> Path:
    """Decode the audio track to mono PCM. Raises when there is no audio."""
    destination = ensure_parent(destination)
    ffmpeg(
        tools,
        [
            "-i", str(source),
            "-vn",
            "-ac", "1",
            "-ar", str(sample_rate),
            "-f", "wav",
            str(destination),
        ],
        timeout=timeout,
    )
    return destination
