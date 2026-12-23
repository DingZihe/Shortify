"""Trimming a rendered clip and re-rendering only that clip.

A clip that is almost right — the first two seconds are setup, the last one is
a tangent — should not cost a new job. The source is still in the job folder
right after a render, so the clip can be cut again from it, framed the same way
and captioned from the transcript kept next to the job.

What this cannot do: there is no stored render plan (scene layouts, punch-ins),
so the new clip is framed like the job's framing, not like the old clip's
per-scene decisions. That trade is why the transcript and the framing settings
are kept on the job.
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

from .media.cut import cut
from .media.subtitles import attach, build_srt
from .media.tools import MediaError, Tools
from .media.vertical import compose
from .settings import Settings
from .store import ClipRecord, JobRecord, JobStore
from .transcribe import TRANSCRIPT_FILE, Transcript
from .transcribe import load as load_transcript

MIN_SECONDS = 1.0
MAX_TITLE = 120


class TrimError(ValueError):
    """The requested range cannot be rendered."""


class SourceMissing(RuntimeError):
    """The source is no longer in the job folder."""


def _number(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TrimError(f"{name} must be a number of seconds") from exc
    if not math.isfinite(number):
        raise TrimError(f"{name} must be a finite number of seconds")
    return number


def validate(
    job: JobRecord, start, end, settings: Settings
) -> tuple[float, float]:
    """Check a range against the job and the length band; returns it rounded."""
    start = _number(start, "start")
    end = _number(end, "end")
    if start < 0:
        raise TrimError("start cannot be negative")
    if end <= start:
        raise TrimError("end must be after start")
    duration = end - start
    if duration < MIN_SECONDS:
        raise TrimError(f"the clip must last at least {MIN_SECONDS:.0f} second")
    if duration > settings.clip_max_seconds + 0.6:
        raise TrimError(f"the clip cannot be longer than {settings.clip_max_seconds:.0f}s")
    total = float(job.info.get("duration") or 0.0)
    if total and end > total + 0.6:
        raise TrimError(f"end is past the end of the source ({total:.1f}s)")
    return round(start, 3), round(end, 3)


def _clean_title(title: str) -> str:
    text = " ".join((title or "").split())
    text = "".join(character for character in text if character.isprintable())
    return text[:MAX_TITLE]


def trim(
    job: JobRecord,
    store: JobStore,
    clip: ClipRecord,
    *,
    start,
    end,
    title: str = "",
    settings: Settings,
    tools: Tools,
) -> ClipRecord:
    """Render ``start``-``end`` of the source into the clip's own file."""
    start, end = validate(job, start, end, settings)
    if not job.source_path:
        raise SourceMissing("the source is gone from the job folder")
    source = store.file(job.id, job.source_path)
    if source is None or not source.exists():
        raise SourceMissing("the source is gone from the job folder")

    directory = store.dir(job.id)
    stem = Path(clip.filename).stem
    temporary_cut = directory / f".trim_{clip.index:02d}_cut.mp4"
    temporary_framed = directory / f".trim_{clip.index:02d}.mp4"
    temporary_captioned = directory / f".trim_{clip.index:02d}_sub.mp4"
    duration = round(end - start, 3)
    transcript: Transcript | None = load_transcript(directory / TRANSCRIPT_FILE)

    try:
        cut(source, temporary_cut, start, end, tools)
        compose(
            temporary_cut,
            temporary_framed,
            tools,
            mode=job.render_mode or settings.render_mode,
            width=settings.width,
            height=settings.height,
        )
        rendered = temporary_framed

        subtitles_name = clip.subtitles
        if settings.subtitles and transcript is not None:
            lines = [
                (segment.start, segment.end, segment.text)
                for segment in transcript.segments
                if segment.end > start and segment.start < end
            ]
            body = build_srt(lines, offset=start, duration=duration)
            if body.strip():
                subtitles_name = subtitles_name or f"{stem}.srt"
                subtitles_path = directory / subtitles_name
                subtitles_path.write_text(body, encoding="utf-8")
                attach(rendered, subtitles_path, temporary_captioned, tools)
                rendered = temporary_captioned

        transcript_name = clip.transcript
        if transcript is not None:
            words = " ".join(
                segment.text.strip()
                for segment in transcript.segments
                if segment.end > start and segment.start < end
            ).strip()
            if words:
                transcript_name = transcript_name or f"{stem}.txt"
                (directory / transcript_name).write_text(words, encoding="utf-8")

        rendered.replace(directory / clip.filename)
    finally:
        for leftover in (temporary_cut, temporary_framed, temporary_captioned):
            leftover.unlink(missing_ok=True)

    updated = replace(
        clip,
        start=start,
        end=end,
        title=_clean_title(title) or clip.title,
        subtitles=subtitles_name,
        transcript=transcript_name,
    )
    clips = [updated if item.index == clip.index else item for item in job.clips]
    store.update(job.id, clips=clips)
    return updated


__all__ = ["MediaError", "SourceMissing", "TrimError", "trim", "validate"]
