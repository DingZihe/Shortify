"""Job state, one directory per job.

A job is a folder under ``<data>/jobs`` holding its own JSON document and every
file it produced. Nothing is kept in memory between requests: the worker, the
HTTP layer and a restarted process all read the same document, so a crash is a
matter of what is on disk and not of what a process happened to remember.

Writes go through a temporary file and ``os.replace``, which is atomic on the
platforms this runs on. A half-written document therefore never exists, and a
reader never sees one.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path

STATE_FILE = "job.json"
ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")

OPEN = ("queued", "running")
TERMINAL = ("done", "failed", "cancelled")


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _epoch(stamp: str) -> float:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0.0


@dataclass
class ClipRecord:
    index: int
    filename: str
    title: str
    start: float
    end: float
    score: float = 0.0
    subtitles: str = ""
    transcript: str = ""

    @property
    def duration(self) -> float:
        return round(max(0.0, self.end - self.start), 3)


@dataclass
class JobRecord:
    id: str
    status: str = "queued"
    stage: str = "queued"
    progress: float = 0.0
    created_at: str = field(default_factory=timestamp)
    updated_at: str = field(default_factory=timestamp)

    source: str = ""
    topic: str = ""
    # Per-job overrides, empty/0 means "use the server default":
    clips_limit: int = 0
    render_mode: str = ""
    source_path: str = ""
    source_url: str = ""
    info: dict = field(default_factory=dict)

    clips: list[ClipRecord] = field(default_factory=list)
    error: str = ""
    log: list[str] = field(default_factory=list)

    @property
    def finished(self) -> bool:
        return self.status in TERMINAL


def _from_dict(cls, payload: dict):
    known = {item.name for item in fields(cls)}
    return cls(**{key: value for key, value in payload.items() if key in known})


class JobStore:
    def __init__(self, root: Path | str):
        self.root = Path(root)
        self._lock = threading.RLock()

    # -- paths -------------------------------------------------------------

    def dir(self, job_id: str) -> Path:
        if not ID_PATTERN.match(job_id or ""):
            raise ValueError(f"not a job id: {job_id!r}")
        return self.root / job_id

    def _state(self, job_id: str) -> Path:
        return self.dir(job_id) / STATE_FILE

    # -- reading and writing ----------------------------------------------

    def _read(self, job_id: str) -> JobRecord | None:
        path = self._state(job_id)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        clips = [_from_dict(ClipRecord, item) for item in payload.get("clips", [])]
        payload["clips"] = clips
        return _from_dict(JobRecord, payload)

    def _write(self, job: JobRecord) -> None:
        job.updated_at = timestamp()
        directory = self.dir(job.id)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / STATE_FILE
        temporary = directory / f".{STATE_FILE}.{os.getpid()}.tmp"
        temporary.write_text(
            json.dumps(asdict(job), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary, target)

    def create(
        self,
        *,
        source: str = "",
        source_url: str = "",
        topic: str = "",
        clips_limit: int = 0,
        render_mode: str = "",
    ) -> JobRecord:
        job = JobRecord(
            id=uuid.uuid4().hex,
            source=source,
            source_url=source_url,
            topic=topic,
            clips_limit=clips_limit,
            render_mode=render_mode,
        )
        with self._lock:
            self.dir(job.id).mkdir(parents=True, exist_ok=True)
            self._write(job)
        return job

    def get(self, job_id: str) -> JobRecord | None:
        try:
            with self._lock:
                return self._read(job_id)
        except ValueError:
            return None

    def update(self, job_id: str, **changes) -> JobRecord | None:
        with self._lock:
            job = self._read(job_id)
            if job is None:
                return None
            for key, value in changes.items():
                if not hasattr(job, key):
                    raise AttributeError(f"JobRecord has no field {key!r}")
                setattr(job, key, value)
            self._write(job)
            return job

    def note(self, job_id: str, line: str, *, keep: int = 200) -> JobRecord | None:
        """Append one line to the job's log.

        The log is what the user reads instead of a stack trace, so it is kept
        bounded: a job that renders twenty clips must not grow a document the
        status endpoint has to serialise in full.
        """
        with self._lock:
            job = self._read(job_id)
            if job is None:
                return None
            job.log.append(f"{timestamp()} {line}")
            del job.log[:-keep]
            self._write(job)
            return job

    def list_jobs(self, *, limit: int = 50) -> list[JobRecord]:
        if not self.root.exists():
            return []
        jobs: list[JobRecord] = []
        for entry in self.root.iterdir():
            if not entry.is_dir() or not ID_PATTERN.match(entry.name):
                continue
            job = self.get(entry.name)
            if job is not None:
                jobs.append(job)
        jobs.sort(key=lambda job: job.created_at, reverse=True)
        return jobs[: max(1, limit)]

    def delete(self, job_id: str) -> bool:
        with self._lock:
            directory = self.dir(job_id)
            if not directory.exists():
                return False
            shutil.rmtree(directory, ignore_errors=True)
            return True

    def queued(self) -> list[JobRecord]:
        """Jobs waiting for a worker, oldest first (start-up re-submits these)."""
        waiting = [
            job
            for job in self.list_jobs(limit=100_000)
            if job.status == "queued"
        ]
        waiting.sort(key=lambda job: job.created_at)
        return waiting

    def recover(self) -> int:
        """Close jobs that a restart interrupted mid-render.

        A *queued* job is not interrupted: nothing had started, its source is
        on disk and the caller can hand it to a worker again. A *running* one
        was in the middle of ffmpeg with nothing saved to resume from, so it is
        closed as failed rather than left saying "running" to whoever polls.
        """
        closed = 0
        for job in self.list_jobs(limit=100_000):
            if job.status != "running":
                continue
            self.update(
                job.id,
                status="failed",
                stage="interrupted",
                error="The server restarted while this job was running.",
            )
            closed += 1
        return closed

    # -- housekeeping ------------------------------------------------------

    def size_bytes(self, job_id: str) -> int:
        directory = self.dir(job_id)
        total = 0
        for path in directory.rglob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                continue
        return total

    def prune(
        self,
        *,
        retention_hours: float,
        max_mb: int,
        now: float | None = None,
    ) -> list[str]:
        """Delete finished jobs that are too old or too large to keep.

        A job that is still queued or running is never touched, whatever the
        limits say: its folder is the job. Callers decide how often this runs.
        """
        moment = time.time() if now is None else float(now)
        finished = [
            job for job in self.list_jobs(limit=100_000) if job.status in TERMINAL
        ]
        finished.sort(key=lambda job: _epoch(job.updated_at) or 0.0)
        removed: list[str] = []

        if retention_hours > 0:
            cutoff = moment - retention_hours * 3600.0
            for job in list(finished):
                if (_epoch(job.updated_at) or 0.0) < cutoff:
                    self.delete(job.id)
                    finished.remove(job)
                    removed.append(job.id)

        if max_mb > 0:
            cap = max_mb * 1024 * 1024
            total = sum(self.size_bytes(job.id) for job in self.list_jobs(limit=100_000))
            for job in finished:
                if total <= cap:
                    break
                freed = self.size_bytes(job.id)
                self.delete(job.id)
                total -= freed
                removed.append(job.id)

        return removed

    # -- files -------------------------------------------------------------

    def file(self, job_id: str, name: str) -> Path | None:
        """A file inside a job directory, or None if the name escapes it."""
        base = self.dir(job_id).resolve()
        target = (base / name).resolve()
        if target != base and base not in target.parents:
            return None
        return target
