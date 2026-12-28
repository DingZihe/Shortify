"""The HTTP surface: submit a job, poll it, fetch its clips.

The API owns no state of its own beyond the worker pool: everything a request
answers comes from the job document on disk, which is what makes a restart a
non-event for anyone who is polling.
"""

from __future__ import annotations

import asyncio
import shutil
import threading
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from . import __version__
from .pipeline import Pipeline
from .settings import Settings
from . import clips as clip_files
from . import package
from . import trim as trimming
from .media.cover import grab as grab_cover
from .media.tools import MediaError, resolve
from .media.vertical import MODES as FRAMING_MODES
from .sources import SourceError, check_url
from .store import TERMINAL, JobRecord, JobStore
from .transcribe import available as transcriber

ALLOWED_SUFFIXES = {
    ".mp4", ".m4v", ".mov", ".mkv", ".webm",
    ".avi", ".mpeg", ".mpg", ".ts", ".flv", ".wmv",
}
CHUNK = 1 << 20
TOPIC_MAX = 300
CLIPS_MAX = 20


def _prune(settings: Settings, store: JobStore) -> list[str]:
    return store.prune(
        retention_hours=settings.job_retention_hours,
        max_mb=settings.storage_max_mb,
    )


async def _cleanup_loop(settings: Settings, store: JobStore) -> None:
    while True:
        await asyncio.sleep(settings.cleanup_minutes * 60)
        try:
            await asyncio.to_thread(_prune, settings, store)
        except asyncio.CancelledError:
            raise
        except Exception:  # a failed sweep must not kill the loop
            continue


def _safe_name(title: str, fallback: str) -> str:
    """A download filename from a clip title, or the fallback.

    Header values are Latin-1, so anything outside ASCII (a Chinese title, an
    emoji) falls back to the clip's own file name rather than being mangled.
    """
    slug = "-".join(
        part for part in "".join(ch if (ch.isascii() and ch.isalnum()) else " " for ch in title).split() if part
    )
    slug = slug.strip("-")[:80]
    return f"{slug}.mp4" if slug else fallback


def _display_name(raw: str | None) -> str:
    name = Path((raw or "").replace("\\", "/")).name.strip()
    name = "".join(character for character in name if character.isprintable())
    return name[:180] or "source"


def _public(job: JobRecord, *, full: bool = False) -> dict:
    payload = asdict(job)
    if not full:
        payload.pop("log", None)
    return payload


