"""Choosing moments from loudness, for footage with no usable speech.

Live music, game captures and muted microphones have no transcript to rank, so
the selector listens instead: RMS loudness per tenth of a second, smoothed,
then peaks far apart enough to become separate clips. It is a crude signal, but
a reliable one, and it keeps short clips working on material the text path
cannot help with.
"""

from __future__ import annotations

import wave
from array import array
from pathlib import Path

from .types import Window

FRAME_SECONDS = 0.1
# A peak must reach this share of the loud part of the recording.
PEAK_THRESHOLD = 0.35
SMOOTHING = 3


def levels(path: Path | str, frame_seconds: float = FRAME_SECONDS) -> tuple[list[float], float]:
    """RMS loudness per frame, and the frame length actually used."""
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        if width != 2:
            raise ValueError(f"expected 16-bit audio, got {width * 8}-bit")
        frames = handle.getnframes()
        raw = handle.readframes(frames)

    samples = array("h")
    samples.frombytes(raw)
    if channels > 1:
        samples = array("h", samples[::channels])

    frame = max(1, int(rate * frame_seconds))
    out: list[float] = []
    for start in range(0, len(samples), frame):
        chunk = samples[start:start + frame]
        if not chunk:
            break
        energy = sum(value * value for value in chunk) / len(chunk)
        out.append(energy ** 0.5)
    return out, frame / float(rate)


def _smooth(values: list[float], size: int = SMOOTHING) -> list[float]:
    if size <= 1 or len(values) < size:
        return values
    half = size // 2
    smoothed: list[float] = []
    for index in range(len(values)):
        low = max(0, index - half)
        high = min(len(values), index + half + 1)
        chunk = values[low:high]
        smoothed.append(sum(chunk) / len(chunk))
    return smoothed


def _percentile(values: list[float], share: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(share * (len(ordered) - 1)))))
    return ordered[index]


def _clamp(start: float, end: float, total: float) -> tuple[float, float]:
    length = end - start
    if start < 0:
        start, end = 0.0, min(total, length)
    elif end > total:
        end = total
        start = max(0.0, total - length)
    return round(start, 3), round(end, 3)


def pick_peaks(
    values: list[float],
    frame_seconds: float,
    *,
    count: int,
    clip_seconds: float,
    total: float,
) -> list[tuple[float, float]]:
    """Pick ``count`` loud stretches of ``clip_seconds``, far enough apart.

    Deterministic and free of I/O: the tests drive it with synthetic levels.
    """
    count = max(0, count)
    if not values or count == 0:
        return []

    smoothed = _smooth(values)
    # The loud end of the recording, not its median: a mostly quiet capture
    # would otherwise normalise to "everything is a peak". The floor at half
    # the maximum keeps one click from becoming the reference.
    reference = max(_percentile(smoothed, 0.95), 0.5 * max(smoothed), 1e-9)
    normalised = [min(1.0, v / reference) for v in smoothed]

    separation = max(3.0, clip_seconds * 0.8)
    candidates: list[tuple[float, float]] = []
    index = 0
    while index < len(normalised):
        level = normalised[index]
        before = normalised[index - 1] if index else 0.0
        if level < PEAK_THRESHOLD or level <= before:
            index += 1
            continue
        # Smoothing turns a single loud frame into a plateau of equal values.
        # The middle of the plateau is where the sound actually is, so the clip
        # is centred there rather than on its first frame.
        end = index
        while end + 1 < len(normalised) and normalised[end + 1] == level:
            end += 1
        candidates.append((level, (index + end) / 2))
        index = end + 1

    candidates.sort(key=lambda item: (-item[0], item[1]))

    chosen: list[float] = []
    for _level, position in candidates:
        centre = round(position * frame_seconds, 6)
        if all(abs(centre - other) >= separation for other in chosen):
            chosen.append(centre)
        if len(chosen) >= count:
            break

    # Few loud peaks (a quiet talk, a single burst): fill the rest evenly so the
    # caller still gets as many clips as it asked for.
    if len(chosen) < count:
        # Evenly spaced slots, half the separation: a slot may sit near a peak
        # that was already chosen, and overlapping is better than returning
        # fewer clips than asked for.
        step = total / count
        for slot in range(count):
            centre = round((slot + 0.5) * step, 6)
            if all(abs(centre - other) >= separation * 0.5 for other in chosen):
                chosen.append(centre)
            if len(chosen) >= count:
                break

    windows = [
        _clamp(centre - clip_seconds / 2, centre + clip_seconds / 2, total)
        for centre in sorted(chosen)
    ]
    return windows


def windows_from_audio(
    path: Path | str,
    *,
    count: int,
    clip_seconds: float,
    total: float,
) -> list[Window]:
    values, frame_seconds = levels(path)
    return [
        Window(start=start, end=end, text="", score=50.0, reasons=("loud",))
        for start, end in pick_peaks(
            values,
            frame_seconds,
            count=count,
            clip_seconds=clip_seconds,
            total=total,
        )
    ]
