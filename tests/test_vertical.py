import pytest

from shortify.media.vertical import graph


def test_blur_keeps_the_whole_frame_over_a_blurred_copy():
    body = graph("blur", 1080, 1920)
    assert body.startswith("[0:v]split=2")
    assert "boxblur=" in body
    assert "overlay=(W-w)/2:(H-h)/2" in body
    assert body.endswith("[v]")


def test_crop_fills_and_cuts_the_sides():
    body = graph("crop", 1080, 1920)
    assert "force_original_aspect_ratio=increase" in body
    assert "crop=1080:1920" in body
    assert "pad=" not in body


def test_pad_letterboxes():
    body = graph("pad", 1080, 1920)
    assert "force_original_aspect_ratio=decrease" in body
    assert "pad=1080:1920" in body


def test_odd_dimensions_are_made_even():
    body = graph("crop", 1081, 1921)
    assert "crop=1080:1920" in body


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError):
        graph("stretch", 1080, 1920)
