"""Locating and running the external media binaries.

ffmpeg is the only hard dependency of the renderer. It is looked up in this
order: the setting, ``PATH``, then the copy shipped by ``imageio-ffmpeg``
when that package happens to be installed (handy on machines where installing
a system package is not an option). ``ffprobe`` is optional: probing falls
back to reading the banner ffmpeg prints for any input.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from ..settings import Settings

# Nothing here is a hard deadline; these are "this is clearly stuck" bounds.
DEFAULT_TIMEOUT = 1800.0
ERROR_TAIL = 1500


class MediaError(RuntimeError):
    """A media binary failed, is missing, or timed out."""


@dataclass(frozen=True)
class Tools:
    ffmpeg: str
    ffprobe: str | None = None


@dataclass(frozen=True)
class RunResult:
    returncode: int
    stdout: str
    stderr: str
    seconds: float

    @property
    def tail(self) -> str:
        text = (self.stderr or self.stdout or "").strip()
        return text[-ERROR_TAIL:]


def _bundled_ffmpeg() -> str | None:
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def ensure_parent(path: Path | str) -> Path:
    """Create the destination directory before ffmpeg is asked to write.

    ffmpeg does not create directories. Given a missing one it can sit on an
    unreadable output path instead of failing, which turns a typo into a job
    that hangs until its timeout.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def resolve(settings: Settings) -> Tools:
    ffmpeg = (
        settings.ffmpeg_bin
        or shutil.which("ffmpeg")
        or _bundled_ffmpeg()
    )
    if not ffmpeg:
        raise MediaError(
            "ffmpeg was not found. Install it, put it on PATH, or set "
            "SHORTIFY_FFMPEG."
        )
    ffprobe = settings.ffprobe_bin or shutil.which("ffprobe") or None
    return Tools(ffmpeg=str(ffmpeg), ffprobe=str(ffprobe) if ffprobe else None)


def run(cmd: list[str], *, timeout: float = DEFAULT_TIMEOUT) -> RunResult:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise MediaError(f"{cmd[0]}: not found ({exc})") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"{cmd[0]}: gave up after {timeout:.0f}s") from exc
    return RunResult(
        returncode=proc.returncode,
        stdout=proc.stdout or "",
        stderr=proc.stderr or "",
        seconds=round(time.monotonic() - started, 3),
    )


def ffmpeg(tools: Tools, args: list[str], *, timeout: float = DEFAULT_TIMEOUT) -> RunResult:
    cmd = [tools.ffmpeg, "-hide_banner", "-nostdin", "-y", *args]
    result = run(cmd, timeout=timeout)
    if result.returncode != 0:
        raise MediaError(f"ffmpeg failed ({result.returncode}):\n{result.tail}")
    return result


def ffprobe(tools: Tools, args: list[str], *, timeout: float = 60.0) -> RunResult:
    if not tools.ffprobe:
        raise MediaError("ffprobe is not available")
    cmd = [tools.ffprobe, "-hide_banner", *args]
    result = run(cmd, timeout=timeout)
    if result.returncode != 0:
        raise MediaError(f"ffprobe failed ({result.returncode}):\n{result.tail}")
    return result
