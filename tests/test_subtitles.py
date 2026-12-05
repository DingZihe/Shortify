from shortify.media.subtitles import build_srt, escape_filter_path, timestamp


def test_timestamp_format():
    assert timestamp(0) == "00:00:00,000"
    assert timestamp(1.5) == "00:00:01,500"
    assert timestamp(3723.045) == "01:02:03,045"


def test_srt_shifts_onto_the_clip_timeline():
    srt = build_srt(
        [(100.0, 102.0, "first line"), (103.0, 104.0, "second line")],
        offset=100.0,
        duration=10.0,
    )
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,000\nfirst line")
    assert "2\n00:00:03,000 --> 00:00:04,000\nsecond line" in srt


def test_srt_clips_segments_to_the_clip():
    srt = build_srt([(98.0, 103.0, "overlaps the start")], offset=100.0, duration=2.0)
    assert "00:00:00,000 --> 00:00:02,000" in srt


def test_srt_drops_too_short_segments_and_empties():
    assert build_srt([(100.0, 100.1, "blip")], offset=100.0, duration=5.0) == ""
    assert build_srt([(100.0, 102.0, "   ")], offset=100.0, duration=5.0) == ""


def test_long_text_wraps_to_two_lines():
    text = "this sentence is long enough that it has to wrap somewhere sensible"
    srt = build_srt([(0.0, 3.0, text)], offset=0.0, duration=3.0)
    body = srt.strip().splitlines()[2:]
    assert 1 <= len(body) <= 2
    assert all(len(line) <= 42 for line in body)


def test_filter_path_escapes_windows_drive_and_quotes():
    assert escape_filter_path(r"C:\clips\a's.srt") == "'C\\:/clips/a\\'s.srt'"
