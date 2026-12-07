from pathlib import Path

import pytest

import shortify.pipeline as pipeline_module
from shortify.media.probe import MediaInfo
from shortify.pipeline import Pipeline
from shortify.select.llm import LlmError, Suggestion
from shortify.select.types import Segment
from shortify.settings import Settings
from shortify.store import JobStore
from shortify.transcribe import Transcript

INFO = MediaInfo(duration=120.0, width=1920, height=1080, fps=30.0, audio_codec="aac")
TRANSCRIPT = Transcript(
    segments=(
        Segment(0.0, 40.0, "why you never ask for the thing you actually want"),
        Segment(60.0, 100.0, "and here is how to fix it in three steps"),
    ),
    backend="fake",
)


@pytest.fixture
def prepared(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        clips_per_job=5,
        clip_min_seconds=15,
        clip_max_seconds=60,
        llm_base_url="http://model/v1",
        llm_model="test-model",
    )
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="talk.mp4")
    store.update(job.id, status="running")
    return Pipeline(settings, store), store, job.id


def test_model_titles_and_scores_replace_the_heuristic(monkeypatch, prepared):
    pipeline, store, job_id = prepared
    monkeypatch.setattr(
        pipeline_module,
        "rerank",
        lambda texts, **kwargs: [Suggestion(index=1, title="The one thing", score=91.0)],
    )
    picks = pipeline._select(job_id, "", Path("source.mp4"), INFO, TRANSCRIPT, tools=None)
    assert picks[0].title == "The one thing"
    assert picks[0].score == 91.0
    assert picks[0].basis == "model"
    assert any("re-ranked" in line for line in store.get(job_id).log)


def test_a_model_failure_keeps_the_local_choice(monkeypatch, prepared):
    pipeline, store, job_id = prepared

    def broken(texts, **kwargs):
        raise LlmError("down")

    monkeypatch.setattr(pipeline_module, "rerank", broken)
    picks = pipeline._select(job_id, "", Path("source.mp4"), INFO, TRANSCRIPT, tools=None)
    assert picks[0].basis == "transcript"
    assert picks[0].title
    assert any("re-ranking skipped" in line for line in store.get(job_id).log)


def test_no_model_configured_means_no_call(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path, clips_per_job=3, clip_min_seconds=15, clip_max_seconds=60)
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="talk.mp4")
    store.update(job.id, status="running")

    def forbidden(*args, **kwargs):
        raise AssertionError("the model should not be called")

    monkeypatch.setattr(pipeline_module, "rerank", forbidden)
    picks = Pipeline(settings, store)._select(
        job.id, "", Path("source.mp4"), INFO, TRANSCRIPT, tools=None
    )
    assert picks and all(pick.basis == "transcript" for pick in picks)
