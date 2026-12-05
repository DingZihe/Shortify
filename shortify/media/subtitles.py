"""Subtitles: building an SRT for a cut, and attaching it to the clip.

Two attachment strategies, tried in order: burn the text into the picture (what
people expect from a short), and if this ffmpeg was built without libass, mux
the SRT in as a selectable ``mov_text`` track. A failure to attach subtitles
must never cost the clip itself, so this module is the only place that decides,
and the caller treats a missing caption as acceptable.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

from .tools import MediaError, Tools, ensure_parent, ffmpeg

MAX_LINE = 42


def timestamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _wrap(text: str, width: int = MAX_LINE) -> str:
    words = text.split()
    if not words:
        return ""
    lines = textwrap.wrap(" ".join(words), width=width, break_long_words=False)
    return "\n".join(lines[:2])


def build_srt(
    segments: list[tuple[float, float, str]],
    offset: float,
    duration: float,
) -> str:
    """Render ``segments`` (absolute times) onto a clip timeline.

    Segments are clipped to the clip, shifted by ``offset``, and dropped when
    they end up shorter than a quarter second, which is unreadable anyway.
    """
    blocks: list[str] = []
    for start, end, text in sorted(segments, key=lambda item: item[0]):
        start, end = float(start) - offset, float(end) - offset
        start = max(0.0, start)
        end = min(float(duration), end)
        if end - start < 0.25:
            continue
        body = _wrap(str(text).strip())
        if not body:
            continue
        blocks.append(
            f"{len(blocks) + 1}\n{timestamp(start)} --> {timestamp(end)}\n{body}\n"
        )
    return "\n".join(blocks)


def escape_filter_path(path: Path | str) -> str:
    """Quote a path for use as an ffmpeg filter option.

    Colons separate filter options and backslashes are escapes, so both are
    neutralised; the whole value is single-quoted afterwards.
    """
    text = str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return f"'{text}'"


def burn(
    source: Path | str,
    subtitles: Path | str,
    destination: Path | str,
    tools: Tools,
    *,
    font_size: int = 18,
    timeout: float = 1800.0,
) -> Path:
    destination = ensure_parent(destination)
    style = (
        f"FontSize={font_size},Outline=2,Shadow=0,MarginV=48,"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1"
    )
    ffmpeg(
        tools,
        [
            "-i", str(source),
            "-vf", f"subtitles=filename={escape_filter_path(subtitles)}:force_style='{style}'",
            "-map", "0:v:0",
            "-map", "0:a:0?",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "20",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            str(destination),
        ],
        timeout=timeout,
    )
    return destination


def mux(
    source: Path | str,
    subtitles: Path | str,
    destination: Path | str,
    tools: Tools,
    *,
    timeout: float = 1800.0,
) -> Path:
    destination = ensure_parent(destination)
    ffmpeg(
        tools,
        [
            "-i", str(source),
            "-i", str(subtitles),
            "-map", "0:v:0",
            "-map", "0:a:0?",
            "-map", "1:0",
            "-c:v", "copy",
            "-c:a", "copy",
            "-c:s", "mov_text",
            "-movflags", "+faststart",
            str(destination),
        ],
        timeout=timeout,
    )
    return destination


def attach(
    source: Path | str,
    subtitles: Path | str,
    destination: Path | str,
    tools: Tools,
) -> Path:
    """Burn the SRT in, or mux it softly when this ffmpeg cannot draw text."""
    try:
        return burn(source, subtitles, destination, tools)
    except MediaError:
        return mux(source, subtitles, destination, tools)
