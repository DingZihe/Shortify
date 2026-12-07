from pathlib import Path

import pytest

import shortify.pipeline as pipeline_module
from shortify.media.probe import MediaInfo
from shortify.pipeline import Pipeline
from shortify.select.revisions import NoAnswer, Revision
from shortify.select.types import Segment, Window
from shortify.settings import Settings
from shortify.store import JobStore
from shortify.transcribe import Transcript

TALKING = MediaInfo(duration=120.0, width=1920, height=1080, fps=30.0, audio_codec="aac")
SILENT = MediaInfo(duration=120.0, width=1920, height=1080, fps=30.0, audio_codec="")
TRANSCRIPT = Transcript(
    segments=(
        Segment(0.0, 30.0, "今天我们聊聊团队为什么放弃微服务架构"),
        Segment(60.0, 90.0, "你是否想过如何用三个步骤解决这个问题"),
    ),
    backend="fake",
)


@pytest.fixture
def prepared(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        clips_per_job=1,
        clip_min_seconds=15,
        clip_max_seconds=60,
        window_seconds=30,
    )
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="talk.mp4", topic="微服务架构")
    store.update(job.id, status="running")
    return Pipeline(settings, store), store, job.id


def test_without_a_topic_the_highest_score_wins(prepared):
    pipeline, store, job_id = prepared
    picks = pipeline._select(job_id, "", Path("s.mp4"), TALKING, TRANSCRIPT, tools=None)
    assert picks[0].start == 60.0


def test_a_topic_pulls_the_matching_window_first(prepared):
    pipeline, store, job_id = prepared
    picks = pipeline._select(
        job_id, "微服务架构", Path("s.mp4"), TALKING, TRANSCRIPT, tools=None
    )
    assert picks[0].start == 0.0
    assert picks[0].end == 30.0


def test_a_topic_nothing_mentions_is_reported_and_ignored(prepared):
    pipeline, store, job_id = prepared
    picks = pipeline._select(
        job_id, "宏观经济形势", Path("s.mp4"), TALKING, TRANSCRIPT, tools=None
    )
    assert picks
    assert any("no window mentions the topic" in line for line in store.get(job_id).log)


def test_a_topic_without_a_transcript_says_how_to_get_one(prepared):
    pipeline, store, job_id = prepared
    picks = pipeline._select(job_id, "微服务", Path("s.mp4"), SILENT, None, tools=None)
    assert picks
    assert any("a topic needs a transcript" in line for line in store.get(job_id).log)


def test_no_model_means_no_revision_call(monkeypatch, prepared):
    pipeline, store, job_id = prepared

    def forbidden(*args, **kwargs):
        raise AssertionError("the model should not be called")

    monkeypatch.setattr(pipeline_module.revision_step, "propose", forbidden)
    picks = pipeline._select(
        job_id, "微服务架构", Path("s.mp4"), TALKING, TRANSCRIPT, tools=None
    )
    assert picks and all(pick.basis == "transcript" for pick in picks)


def test_the_model_can_replace_the_boundaries(monkeypatch, tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        clips_per_job=5,
        clip_min_seconds=15,
        clip_max_seconds=60,
        window_seconds=30,
        llm_base_url="http://model/v1",
        llm_model="m",
    )
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="talk.mp4", topic="微服务架构")
    store.update(job.id, status="running")

    monkeypatch.setattr(
        pipeline_module.revision_step,
        "propose",
        lambda **kwargs: [Revision(start=5.0, end=58.0, title="with the premise", reason="r")],
    )
    picks = Pipeline(settings, store)._select(
        job.id, "微服务架构", Path("s.mp4"), TALKING, TRANSCRIPT, tools=None
    )
    assert [pick.basis for pick in picks] == ["revision"]
    assert picks[0].title == "with the premise"
    assert (picks[0].start, picks[0].end) == (5.0, 58.0)


def test_a_firm_no_keeps_the_local_picks(monkeypatch, tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        clips_per_job=5,
        clip_min_seconds=15,
        clip_max_seconds=60,
        window_seconds=30,
        llm_base_url="http://model/v1",
        llm_model="m",
    )
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="talk.mp4", topic="定价策略")
    store.update(job.id, status="running")

    def refuses(**kwargs):
        raise NoAnswer("nothing about pricing")

    monkeypatch.setattr(pipeline_module.revision_step, "propose", refuses)
    monkeypatch.setattr(pipeline_module, "rerank", lambda *a, **k: [])
    picks = Pipeline(settings, store)._select(
        job.id, "定价策略", Path("s.mp4"), TALKING, TRANSCRIPT, tools=None
    )
    assert picks
    assert any("nothing in the material answers" in line for line in store.get(job.id).log)


def test_the_neighbourhood_separates_the_candidates_from_their_surroundings(prepared):
    pipeline, _store, _job_id = prepared
    context, neighbours = pipeline._neighbourhood(TRANSCRIPT, [Window(0, 30, "")])
    assert "微服务" in context
    assert "三个步骤" not in context
    assert "三个步骤" in neighbours
