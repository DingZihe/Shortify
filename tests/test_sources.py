import sys

import pytest

from shortify import sources


def test_only_http_and_https():
    for url in ("file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)", ""):
        with pytest.raises(sources.SourceError):
            sources.check_url(url)


def test_links_with_credentials_are_refused():
    with pytest.raises(sources.SourceError):
        sources.check_url("https://user:secret@example.com/video")


def test_loopback_and_private_literals_are_refused():
    for url in (
        "http://127.0.0.1/x.mp4",
        "http://10.1.2.3/x.mp4",
        "http://192.168.0.10/x.mp4",
        "http://169.254.169.254/latest/meta-data",
        "http://0.0.0.0/x.mp4",
    ):
        with pytest.raises(sources.SourceError):
            sources.check_url(url)


def test_localhost_by_name_is_refused():
    with pytest.raises(sources.SourceError):
        sources.check_url("http://localhost:8000/x.mp4")


def test_a_public_host_is_accepted(monkeypatch):
    monkeypatch.setattr(
        sources, "_addresses", lambda host: ["93.184.216.34"]
    )
    assert sources.check_url(" https://example.com/watch?v=1 ") == (
        "https://example.com/watch?v=1"
    )


def test_a_name_resolving_inside_is_refused(monkeypatch):
    monkeypatch.setattr(sources, "_addresses", lambda host: ["127.0.0.1"])
    with pytest.raises(sources.SourceError):
        sources.check_url("https://looks-public.example/video")


def test_download_without_ytdlp_explains_itself(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    with pytest.raises(sources.SourceError) as error:
        sources.download("https://example.com/v", tmp_path / "source")
    assert "yt-dlp" in str(error.value)
