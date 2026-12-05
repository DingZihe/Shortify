from shortify.select.types import Segment
from shortify.select.windows import build_windows


def _segments(count=10, length=10.0):
    return [
        Segment(start=i * length, end=(i + 1) * length, text=f"line {i}")
        for i in range(count)
    ]


def test_windows_cover_the_transcript_end_to_end():
    windows = build_windows(_segments(), target=30, overlap=10)
    assert windows[0].start == 0.0
    assert windows[-1].end == 100.0
    for earlier, later in zip(windows, windows[1:]):
        assert later.start < earlier.end  # the overlap exists
        assert later.start > earlier.start


def test_window_aims_for_the_target_length():
    windows = build_windows(_segments(), target=30, overlap=10)
    assert 20 <= windows[0].duration <= 40
    assert all(w.duration > 0 for w in windows)


def test_text_is_joined_from_the_segments_it_covers():
    windows = build_windows(_segments(3, 10.0), target=30, overlap=5)
    assert windows[0].text.split() == ["line", "0", "line", "1", "line", "2"]


def test_no_segments_means_no_windows():
    assert build_windows([]) == []
    assert build_windows([Segment(0, 5, "   ")]) == []


def test_one_long_segment_does_not_loop_forever():
    windows = build_windows([Segment(0, 200, "a very long monologue")], target=30, overlap=10)
    assert len(windows) == 1
    assert windows[0].duration == 200
