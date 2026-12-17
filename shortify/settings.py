"""Runtime configuration.

Everything is read from the environment once at start-up, so the rest of the
code never touches ``os.environ``. Defaults are chosen so that a bare
``python -m shortify`` works on a developer machine with only ffmpeg present.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _text(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _number(name: str, default: float) -> float:
    raw = _text(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _count(name: str, default: int) -> int:
    return int(_number(name, default))


def _switch(name: str, default: bool) -> bool:
    raw = _text(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Immutable view of the configuration for one process."""

    data_dir: Path = Path("data")
    workers: int = 1
    max_upload_mb: int = 2048

    # Selection
    clip_min_seconds: float = 15.0
    clip_max_seconds: float = 60.0
    clips_per_job: int = 5
    window_seconds: float = 90.0
    window_overlap_seconds: float = 25.0

    # Rendering
    width: int = 1080
    height: int = 1920
    render_mode: str = "blur"  # blur | crop | pad
    subtitles: bool = True

    # Optional integrations
    transcribe_model: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""

    ffmpeg_bin: str = ""
    ffprobe_bin: str = ""

    # Housekeeping: 0 disables either limit.
    job_retention_hours: float = 168.0
    storage_max_mb: int = 0
    cleanup_minutes: int = 60

    @classmethod
    def from_env(cls) -> "Settings":
        mode = _text("SHORTIFY_RENDER_MODE", "blur").lower()
        if mode not in {"blur", "crop", "pad"}:
            mode = "blur"
        low = max(3.0, _number("SHORTIFY_CLIP_MIN_SECONDS", 15.0))
        high = max(low + 3.0, _number("SHORTIFY_CLIP_MAX_SECONDS", 60.0))
        return cls(
            data_dir=Path(_text("SHORTIFY_DATA_DIR", "data") or "data"),
            workers=max(1, _count("SHORTIFY_WORKERS", 1)),
            max_upload_mb=max(1, _count("SHORTIFY_MAX_UPLOAD_MB", 2048)),
            clip_min_seconds=low,
            clip_max_seconds=high,
            clips_per_job=max(1, _count("SHORTIFY_CLIPS_PER_JOB", 5)),
            window_seconds=max(30.0, _number("SHORTIFY_WINDOW_SECONDS", 90.0)),
            window_overlap_seconds=max(0.0, _number("SHORTIFY_WINDOW_OVERLAP_SECONDS", 25.0)),
            width=max(240, _count("SHORTIFY_WIDTH", 1080)),
            height=max(240, _count("SHORTIFY_HEIGHT", 1920)),
            render_mode=mode,
            subtitles=_switch("SHORTIFY_SUBTITLES", True),
            transcribe_model=_text("SHORTIFY_TRANSCRIBE_MODEL"),
            llm_base_url=_text("SHORTIFY_LLM_BASE_URL").rstrip("/"),
            llm_model=_text("SHORTIFY_LLM_MODEL"),
            llm_api_key=_text("SHORTIFY_LLM_API_KEY"),
            ffmpeg_bin=_text("SHORTIFY_FFMPEG"),
            ffprobe_bin=_text("SHORTIFY_FFPROBE"),
            job_retention_hours=max(0.0, _number("SHORTIFY_JOB_RETENTION_HOURS", 168.0)),
            storage_max_mb=max(0, _count("SHORTIFY_STORAGE_MAX_MB", 0)),
            cleanup_minutes=max(0, _count("SHORTIFY_CLEANUP_MINUTES", 60)),
        )

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url and self.llm_model)

    def ensure_dirs(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