def create_app(
    settings: Settings | None = None,
    runner: Callable[[str], None] | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    store = JobStore(settings.jobs_dir)
    pipeline = Pipeline(settings, store)
    work = runner or pipeline.run

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.ensure_dirs()
        store.recover()
        executor = ThreadPoolExecutor(
            max_workers=settings.workers, thread_name_prefix="shortify"
        )
        app.state.executor = executor
        # A job that was waiting when the process stopped never started, so
        # its folder is still whole: hand it to a worker again.
        for waiting in store.queued():
            executor.submit(work, waiting.id)
        # Old and oversized job folders go before the first request is served,
        # then on a timer. Reading thousands of directories is disk work, so it
        # happens off the event loop.
        await asyncio.to_thread(_prune, settings, store)
        sweeper = (
            asyncio.create_task(_cleanup_loop(settings, store))
            if settings.cleanup_minutes > 0
            else None
        )
        try:
            yield
        finally:
            if sweeper is not None:
                sweeper.cancel()
                with suppress(asyncio.CancelledError):
                    await sweeper
            executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(
        title="Shortify",
        version=__version__,
        description="Long videos in, vertical highlights out.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.store = store
    app.state.pipeline = pipeline
    # Trims rewrite a clip's file; one at a time keeps two requests from
    # rendering into the same file at once.
    trim_lock = threading.Lock()

    # -- meta --------------------------------------------------------------

    @app.get("/api/health")
    async def health():
        try:
            resolve(settings)
            has_ffmpeg = True
        except MediaError:
            has_ffmpeg = False
        return {
            "ok": True,
            "version": __version__,
            "ffmpeg": has_ffmpeg,
            "transcriber": transcriber(),
        }

    @app.get("/api/config")
    async def config():
        return {
            "max_upload_mb": settings.max_upload_mb,
            "clip_min_seconds": settings.clip_min_seconds,
            "clip_max_seconds": settings.clip_max_seconds,
            "clips_per_job": settings.clips_per_job,
            "render_mode": settings.render_mode,
            "subtitles": settings.subtitles,
            "transcriber": transcriber(),
            "link_downloads": True,
            "topic_max_length": TOPIC_MAX,
            "clips_max": CLIPS_MAX,
            "framing_modes": list(FRAMING_MODES),
            "job_retention_hours": settings.job_retention_hours,
            "storage_max_mb": settings.storage_max_mb,
        }

    # -- jobs --------------------------------------------------------------

    @app.post("/api/jobs", status_code=201)
    async def submit(
        file: UploadFile | None = File(default=None),
        url: str | None = Form(default=None),
        topic: str | None = Form(default=None),
        clips: int | None = Form(default=None),
        mode: str | None = Form(default=None),
    ):
        if file is None and not (url or "").strip():
            raise HTTPException(400, "Send a file or a link.")
        if file is not None and (url or "").strip():
            raise HTTPException(400, "Send a file or a link, not both.")
        # Whitespace is collapsed, control characters dropped: the topic ends up
        # in the job file, the log and a model prompt.
        wanted = "".join(
            character
            for character in " ".join((topic or "").split())
            if character.isprintable()
        )
        if len(wanted) > TOPIC_MAX:
            raise HTTPException(
                400, f"The topic is longer than {TOPIC_MAX} characters."
            )
        if clips is not None and not 1 <= clips <= CLIPS_MAX:
            raise HTTPException(400, f"clips must be between 1 and {CLIPS_MAX}.")
        framing = (mode or "").strip().lower()
        if framing and framing not in FRAMING_MODES:
            raise HTTPException(
                400, "mode must be one of: " + ", ".join(FRAMING_MODES)
            )

        if file is not None:
            name = _display_name(file.filename)
            suffix = Path(name).suffix.lower()
            if suffix not in ALLOWED_SUFFIXES:
                raise HTTPException(
                    415,
                    "Unsupported file type. Send one of: "
                    + ", ".join(sorted(ALLOWED_SUFFIXES)),
                )
            job = store.create(
                source=name,
                topic=wanted,
                clips_limit=clips or 0,
                render_mode=framing,
            )
            destination = store.dir(job.id) / f"source{suffix}"
            try:
                written = await _save_upload(file, destination, settings.max_upload_mb)
                if written == 0:
                    raise HTTPException(400, "The file is empty.")
            except Exception:
                store.delete(job.id)
                raise
            store.update(job.id, source_path=destination.name)
            store.note(job.id, f"uploaded {name} ({written / (1 << 20):.1f} MB)")
        else:
            try:
                link = await asyncio.to_thread(check_url, str(url))
            except SourceError as exc:
                raise HTTPException(400, str(exc)) from exc
            job = store.create(
                source_url=link,
                topic=wanted,
                clips_limit=clips or 0,
                render_mode=framing,
            )
            store.note(job.id, "queued from a link")

        app.state.executor.submit(work, job.id)
        return _public(store.get(job.id) or job, full=True)

    @app.get("/api/jobs")
    async def list_jobs(limit: int = 30, status: str | None = None):
        limit = max(1, min(200, limit))
        wanted = (status or "").strip().lower()
        if wanted and wanted not in {"queued", "running"} | set(TERMINAL):
            raise HTTPException(400, f"Unknown status: {wanted}")
        jobs = store.list_jobs(limit=100_000 if wanted else limit)
        if wanted:
            jobs = [job for job in jobs if job.status == wanted][:limit]
        return {"jobs": [_public(job) for job in jobs]}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        return _public(job, full=True)

    @app.delete("/api/jobs/{job_id}", status_code=202)
    async def delete_job(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        if job.status in {"queued", "running"}:
            store.update(job_id, status="cancelled", stage="cancelled")
            store.note(job_id, "cancelled by the user")
            return JSONResponse({"cancelled": True, "job_id": job_id}, status_code=202)
        store.delete(job_id)
        return JSONResponse({"deleted": True, "job_id": job_id}, status_code=202)

    # -- files -------------------------------------------------------------

    @app.get("/api/jobs/{job_id}/clips/{index}")
    async def get_clip(job_id: str, index: int, download: int = 0):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        clip = next((c for c in job.clips if c.index == index), None)
        if clip is None:
            raise HTTPException(404, "Clip not found")
        path = store.file(job_id, clip.filename)
        if path is None or not path.exists():
            raise HTTPException(404, "Clip file is gone")
        kind = "attachment" if download else "inline"
        name = _safe_name(clip.title, path.name) if download else path.name
        return FileResponse(
            path,
            media_type="video/mp4",
            headers={
                "Content-Disposition": f'{kind}; filename="{name}"',
                "Cache-Control": "private, max-age=3600",
            },
        )

    @app.delete("/api/jobs/{job_id}/clips/{index}")
    async def remove_clip(job_id: str, index: int):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        if job.status != "done":
            raise HTTPException(409, "The job is not finished yet.")
        if not any(item.index == index for item in job.clips):
            raise HTTPException(404, "Clip not found")

        def work():
            # Same lock as a trim: both rewrite what the clip consists of.
            with trim_lock:
                current = store.get(job_id)
                target = next(
                    (item for item in (current.clips if current else []) if item.index == index),
                    None,
                )
                if current is None or target is None:
                    raise HTTPException(404, "Clip not found")
                return clip_files.remove(current, store, target)

        updated = await asyncio.to_thread(work)
        return {"job": _public(updated, full=True)}

    @app.get("/api/jobs/{job_id}/clips/{index}/cover")
    async def get_cover(job_id: str, index: int):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        clip = next((item for item in job.clips if item.index == index), None)
        if clip is None:
            raise HTTPException(404, "Clip not found")
        media = store.file(job_id, clip.filename)
        if media is None or not media.exists():
            raise HTTPException(404, "Clip file is gone")
        cover = store.dir(job_id) / f"cover_{index:02d}.jpg"
        # Reused while it is newer than the clip; a trimmed clip has a newer
        # clip file, so its cover is taken again.
        if not cover.exists() or cover.stat().st_mtime < media.stat().st_mtime:
            try:
                tools = resolve(settings)
            except MediaError as exc:
                raise HTTPException(503, str(exc)) from exc
            try:
                await asyncio.to_thread(grab_cover, media, cover, tools, duration=clip.duration)
            except (MediaError, FileNotFoundError, OSError) as exc:
                raise HTTPException(502, f"could not take a cover: {str(exc)[:200]}") from exc
        return FileResponse(
            cover,
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    @app.get("/api/jobs/{job_id}/clips/{index}/subtitles")
    async def get_subtitles(job_id: str, index: int):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        clip = next((c for c in job.clips if c.index == index), None)
        if clip is None or not clip.subtitles:
            raise HTTPException(404, "No subtitles for this clip")
        path = store.file(job_id, clip.subtitles)
        if path is None or not path.exists():
            raise HTTPException(404, "Subtitle file is gone")
        return FileResponse(
            path,
            media_type="application/x-subrip",
            headers={"Content-Disposition": f'inline; filename="{path.name}"'},
        )

    @app.post("/api/jobs/{job_id}/clips/{index}/trim")
    async def trim_clip(job_id: str, index: int, request: Request):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        if job.status != "done":
            raise HTTPException(409, "The job is not finished yet.")
        clip = next((item for item in job.clips if item.index == index), None)
        if clip is None:
            raise HTTPException(404, "Clip not found")
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "Send a JSON body with start and end.") from exc
        if not isinstance(body, dict):
            raise HTTPException(400, "Send a JSON body with start and end.")
        # Range and source are checked before ffmpeg is looked for, so a bad
        # request is a 400/409 whatever the host happens to have installed.
        try:
            trimming.validate(job, body.get("start"), body.get("end"), settings)
        except trimming.TrimError as exc:
            raise HTTPException(400, str(exc)) from exc
        source_file = store.file(job_id, job.source_path) if job.source_path else None
        if source_file is None or not source_file.exists():
            raise HTTPException(409, "The source is gone from the job folder.")
        try:
            tools = resolve(settings)
        except MediaError as exc:
            raise HTTPException(503, str(exc)) from exc

        def work():
            with trim_lock:
                current = store.get(job_id)
                target = next(
                    (item for item in (current.clips if current else []) if item.index == index),
                    None,
                )
                if current is None or target is None:
                    raise HTTPException(404, "Clip not found")
                return trimming.trim(
                    current,
                    store,
                    target,
                    start=body.get("start"),
                    end=body.get("end"),
                    title=str(body.get("title") or ""),
                    settings=settings,
                    tools=tools,
                )

        try:
            updated = await asyncio.to_thread(work)
        except trimming.TrimError as exc:
            raise HTTPException(400, str(exc)) from exc
        except trimming.SourceMissing as exc:
            raise HTTPException(409, str(exc)) from exc
        except MediaError as exc:
            raise HTTPException(502, f"could not render the clip: {str(exc)[:300]}") from exc
        return {
            "clip": asdict(updated),
            "job": _public(store.get(job_id), full=True),
        }

    @app.get("/api/jobs/{job_id}/package")
    async def get_package(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        if job.status != "done":
            raise HTTPException(409, "The job is not finished yet.")
        if not job.clips:
            raise HTTPException(409, "This job has no clips.")
        try:
            tools = resolve(settings)
        except MediaError:
            tools = None  # the package is still worth having without covers
        target = settings.data_dir / "tmp" / f"{job_id}.zip"
        try:
            await asyncio.to_thread(package.build, job, store, tools, target)
        except FileNotFoundError as exc:
            raise HTTPException(409, str(exc)) from exc
        return FileResponse(
            target,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="shortify-{job_id[:8]}.zip"'
            },
            background=BackgroundTask(package.discard, target),
        )

    # The built interface, if this checkout has one. Mounted last so it never
    # shadows an API route.
    interface = Path(__file__).parent / "web"
    if interface.is_dir():
        app.mount("/", StaticFiles(directory=interface, html=True), name="interface")

    return app


async def _save_upload(file: UploadFile, destination: Path, max_mb: int) -> int:
    limit = max_mb * 1024 * 1024
    written = 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("wb") as handle:
            while True:
                chunk = await file.read(CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > limit:
                    handle.close()
                    destination.unlink(missing_ok=True)
                    raise HTTPException(413, f"Larger than the {max_mb} MB limit.")
                handle.write(chunk)
    except Exception:
        shutil.rmtree(destination.parent, ignore_errors=True)
        raise
    return written


app = create_app()
