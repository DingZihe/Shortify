"""Reading duration, size, frame rate and streams from a file.

``ffprobe -print_format json`` is used when ffprobe is installed. When it is
not, the banner ffmpeg prints for any input carries the same facts; parsing it
keeps Shortify usable with the single-binary ffmpeg builds some machines have.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from .tools import MediaError, Tools, ffprobe, run

_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO = re.compile(
    r"Stream #\d+:\d+.*?: Video: (?P<codec>[^,\s]+).*?(?P<w>\d{2,5})x(?P<h>\d{2,5})"
    r"(?P<rest>[^\n]*)"
)
_FPS = re.compile(r"(\d+(?:\.\d+)?)\s+(?:fps|tbr)")
_AUDIO = re.compile(r"Stream #\d+:\d+.*?: Audio: (?P<codec>[^,\s]+)")


@dataclass(frozen=True)
class MediaInfo:
    duration: float
    width: int
    height: int
    fps: float
    video_codec: str = ""
    audio_codec: str = ""

    @property
    def has_video(self) -> bool:
        return self.width > 0 and self.height > 0

    @property
    def has_audio(self) -> bool:
        return bool(self.audio_codec)

    @property
    def portrait(self) -> bool:
        return self.height > self.width > 0

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 0.0


def _seconds(hours: str, minutes: str, seconds: str) -> float:
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def parse_banner(text: str) -> MediaInfo:
    """Turn ``ffmpeg -i <file>`` output (stderr) into a :class:`MediaInfo`."""
    duration = 0.0
    match = _DURATION.search(text)
    if match:
        duration = _seconds(*match.groups())

    width = height = 0
    codec = ""
    fps = 0.0
    video = _VIDEO.search(text)
    if video:
        codec = video.group("codec")
        width, height = int(video.group("w")), int(video.group("h"))
        rate = _FPS.search(video.group("rest") or "")
        if rate:
            fps = float(rate.group(1))

    audio = _AUDIO.search(text)
    return MediaInfo(
        duration=round(duration, 3),
        width=width,
        height=height,
        fps=round(fps, 3),
        video_codec=codec,
        audio_codec=audio.group("codec") if audio else "",
    )


def _ratio(value: str | None) -> float:
    if not value or "/" not in value:
        return 0.0
    num, _, den = value.partition("/")
    try:
        denominator = float(den)
        return float(num) / denominator if denominator else 0.0
    except ValueError:
        return 0.0


def _from_json(payload: dict) -> MediaInfo:
    streams = payload.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    duration = 0.0
    for candidate in (payload.get("format", {}).get("duration"), video.get("duration")):
        try:
            duration = float(candidate)
            if duration > 0:
                break
        except (TypeError, ValueError):
            continue
    fps = _ratio(video.get("avg_frame_rate")) or _ratio(video.get("r_frame_rate"))
    return MediaInfo(
        duration=round(duration, 3),
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        fps=round(fps, 3),
        video_codec=str(video.get("codec_name") or ""),
        audio_codec=str(audio.get("codec_name") or ""),
    )


def probe(path: Path | str, tools: Tools) -> MediaInfo:
    path = Path(path)
    if not path.exists():
        raise MediaError(f"{path.name}: no such file")
    if tools.ffprobe:
        result = ffprobe(
            tools,
            [
                "-v", "error",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
        )
        try:
            info = _from_json(json.loads(result.stdout))
        except json.JSONDecodeError as exc:
            raise MediaError(f"{path.name}: unreadable probe output") from exc
    else:
        # ffmpeg exits non-zero for an input with no output; the banner is the
        # point, not the status.
        result = run([tools.ffmpeg, "-hide_banner", "-nostdin", "-i", str(path)])
        info = parse_banner(result.stderr)

    if not info.has_video:
        raise MediaError(f"{path.name}: no video stream")
    if not math.isfinite(info.duration) or info.duration <= 0:
        raise MediaError(f"{path.name}: unknown duration")
    return info
