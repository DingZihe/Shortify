from shortify.media.probe import MediaInfo, parse_banner

BANNER = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'talk.mp4':
  Metadata:
    major_brand     : isom
  Duration: 00:12:34.56, start: 0.000000, bitrate: 1234 kb/s
  Stream #0:0(und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 1920x1080, 5321 kb/s, 29.97 fps, 29.97 tbr, 30k tbn
  Stream #0:1(und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s
"""


def test_banner_duration_size_rate_and_streams():
    info = parse_banner(BANNER)
    assert isinstance(info, MediaInfo)
    assert info.duration == 12 * 60 + 34.56
    assert (info.width, info.height) == (1920, 1080)
    assert info.fps == 29.97
    assert info.video_codec == "h264"
    assert info.audio_codec == "aac"
    assert info.has_video and info.has_audio
    assert not info.portrait


def test_banner_without_audio():
    text = BANNER.replace(
        "  Stream #0:1(und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s",
        "",
    )
    info = parse_banner(text)
    assert not info.has_audio
    assert info.portrait is False


def test_portrait_source():
    text = BANNER.replace("1920x1080", "1080x1920")
    info = parse_banner(text)
    assert info.portrait
    assert round(info.aspect, 3) == 0.562


def test_unknown_duration_is_zero():
    info = parse_banner("Stream #0:0: Video: h264, 640x360, 25 fps")
    assert info.duration == 0.0
    assert (info.width, info.height, info.fps) == (640, 360, 25.0)
