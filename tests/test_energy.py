import wave
from pathlib import Path

import pytest

from shortify.select.energy import levels, pick_peaks


def _spikes(length=100, peaks=(10, 50), floor=0.1, top=1.0):
    values = [floor] * length
    for index in peaks:
        values[index] = top
    return values


def test_peaks_become_windows_around_them():
    windows = pick_peaks(_spikes(), 0.1, count=2, clip_seconds=2.0, total=10.0)
    assert windows == [(0.0, 2.0), (4.0, 6.0)]


def test_peaks_keep_their_distance():
    windows = pick_peaks(_spikes(peaks=(10, 12)), 0.1, count=2, clip_seconds=2.0, total=10.0)
    # One second apart is too close for two clips; the second slot is filled
    # elsewhere rather than overlapping the first.
    starts = [start for start, _end in windows]
    assert starts == sorted(starts)
    assert min(b - a for a, b in zip(starts, starts[1:])) > 1.0


def test_a_silent_recording_still_yields_the_requested_count():
    windows = pick_peaks([0.0] * 100, 0.1, count=3, clip_seconds=2.0, total=10.0)
    assert len(windows) == 3
    assert all(end - start == pytest.approx(2.0) for start, end in windows)


def test_windows_never_leave_the_source():
    windows = pick_peaks(_spikes(peaks=(0, 99)), 0.1, count=2, clip_seconds=4.0, total=10.0)
    assert all(0 <= start < end <= 10.0 for start, end in windows)


def test_no_count_means_no_windows():
    assert pick_peaks(_spikes(), 0.1, count=0, clip_seconds=2.0, total=10.0) == []


def _write_wav(path: Path, sample_rate=16000, seconds=1.0, quiet_prefix=0.5):
    frames = int(sample_rate * seconds)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        quiet = int(sample_rate * quiet_prefix)
        handle.writeframes(b"\x00\x00" * quiet)
        handle.writeframes(b"\x00\x40" * (frames - quiet))  # 0x4000, a loud tone


def test_levels_reads_loudness_from_the_second_half(tmp_path):
    path = tmp_path / "tone.wav"
    _write_wav(path)
    values, frame = levels(path)
    assert frame == 0.1
    assert len(values) >= 8
    assert max(values[len(values) // 2:]) > max(values[: len(values) // 4])
