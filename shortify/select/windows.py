"""Grouping transcribed segments into overlapping candidate windows.

A sentence is the smallest unit worth keeping whole, so windows are built by
walking segments rather than by slicing on a fixed clock. The next window
starts before the previous one ended: a moment that straddles a boundary is
then a candidate in at least one window instead of being cut in half.
"""

from __future__ import annotations

from .types import Segment, Window

# Close a window once it has reached this share of the target length, so a long
# segment does not drag a window far past it.
SOFT_FILL = 0.85
# A single segment may not push a window past this multiple of the target.
HARD_CAP = 1.25


def _clean(segments: list[Segment]) -> list[Segment]:
    kept = [s for s in segments if s.text.strip() and s.end > s.start]
    kept.sort(key=lambda s: s.start)
    return kept


def build_windows(
    segments: list[Segment],
    *,
    target: float = 90.0,
    overlap: float = 25.0,
    hard_cap: float = HARD_CAP,
) -> list[Window]:
    """Return candidate windows covering the transcript from end to end.

    ``target`` is the length a window aims for, ``overlap`` how much of the
    previous window it repeats. With no segments there is nothing to build:
    the caller falls back to audio energy.
    """
    items = _clean(segments)
    if not items:
        return []

    windows: list[Window] = []
    index = 0
    while index < len(items):
        start = items[index].start
        end = items[index].end
        last = index
        limit = max(target, 15.0) * max(1.0, hard_cap)
        while last + 1 < len(items) and items[last + 1].end - start <= limit:
            last += 1
            end = items[last].end
            if end - start >= target * SOFT_FILL:
                break

        text = " ".join(items[i].text.strip() for i in range(index, last + 1))
        windows.append(Window(start=round(start, 3), end=round(end, 3), text=text))

        if last >= len(items) - 1:
            break
        # Resume at the first segment starting after the overlap point, and
        # always move forward even when segments are longer than the overlap.
        resume_from = end - max(0.0, overlap)
        candidate = index + 1
        while candidate <= last and items[candidate].start < resume_from:
            candidate += 1
        index = candidate

    return windows
