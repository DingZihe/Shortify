"""Speech to text, optional by design.

Shortify works without any recogniser installed: the selector then ranks the
audio instead of the words (``select.energy``). When one is available it is
used, and a recogniser that crashes is reported as such rather than silently
turning into a worse result.

Two backends are recognised, in this order:

``faster-whisper``  CTranslate2, much faster on a CPU, no torch needed.
``openai-whisper``  the reference implementation, used when the first is absent.

Both are imported lazily so that neither is a dependency of the package.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .select.types import Segment

DEFAULT_MODEL = "base"


class TranscribeError(RuntimeError):
    """A recogniser was present but could not produce a transcript."""


@dataclass(frozen=True)
class Transcript:
    segments: tuple[Segment, ...]
    language: str = ""
    backend: str = ""

    @property
    def text(self) -> str:
        return " ".join(segment.text for segment in self.segments)

    @property
    def words(self) -> int:
        return sum(segment.words for segment in self.segments)


def _clean(raw: list[Segment]) -> tuple[Segment, ...]:
    keep = [
        Segment(start=round(float(s.start), 3), end=round(float(s.end), 3), text=s.text.strip())
        for s in raw
        if s.text and s.text.strip() and s.end > s.start
    ]
    return tuple(sorted(keep, key=lambda s: s.start))


def _faster_whisper(path: Path, model: str) -> Transcript:
    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    engine = WhisperModel(model or DEFAULT_MODEL, device="auto", compute_type="int8")
    pieces, info = engine.transcribe(str(path), vad_filter=True)
    segments = _clean([Segment(s.start, s.end, s.text or "") for s in pieces])
    return Transcript(
        segments=segments,
        language=str(getattr(info, "language", "") or ""),
        backend="faster-whisper",
    )


def _openai_whisper(path: Path, model: str) -> Transcript:
    import whisper  # type: ignore[import-not-found]

    engine = whisper.load_model(model or DEFAULT_MODEL)
    result = engine.transcribe(str(path))
    segments = _clean(
        [
            Segment(item.get("start", 0.0), item.get("end", 0.0), item.get("text", ""))
            for item in result.get("segments", [])
        ]
    )
    return Transcript(
        segments=segments,
        language=str(result.get("language", "") or ""),
        backend="openai-whisper",
    )


BACKENDS = (("faster-whisper", _faster_whisper), ("openai-whisper", _openai_whisper))


def available() -> str | None:
    """The backend that would be used, or None when none is installed."""
    import importlib.util

    for name, _loader in BACKENDS:
        module = name.replace("-", "_")
        try:
            if importlib.util.find_spec(module) is not None:
                return name
        except (ImportError, ValueError):
            continue
    return None


def transcribe(path: Path | str, *, model: str = "") -> Transcript | None:
    """Transcribe ``path``, or return None when nothing can transcribe it."""
    path = Path(path)
    for name, loader in BACKENDS:
        try:
            result = loader(path, model)
        except ImportError:
            continue
        except Exception as exc:  # model download, CUDA, corrupt file…
            raise TranscribeError(f"{name}: {exc}") from exc
        if not result.segments:
            raise TranscribeError(f"{name}: no speech found")
        return result
    return None


# --- the transcript as a file in the job folder ---------------------------

TRANSCRIPT_FILE = "transcript.json"


def save(path: Path | str, transcript: Transcript) -> Path:
    """Write the transcript next to the job so a later edit can re-time it."""
    path = Path(path)
    payload = {
        "language": transcript.language,
        "backend": transcript.backend,
        "segments": [
            {"start": segment.start, "end": segment.end, "text": segment.text}
            for segment in transcript.segments
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load(path: Path | str) -> Transcript | None:
    """Read a saved transcript, or None when the file is missing or unusable.

    Everything in it is treated as data from disk: numbers are coerced to
    floats, text to strings, and a malformed entry is skipped rather than
    allowed to crash a caller.
    """
    path = Path(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    segments: list[Segment] = []
    for item in payload.get("segments") or []:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError):
            continue
        text = " ".join(str(item.get("text") or "").split())
        if text and end > start:
            segments.append(Segment(start=round(start, 3), end=round(end, 3), text=text))
    if not segments:
        return None
    segments.sort(key=lambda segment: segment.start)
    return Transcript(
        segments=tuple(segments),
        language=str(payload.get("language") or ""),
        backend=str(payload.get("backend") or ""),
    )
