import json
import sys
import types

import pytest

from shortify import linkcheck
from shortify.linkcheck import LinkInfo, check, describe, main, summarize
from shortify.sources import SourceError

SINGLE = {
    "title": "为什么放弃微服务",
    "duration": 1830.4,
    "uploader": "某技术频道",
    "webpage_url": "https://www.bilibili.com/video/BV1xx411c7mD",
    "formats": [
        {"vcodec": "avc1", "acodec": "none", "height": 720},
        {"vcodec": "avc1", "acodec": "mp4a", "height": 1080},
        {"vcodec": "none", "acodec": "mp4a", "height": 0},
    ],
}

MULTI_PART = {
    "title": "系列分享",
    "entries": [
        {"title": "第一讲", "duration": 600.0, "formats": [{"height": 480, "acodec": "none"}]},
        {"title": "第二讲", "duration": 900.0, "formats": [{"height": 1080, "acodec": "aac"}]},
    ],
    "playlist_count": 2,
    "playlist_index": 2,
}


def test_a_single_video_is_summarised():
    info = summarize(SINGLE)
    assert info.title == "为什么放弃微服务"
    assert info.duration == 1830.4
    assert info.uploader == "某技术频道"
    assert info.parts == 1 and info.selected_part == 1
    assert info.max_height == 1080
    assert info.has_audio is True
    assert info.url == SINGLE["webpage_url"]


def test_a_multi_part_link_reports_the_part_it_would_fetch():
    info = summarize(MULTI_PART, url="https://www.bilibili.com/video/BV1xx?p=2")
    assert info.parts == 2
    assert info.selected_part == 2
    assert info.title == "第二讲"
    assert info.duration == 900.0
    assert info.max_height == 1080
    assert info.has_audio is True


def test_a_first_part_without_audio_says_so():
    info = summarize({**MULTI_PART, "playlist_index": 1})
    assert info.title == "第一讲"
    assert info.has_audio is False
    assert info.max_height == 480


def test_missing_fields_do_not_break_the_summary():
    info = summarize({})
    assert info.title == ""
    assert info.duration == 0.0
    assert info.parts == 1
    assert info.has_audio is False


def test_a_selector_for_metadata_returns_the_title():
    info = {"title": "only", "duration": 10, "formats": [{"height": 720, "acodec": "aac"}]}
    assert summarize(info).title == "only"


def test_the_describe_lines_name_the_part_and_the_audio():
    text = describe(
        LinkInfo(
            url="https://example.com/v",
            title="talk",
            duration=90.0,
            uploader="someone",
            parts=3,
            selected_part=2,
            max_height=720,
            has_audio=True,
        )
    )
    assert "parts      3 (this link: 2)" in text
    assert "720p" in text
    assert "audio      yes" in text


def test_without_ytdlp_the_error_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    # The URL check resolves a host over DNS: keep this test offline.
    monkeypatch.setattr(linkcheck, "check_url", lambda url: url)
    with pytest.raises(SourceError) as error:
        check("https://www.bilibili.com/video/BV1xx411c7mD")
    assert "shortify[download]" in str(error.value)


def test_a_bad_url_is_refused_before_the_downloader(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("the downloader should not be reached")

    monkeypatch.setitem(sys.modules, "yt_dlp", types.SimpleNamespace(YoutubeDL=forbidden))
    with pytest.raises(SourceError):
        check("file:///etc/passwd")


def test_check_asks_for_metadata_with_the_same_choices_as_a_download(monkeypatch):
    seen = {}

    class FakeYDL:
        def __init__(self, options):
            seen.update(options)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=True):
            assert download is False
            return {"title": "x", "duration": 5, "formats": [{"height": 360, "acodec": "aac"}]}

    fake = types.ModuleType("yt_dlp")
    fake.YoutubeDL = FakeYDL
    monkeypatch.setitem(sys.modules, "yt_dlp", fake)
    monkeypatch.setattr(linkcheck, "check_url", lambda url: url)

    result = check("https://www.bilibili.com/video/BV1xx411c7mD")
    assert result.title == "x"
    assert seen["skip_download"] is True
    assert seen["noplaylist"] is True


def test_the_cli_prints_json(capsys, monkeypatch):
    monkeypatch.setattr(
        linkcheck,
        "check",
        lambda url: LinkInfo(url=url, title="t", duration=1.0, uploader="u",
                             parts=1, selected_part=1, max_height=720, has_audio=True),
    )
    assert main(["https://example.com/v", "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["title"] == "t"


def test_the_cli_reports_a_refusal(capsys):
    assert main(["file:///etc/passwd"]) == 2
    assert "error:" in capsys.readouterr().err
