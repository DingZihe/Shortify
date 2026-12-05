from shortify.select.picker import fit, overlap_ratio, pick, short_title
from shortify.select.types import Window


def _window(start, end, score=50.0, text="words here"):
    return Window(start=start, end=end, text=text, score=score)


def test_overlap_ratio_is_relative_to_the_shorter_window():
    assert overlap_ratio(_window(0, 30), _window(20, 60)) == 10 / 30
    assert overlap_ratio(_window(0, 10), _window(20, 30)) == 0.0


def test_fit_trims_to_the_maximum_and_grows_to_the_minimum():
    long = fit(_window(0, 90), min_seconds=15, max_seconds=60, total=300)
    assert long.duration == 60
    short = fit(_window(100, 104), min_seconds=20, max_seconds=60, total=300)
    assert short.duration == 20


def test_fit_stays_inside_the_source():
    start, end = 0, 0
    fitted = fit(_window(95, 100), min_seconds=15, max_seconds=60, total=100)
    start, end = fitted.start, fitted.end
    assert start >= 0 and end <= 100
    assert fitted.duration == 15


def test_pick_keeps_the_best_and_drops_repeats():
    windows = [
        _window(0, 30, score=90, text="the strongest moment"),
        _window(5, 35, score=80, text="mostly the same seconds"),
        _window(60, 90, score=70, text="a different moment"),
    ]
    chosen = pick(windows, limit=3, min_seconds=15, max_seconds=60, total=200)
    assert [w.text for w in chosen] == ["the strongest moment", "a different moment"]
    assert [w.start for w in chosen] == sorted(w.start for w in chosen)


def test_pick_respects_the_limit():
    windows = [_window(i * 100, i * 100 + 30, score=50 + i) for i in range(6)]
    chosen = pick(windows, limit=3, min_seconds=15, max_seconds=60, total=1000)
    assert len(chosen) == 3


def test_pick_with_nothing_to_pick():
    assert pick([], limit=5, min_seconds=15, max_seconds=60, total=100) == []
    assert pick([_window(0, 30)], limit=0, min_seconds=15, max_seconds=60, total=100) == []


def test_short_title_uses_the_first_sentence():
    assert short_title("Why is this so hard? Because nobody explains it.") == (
        "Why is this so hard?"
    )


def test_short_title_truncates_long_sentences():
    title = short_title("one two three four five six seven eight nine ten eleven twelve")
    assert title.endswith("…")
    assert len(title) <= 64


def test_short_title_without_text_names_the_position():
    assert short_title("", at=75) == "Moment at 01:15"
