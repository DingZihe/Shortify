"""The job itself: probe, transcribe, select, render.

Each step writes its progress and its log lines to the job document as it goes,
so a poller sees a job move instead of waiting for a single jump at the end.
Any failure marks the job failed with a readable line; a cancellation stops it
between clips and leaves nothing half-written behind.
"""

from __future__ import annotations

from pathlib import Path

from .media.cut import cut, extract_audio
from .media.probe import MediaInfo, probe
from .media.subtitles import attach, build_srt
from .media.tools import MediaError, resolve
from .media.vertical import compose
from .select.energy import windows_from_audio
from .select.llm import LlmError, Suggestion, rerank
from .select import revisions as revision_step
from .select.topic import apply as apply_topic, best_match
from .select.picker import pick, short_title
from .select.scoring import score_window
from .select.types import Pick, Window
from .select.windows import build_windows
from .settings import Settings
from .sources import download
from .store import ClipRecord, JobRecord, JobStore
from .transcribe import TRANSCRIPT_FILE, TranscribeError, Transcript, transcribe
from . import transcribe as transcribe_file

# How much of the bar each phase owns.
PROBE_END = 0.06
TRANSCRIBE_END = 0.25
RENDER_START = 0.28
RENDER_END = 0.99


class JobCancelled(Exception):
    """Raised between clips when the job was cancelled from the API."""


