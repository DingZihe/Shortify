"""Turning scored windows into a short, non-repeating list of clips."""

from __future__ import annotations

import re

from .types import Window

# Two clips may share at most this share of the shorter one. The same joke
# delivered twice in a batch is worse than one fewer clip.
DEFAULT_OVERLAP = 0.3

_FILLER_TAIL = re.compile(r"[\s,;:\-]+$")
# A sentence ends at Latin or CJK punctuation. Chinese text has no space after
# the mark, so the mark alone is the boundary.
_SENTENCE_END = re.compile(r"(?<=[.!?。！？；;])")


def overlap_ratio(first: Window, second: Window) -> float:
    shared = min(first.end, second.end) - max(first.start, second.start)
    if shared <= 0:
        return 0.0
    shortest = max(1e-6, min(first.duration, second.duration))
    return shared / shortest


def fit(
    window: Window,
    *,
    min_seconds: float,
    max_seconds: float,
    total: float,
) -> Window:
    """Trim or grow a window to a length a platform will accept.

    Growth is centred on the window, so the moment stays inside it; trimming is
    centred too, for the same reason. The source bounds are respected.
    """
    total = max(max_seconds, float(total))
    start, end = window.start, window.end
    length = end - start

    if length > max_seconds:
        middle = (start + end) / 2
        start, end = middle - max_seconds / 2, middle + max_seconds / 2
    elif length < min_seconds:
        middle = (start + end) / 2
        start, end = middle - min_seconds / 2, middle + min_seconds / 2

    if start < 0:
        end -= start
        start = 0.0
    if end > total:
        start = max(0.0, start - (end - total))
        end = total

    return Window(
        start=round(start, 3),
        end=round(max(start + 0.5, end), 3),
        text=window.text,
        score=window.score,
        relevance=window.relevance,
        reasons=window.reasons,
    )


def short_title(text: str, at: float = 0.0) -> str:
    """A readable label for the clip, from its own words.

    Word truncation suits English; Chinese has no spaces to truncate on, so a
    title without spaces is cut by characters instead (about twenty, which is
    what a phone shows before it wraps).
    """
    cleaned = " ".join(text.split())
    if not cleaned:
        return f"Moment at {int(at) // 60:02d}:{int(at) % 60:02d}"
    first = _SENTENCE_END.split(cleaned)[0]
    first = _FILLER_TAIL.sub("", first).strip(" \"'")

    if " " in first:
        words = first.split()
        if len(words) > 9:
            first = " ".join(words[:9]) + "…"
    elif len(first) > 22:
        first = first[:21].rstrip() + "…"

    if len(first) > 64:
        first = first[:63].rstrip() + "…"
    return first[:1].upper() + first[1:] if first else f"Moment at {at:.0f}s"


def pick(
    windows: list[Window],
    *,
    limit: int,
    min_seconds: float,
    max_seconds: float,
    total: float,
    max_overlap: float = DEFAULT_OVERLAP,
) -> list[Window]:
    """Rank by score and keep the best few that do not repeat each other."""
    if limit <= 0 or not windows:
        return []

    fitted = [
        fit(w, min_seconds=min_seconds, max_seconds=max_seconds, total=total)
        for w in windows
    ]
    fitted.sort(key=lambda w: (-w.score, w.start))

    kept: list[Window] = []
    for window in fitted:
        if all(overlap_ratio(window, other) < max_overlap for other in kept):
            kept.append(window)
            if len(kept) >= limit:
                break

    kept.sort(key=lambda w: w.start)
    return kept
