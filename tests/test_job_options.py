from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortify.api import create_app
from shortify.media.probe import MediaInfo
from shortify.media.tools import MediaError, ffmpeg, resolve
from shortify.pipeline import Pipeline
from shortify.select.types import Segment
from shortify.settings import Settings
from shortify.store import JobRecord, JobStore
from shortify.transcribe import Transcript

TALKING = MediaInfo(duration=120.0, width=1920, height=1080, fps=30.0, audio_codec="aac")
TRANSCRIPT = Transcript(
    segments=(
        Segment(0.0, 30.0, "今天我们聊聊团队为什么放弃微服务架构"),
        Segment(60.0, 90.0, "你是否想过如何用三个步骤解决这个问题"),
    ),
    backend="fake",
)


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, workers=1), runner=lambda job_id: None)
    with TestClient(app) as test_client:
        yield test_client


def _submit(client, **data):
    return client.post(
        "/api/jobs",
        files={"file": ("clip.mp4", b"data", "video/mp4")},
        data=data,
    )


def test_the_defaults_apply_when_nothing_is_asked_for(client):
    job = _submit(client).json()
    assert job["clips_limit"] == 0
    assert job["render_mode"] == ""


def test_a_job_can_ask_for_fewer_clips_and_a_framing(client):
    response = _submit(client, clips="3", mode="crop")
    assert response.status_code == 201
    job = response.json()
    assert job["clips_limit"] == 3
    assert job["render_mode"] == "crop"


def test_the_framing_is_case_insensitive(client):
    assert _submit(client, mode=" PAD ").json()["render_mode"] == "pad"


@pytest.mark.parametrize("clips", ["0", "21", "-1"])
def test_an_impossible_clip_count_is_refused(client, clips):
    assert _submit(client, clips=clips).status_code == 400


def test_an_unknown_framing_is_refused(client):
    assert _submit(client, mode="stretch").status_code == 400


def test_config_lists_the_options(client):
    config = client.get("/api/config").json()
    assert config["clips_max"] == 20
    assert config["framing_modes"] == ["blur", "crop", "pad"]


def test_the_pipeline_uses_the_jobs_choices():
    pipeline = Pipeline(
        Settings(data_dir=Path("unused"), clips_per_job=5, render_mode="blur")
    )
    assert pipeline._limits(JobRecord(id="a")) == (5, "blur")
    assert pipeline._limits(
        JobRecord(id="b", clips_limit=2, render_mode="pad")
    ) == (2, "pad")


def test_the_clip_limit_reaches_the_selector(tmp_path):
    settings = Settings(data_dir=tmp_path, clips_per_job=5, window_seconds=30)
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="talk.mp4", clips_limit=1)
    store.update(job.id, status="running")

    picks = Pipeline(settings, store)._select(
        job.id, "", Path("s.mp4"), TALKING, TRANSCRIPT, tools=None, clips=1
    )
    assert len(picks) == 1


def test_a_job_renders_with_its_own_framing_and_count(tmp_path):
    try:
        tools = resolve(Settings.from_env())
    except MediaError:
        pytest.skip("ffmpeg is not installed")

    settings = Settings(
        data_dir=tmp_path,
        workers=1,
        clips_per_job=5,
        clip_min_seconds=3,
        clip_max_seconds=5,
        window_seconds=30,
        subtitles=False,
        ffmpeg_bin=tools.ffmpeg,
        ffprobe_bin=tools.ffprobe or "",
    )
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="sample.mp4", clips_limit=1, render_mode="pad")
    source = store.dir(job.id) / "source.mp4"
    ffmpeg(
        tools,
        [
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=6",
            "-f", "lavfi", "-i", "sine=frequency=300:duration=6",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(source),
        ],
        timeout=120,
    )
    store.update(job.id, source_path="source.mp4")

    Pipeline(settings, store).run(job.id)

    finished = store.get(job.id)
    assert finished.status == "done", finished.error
    assert len(finished.clips) == 1