class Pipeline:
    def __init__(self, settings: Settings, store: JobStore | None = None):
        self.settings = settings
        self.store = store or JobStore(settings.jobs_dir)

    # -- public ------------------------------------------------------------

    def run(self, job_id: str) -> None:
        job = self.store.get(job_id)
        if job is None or job.status != "queued":
            return
        self.store.update(job_id, status="running", stage="probing", progress=0.01)
        try:
            self._run(job_id)
        except JobCancelled:
            self.store.note(job_id, "cancelled")
        except Exception as exc:  # a bad file must not kill the worker thread
            self._fail(job_id, exc)

    # -- steps -------------------------------------------------------------

    def _run(self, job_id: str) -> None:
        job = self._require(job_id)
        tools = resolve(self.settings)
        source = self._source(job_id, job)
        info = probe(source, tools)
        self.store.update(
            job_id,
            stage="probing",
            progress=PROBE_END,
            info={
                "duration": info.duration,
                "width": info.width,
                "height": info.height,
                "fps": info.fps,
                "has_audio": info.has_audio,
            },
        )
        self.store.note(
            job_id,
            f"{source.name}: {info.width}x{info.height}, {info.duration:.1f}s"
            + ("" if info.has_audio else ", no audio"),
        )

        clips_limit, render_mode = self._limits(job)
        transcript = self._transcribe(job_id, source, info)
        picks = self._select(
            job_id, job.topic, source, info, transcript, tools, clips=clips_limit
        )
        if not picks:
            raise RuntimeError("No usable moment was found in this video.")

        clips = self._render(job_id, source, picks, transcript, tools, mode=render_mode)
        self.store.update(job_id, clips=clips, status="done", stage="finished", progress=1.0)
        self.store.note(job_id, f"{len(clips)} clip(s) ready")

    def _source(self, job_id: str, job: JobRecord) -> Path:
        directory = self.store.dir(job_id)
        if job.source_path:
            path = self.store.file(job_id, job.source_path)
            if path is None or not path.exists():
                raise RuntimeError("The source file is missing from the job folder.")
            return path
        if not job.source_url:
            raise RuntimeError("This job has no source.")
        self.store.update(job_id, stage="downloading", progress=0.02)
        self.store.note(job_id, "downloading the source")
        path = download(job.source_url, directory / "source", max_mb=self.settings.max_upload_mb)
        self.store.update(
            job_id, source_path=path.name, source=path.name, stage="probing"
        )
        return path

    def _transcribe(self, job_id: str, source: Path, info: MediaInfo) -> Transcript | None:
        if not info.has_audio:
            self.store.note(job_id, "no audio track: nothing to rank, spreading clips evenly")
            return None
        self.store.update(job_id, stage="transcribing", progress=PROBE_END + 0.02)
        try:
            result = transcribe(source, model=self.settings.transcribe_model)
        except TranscribeError as exc:
            self.store.note(job_id, f"transcription failed, ranking the audio instead: {exc}")
            return None
        if result is None:
            self.store.note(job_id, "no speech recogniser installed: ranking the audio instead")
            return None
        transcribe_file.save(self.store.dir(job_id) / TRANSCRIPT_FILE, result)
        self.store.note(
            job_id,
            f"transcribed {len(result.segments)} segment(s) with {result.backend}",
        )
        self.store.update(job_id, stage="selecting", progress=TRANSCRIBE_END)
        return result

    def _limits(self, job: JobRecord) -> tuple[int, str]:
        """The job's own choices, falling back to the server's defaults."""
        clips = job.clips_limit or self.settings.clips_per_job
        mode = job.render_mode or self.settings.render_mode
        return clips, mode

    def _select(
        self,
        job_id: str,
        topic: str,
        source: Path,
        info: MediaInfo,
        transcript: Transcript | None,
        tools,
        clips: int = 0,
    ) -> list[Pick]:
        settings = self.settings
        limit = clips or settings.clips_per_job
        self.store.update(job_id, stage="selecting", progress=TRANSCRIBE_END + 0.01)
        window_seconds = min(settings.clip_max_seconds, max(settings.clip_min_seconds, 30.0))

        if transcript is not None:
            windows = build_windows(
                list(transcript.segments),
                target=settings.window_seconds,
                overlap=settings.window_overlap_seconds,
            )
            for window in windows:
                score_window(window, position=window.start / max(1.0, info.duration))
            if topic:
                topic_terms = apply_topic(windows, topic)
                if topic_terms and best_match(windows) <= 0:
                    self.store.note(
                        job_id,
                        "no window mentions the topic; returning the best moments anyway",
                    )
            chosen = pick(
                windows,
                limit=limit,
                min_seconds=settings.clip_min_seconds,
                max_seconds=settings.clip_max_seconds,
                total=info.duration,
            )
            revised = None
            if topic and settings.llm_enabled:
                revised = self._revise(job_id, topic, chosen, transcript, info, limit)
            if revised:
                picks = revised
            else:
                picks = self._named(job_id, chosen, topic)
        else:
            if topic:
                self.store.note(
                    job_id,
                    "a topic needs a transcript: enable transcription to match it",
                )
            picks = self._picks_without_words(
                job_id, source, info, window_seconds, tools, clips=limit
            )

        self.store.note(
            job_id,
            f"selected {len(picks)} moment(s) from "
            + ("the transcript" if transcript is not None else "the audio"),
        )
        return picks

    def _named(self, job_id: str, windows: list[Window], topic: str) -> list[Pick]:
        suggestions = self._suggestions(job_id, windows, topic)
        picks = []
        for position, window in enumerate(windows, start=1):
            suggestion = suggestions.get(position)
            picks.append(
                Pick(
                    start=window.start,
                    end=window.end,
                    title=suggestion.title if suggestion else short_title(window.text, window.start),
                    score=suggestion.score if suggestion else window.score,
                    basis="model" if suggestion else "transcript",
                )
            )
        return picks

    def _suggestions(
        self, job_id: str, windows: list[Window], topic: str = ""
    ) -> dict[int, Suggestion]:
        """Ask the configured model to re-title and re-score the shortlist.

        The selector has already decided which moments are candidates; the
        model only ranks and names them, and anything it gets wrong is dropped
        rather than allowed to reshape the job.
        """
        settings = self.settings
        if not settings.llm_enabled or not windows:
            return {}
        try:
            suggestions = rerank(
                [window.text for window in windows],
                base_url=settings.llm_base_url,
                model=settings.llm_model,
                api_key=settings.llm_api_key,
                limit=len(windows),
                topic=topic,
            )
        except LlmError as exc:
            self.store.note(job_id, f"model re-ranking skipped: {exc}")
            return {}
        self.store.note(job_id, f"model re-ranked {len(suggestions)} moment(s)")
        return {suggestion.index: suggestion for suggestion in suggestions}

    def _revise(
        self,
        job_id: str,
        topic: str,
        chosen: list[Window],
        transcript: Transcript,
        info: MediaInfo,
        limit: int = 0,
    ) -> list[Pick] | None:
        """Let the model move the boundaries around the topic, or give a reason."""
        settings = self.settings
        context, neighbours = self._neighbourhood(transcript, chosen)
        try:
            revisions = revision_step.propose(
                topic=topic,
                candidates=[(window.start, window.end) for window in chosen],
                context=context,
                neighbours=neighbours,
                total=info.duration,
                min_seconds=settings.clip_min_seconds,
                max_seconds=settings.clip_max_seconds,
                base_url=settings.llm_base_url,
                model=settings.llm_model,
                api_key=settings.llm_api_key,
            )
        except revision_step.NoAnswer as exc:
            self.store.note(job_id, f"nothing in the material answers the topic: {exc}")
            return None
        except LlmError as exc:
            self.store.note(job_id, f"topic revision skipped: {exc}")
            return None

        self.store.note(job_id, f"model proposed {len(revisions)} clip(s) for the topic")
        picks = []
        for revision in revisions[: limit or settings.clips_per_job]:
            score = max(
                (
                    window.score
                    for window in chosen
                    if min(revision.end, window.end) > max(revision.start, window.start)
                ),
                default=0.0,
            )
            picks.append(
                Pick(
                    start=revision.start,
                    end=revision.end,
                    title=revision.title,
                    score=score,
                    basis="revision",
                )
            )
        return picks or None

    @staticmethod
    def _neighbourhood(
        transcript: Transcript, chosen: list[Window]
    ) -> tuple[str, str]:
        return revision_step.neighbourhood(
            transcript.segments, chosen[0].start, chosen[-1].end
        )

    def _picks_without_words(
        self,
        job_id: str,
        source: Path,
        info: MediaInfo,
        clip_seconds: float,
        tools,
        clips: int = 0,
    ) -> list[Pick]:
        windows: list[Window] = []
        if info.has_audio:
            wav = self.store.dir(job_id) / "audio.wav"
            try:
                extract_audio(source, wav, tools)
                windows = windows_from_audio(
                    wav,
                    count=clips or self.settings.clips_per_job,
                    clip_seconds=clip_seconds,
                    total=info.duration,
                )
            except MediaError as exc:
                self.store.note(job_id, f"could not read the audio: {exc}")
            finally:
                wav.unlink(missing_ok=True)

        if not windows:
            windows = self._even_spread(info.duration, clip_seconds, clips)

        return [
            Pick(
                start=w.start,
                end=w.end,
                title=short_title("", w.start),
                score=w.score,
                basis="energy" if info.has_audio else "even",
            )
            for w in windows
        ]

    def _even_spread(
        self, total: float, clip_seconds: float, clips: int = 0
    ) -> list[Window]:
        wanted = clips or self.settings.clips_per_job
        count = min(wanted, max(1, int(total // max(1.0, clip_seconds))))
        step = total / count
        windows: list[Window] = []
        for slot in range(count):
            centre = (slot + 0.5) * step
            start = max(0.0, centre - clip_seconds / 2)
            end = min(total, start + clip_seconds)
            windows.append(Window(start=round(start, 3), end=round(end, 3), text="", score=0.0))
        return windows

    def _render(
        self,
        job_id: str,
        source: Path,
        picks: list[Pick],
        transcript: Transcript | None,
        tools,
        mode: str = "",
    ) -> list[ClipRecord]:
        directory = self.store.dir(job_id)
        self.store.update(job_id, stage="rendering", progress=RENDER_START)
        clips: list[ClipRecord] = []
        span = RENDER_END - RENDER_START

        for position, moment in enumerate(picks, start=1):
            if not self._alive(job_id):
                self._cleanup(directory)
                raise JobCancelled()
            stem = f"clip_{position:02d}"
            temporary = directory / f"cut_{position:02d}.mp4"
            rendered = directory / f"{stem}.mp4"
            try:
                cut(source, temporary, moment.start, moment.end, tools)
                compose(
                    temporary,
                    rendered,
                    tools,
                    mode=mode or self.settings.render_mode,
                    width=self.settings.width,
                    height=self.settings.height,
                )
                subtitles = self._attach_subtitles(
                    job_id, directory, stem, rendered, moment, transcript, tools
                )
            finally:
                temporary.unlink(missing_ok=True)

            spoken = self._clip_text(directory, stem, moment, transcript)
            clips.append(
                ClipRecord(
                    index=position,
                    filename=rendered.name,
                    title=moment.title,
                    start=moment.start,
                    end=moment.end,
                    score=moment.score,
                    subtitles=subtitles.name if subtitles else "",
                    transcript=spoken.name if spoken else "",
                )
            )
            self.store.update(
                job_id, progress=round(RENDER_START + span * position / len(picks), 3)
            )
            self.store.note(job_id, f"clip {position}/{len(picks)} rendered")
        return clips

    def _clip_text(
        self, directory: Path, stem: str, moment: Pick, transcript: Transcript | None
    ) -> Path | None:
        """Keep what is said in the clip next to it: captions, packages and search."""
        if transcript is None:
            return None
        words = " ".join(
            segment.text.strip()
            for segment in transcript.segments
            if segment.end > moment.start and segment.start < moment.end
        ).strip()
        if not words:
            return None
        path = directory / f"{stem}.txt"
        path.write_text(words, encoding="utf-8")
        return path

    def _attach_subtitles(
        self,
        job_id: str,
        directory: Path,
        stem: str,
        rendered: Path,
        moment: Pick,
        transcript: Transcript | None,
        tools,
    ) -> Path | None:
        if not self.settings.subtitles or transcript is None:
            return None
        lines = [
            (segment.start, segment.end, segment.text)
            for segment in transcript.segments
            if segment.end > moment.start and segment.start < moment.end
        ]
        body = build_srt(lines, offset=moment.start, duration=moment.end - moment.start)
        if not body.strip():
            return None
        subtitles = directory / f"{stem}.srt"
        subtitles.write_text(body, encoding="utf-8")
        captioned = directory / f"{stem}.captioned.mp4"
        try:
            attach(rendered, subtitles, captioned, tools)
        except MediaError as exc:
            captioned.unlink(missing_ok=True)
            self.store.note(job_id, f"clip {stem}: subtitles skipped ({exc})")
            return subtitles
        captioned.replace(rendered)
        return subtitles

    # -- helpers -----------------------------------------------------------

    def _require(self, job_id: str) -> JobRecord:
        job = self.store.get(job_id)
        if job is None:
            raise RuntimeError("The job disappeared.")
        return job

    def _alive(self, job_id: str) -> bool:
        job = self.store.get(job_id)
        return job is not None and job.status == "running"

    def _cleanup(self, directory: Path) -> None:
        for leftover in directory.glob("cut_*.mp4"):
            leftover.unlink(missing_ok=True)

    def _fail(self, job_id: str, exc: Exception) -> None:
        message = str(exc).strip() or exc.__class__.__name__
        if len(message) > 600:
            message = message[:597] + "…"
        self.store.note(job_id, f"failed: {message}")
        self.store.update(job_id, status="failed", stage="failed", error=message)
