import sys
import types

import pytest

from shortify import transcribe as module


class _Piece:
    def __init__(self, start, end, text):
        self.start, self.end, self.text = start, end, text


class _Info:
    language = "en"


def _fake_faster(monkeypatch, pieces):
    created = {}

    class WhisperModel:
        def __init__(self, name, device=None, compute_type=None):
            created["model"] = name

        def transcribe(self, path, vad_filter=False):
            return pieces, _Info()

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = WhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    return created


def test_faster_whisper_segments_are_sorted_and_blank_dropped(monkeypatch, tmp_path):
    created = _fake_faster(
        monkeypatch,
        [_Piece(5.0, 7.0, "  second  "), _Piece(1.0, 2.0, "first"), _Piece(0.0, 0.0, "   ")],
    )
    result = module.transcribe(tmp_path / "a.mp4", model="small")
    assert result.backend == "faster-whisper"
    assert created["model"] == "small"
    assert [(s.start, s.text) for s in result.segments] == [(1.0, "first"), (5.0, "second")]
    assert result.language == "en"
    assert result.words == 2


def test_openai_whisper_is_used_when_faster_is_missing(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # blocks the import

    class Engine:
        def transcribe(self, path):
            return {
                "language": "es",
                "segments": [
                    {"start": 0.0, "end": 2.0, "text": "hola"},
                    {"start": 2.0, "end": 4.0, "text": "qué tal"},
                ],
            }

    fake = types.ModuleType("whisper")
    fake.load_model = lambda name: Engine()
    monkeypatch.setitem(sys.modules, "whisper", fake)

    result = module.transcribe(tmp_path / "b.mp4")
    assert result.backend == "openai-whisper"
    assert [s.text for s in result.segments] == ["hola", "qué tal"]
    assert result.language == "es"


def test_no_recogniser_installed_is_not_an_error(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    monkeypatch.setitem(sys.modules, "whisper", None)
    assert module.transcribe(tmp_path / "c.mp4") is None


def test_a_crashing_backend_is_reported(monkeypatch, tmp_path):
    _fake_faster(monkeypatch, [])

    class Broken:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("CUDA out of memory")

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = Broken
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)

    with pytest.raises(module.TranscribeError):
        module.transcribe(tmp_path / "d.mp4")


def test_silence_is_a_transcribe_error(monkeypatch, tmp_path):
    _fake_faster(monkeypatch, [])
    with pytest.raises(module.TranscribeError):
        module.transcribe(tmp_path / "e.mp4")


def test_a_transcript_round_trips_through_a_file(tmp_path):
    from shortify.select.types import Segment

    transcript = module.Transcript(
        segments=(Segment(0.0, 2.5, "first"), Segment(3.0, 5.0, "second")),
        language="zh",
        backend="fake",
    )
    path = module.save(tmp_path / "transcript.json", transcript)
    assert module.load(path) == transcript


def test_a_broken_transcript_file_reads_as_none(tmp_path):
    path = tmp_path / "transcript.json"
    assert module.load(path) is None
    path.write_text("not json", encoding="utf-8")
    assert module.load(path) is None
    path.write_text('{"segments": [{"start": "x", "end": 2, "text": "a"}, {"start": 1, "end": 0, "text": "b"}]}', encoding="utf-8")
    assert module.load(path) is None
    path.write_text('{"segments": [{"start": 1, "end": 0, "text": "b"}, {"start": 0, "end": 1, "text": " ok  "}]}', encoding="utf-8")
    loaded = module.load(path)
    assert [segment.text for segment in loaded.segments] == ["ok"]


def test_the_pipeline_keeps_the_transcript_in_the_job_folder(monkeypatch, tmp_path):
    from pathlib import Path
    import shortify.pipeline as pipeline_module
    from shortify.media.probe import MediaInfo
    from shortify.select.types import Segment
    from shortify.settings import Settings
    from shortify.store import JobStore

    settings = Settings(data_dir=tmp_path)
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="talk.mp4")
    store.update(job.id, status="running")
    pipeline = pipeline_module.Pipeline(settings, store)
    monkeypatch.setattr(
        pipeline_module,
        "transcribe",
        lambda source, model="": module.Transcript(
            segments=(Segment(0.0, 2.0, "hello"),), backend="fake"
        ),
    )
    info = MediaInfo(duration=10.0, width=640, height=360, fps=25.0, audio_codec="aac")
    result = pipeline._transcribe(job.id, Path("source.mp4"), info)
    assert result is not None
    assert (store.dir(job.id) / module.TRANSCRIPT_FILE).exists()
    assert module.load(store.dir(job.id) / module.TRANSCRIPT_FILE).segments[0].text == "hello"
