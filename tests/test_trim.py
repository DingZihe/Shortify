import pytest
from fastapi.testclient import TestClient

from shortify import trim as trimming
from shortify.api import create_app
from shortify.media.probe import probe
from shortify.media.tools import MediaError, ffmpeg, resolve
from shortify.media.vertical import compose
from shortify.settings import Settings
from shortify.store import ClipRecord, JobRecord, JobStore
from shortify.transcribe import TRANSCRIPT_FILE, Transcript, save as save_transcript
from shortify.select.types import Segment


def _job(duration=120.0, **overrides):
    values = dict(
        id="a" * 32,
        status="done",
        info={"duration": duration},
        source_path="source.mp4",
    )
    values.update(overrides)
    return JobRecord(**values)


def test_a_range_is_checked_against_the_band_and_the_source():
    settings = Settings(clip_min_seconds=15, clip_max_seconds=60)
    job = _job(duration=120.0)
    assert trimming.validate(job, 10, 70, settings) == (10.0, 70.0)
    for start, end in [
        (10, 10),
        (10, 5),
        (-1, 30),
        (10, 10.5),
        (10, 100),
        (90, 200),
        ("x", 40),
        (10, None),
    ]:
        with pytest.raises(trimming.TrimError):
            trimming.validate(job, start, end, settings)


def test_not_a_number_is_a_trim_error():
    with pytest.raises(trimming.TrimError, match="number"):
        trimming.validate(_job(), float("nan"), 30, Settings())


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, workers=1), runner=lambda job_id: None)
    with TestClient(app) as test_client:
        yield test_client


def _job_with_clip(client, *, status="done", source_path=""):
    job = client.post(
        "/api/jobs", files={"file": ("talk.mp4", b"data", "video/mp4")}
    ).json()
    directory = client.app.state.settings.jobs_dir / job["id"]
    (directory / "clip_01.mp4").write_bytes(b"fake")
    if source_path:
        (directory / source_path).write_bytes(b"fake source")
    client.app.state.store.update(
        job["id"],
        status=status,
        info={"duration": 120.0},
        source_path=source_path,
        clips=[
            {
                "index": 1,
                "filename": "clip_01.mp4",
                "title": "a moment",
                "start": 0.0,
                "end": 30.0,
                "score": 50.0,
                "subtitles": "",
                "transcript": "",
            }
        ],
    )
    return job["id"]


def test_trimming_needs_a_finished_job(client):
    job_id = _job_with_clip(client, status="running", source_path="source.mp4")
    response = client.post(
        f"/api/jobs/{job_id}/clips/1/trim", json={"start": 0, "end": 10}
    )
    assert response.status_code == 409


def test_trimming_needs_the_clip(client):
    job_id = _job_with_clip(client, source_path="source.mp4")
    response = client.post(
        f"/api/jobs/{job_id}/clips/9/trim", json={"start": 0, "end": 10}
    )
    assert response.status_code == 404


def test_trimming_needs_a_body_with_numbers(client):
    job_id = _job_with_clip(client, source_path="source.mp4")
    assert client.post(f"/api/jobs/{job_id}/clips/1/trim", content=b"not json").status_code == 400
    assert client.post(
        f"/api/jobs/{job_id}/clips/1/trim", json={"start": 5, "end": 1}
    ).status_code == 400


def test_trimming_needs_the_source(client):
    job_id = _job_with_clip(client, source_path="")
    response = client.post(
        f"/api/jobs/{job_id}/clips/1/trim", json={"start": 0, "end": 10}
    )
    assert response.status_code == 409
    assert "source" in response.json()["detail"].lower()


def _ffmpeg_or_skip():
    try:
        return resolve(Settings.from_env())
    except MediaError:
        pytest.skip("ffmpeg is not installed")


def _prepared(tmp_path, tools):
    settings = Settings(
        data_dir=tmp_path,
        clips_per_job=1,
        clip_min_seconds=3,
        clip_max_seconds=60,
        subtitles=True,
        ffmpeg_bin=tools.ffmpeg,
        ffprobe_bin=tools.ffprobe or "",
    )
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    job = store.create(source="talk.mp4")
    directory = store.dir(job.id)
    source = directory / "source.mp4"
    ffmpeg(
        tools,
        [
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=8",
            "-f", "lavfi", "-i", "sine=frequency=300:duration=8",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(source),
        ],
        timeout=120,
    )
    clip = ClipRecord(index=1, filename="clip_01.mp4", title="old title",
                      start=0.0, end=4.0, score=50.0)
    store.update(
        job.id,
        status="done",
        source_path="source.mp4",
        info={"duration": 8.0},
        clips=[clip],
    )
    transcript = Transcript(
        segments=(
            Segment(0.5, 1.5, "first words"),
            Segment(2.0, 3.0, "second words"),
            Segment(5.0, 6.0, "outside the trim"),
        ),
        backend="fake",
    )
    save_transcript(directory / TRANSCRIPT_FILE, transcript)
    return settings, store, store.get(job.id), clip


def test_a_trimmed_clip_is_framed_captioned_and_recorded(tmp_path):
    tools = _ffmpeg_or_skip()
    settings, store, job, clip = _prepared(tmp_path, tools)

    updated = trimming.trim(
        job, store, clip, start=1.0, end=3.5,
        title="new title", settings=settings, tools=tools,
    )

    assert (updated.start, updated.end) == (1.0, 3.5)
    assert updated.title == "new title"
    directory = store.dir(job.id)
    info = probe(directory / "clip_01.mp4", tools)
    assert (info.width, info.height) == (1080, 1920)
    assert info.duration == pytest.approx(2.5, abs=0.3)

    srt = (directory / "clip_01.srt").read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:00,500" in srt
    assert "00:00:01,000 --> 00:00:02,000" in srt
    assert "outside the trim" not in srt

    words = (directory / "clip_01.txt").read_text(encoding="utf-8")
    assert "first words" in words and "second words" in words
    assert "outside" not in words

    stored = store.get(job.id)
    assert [(c.start, c.end, c.title) for c in stored.clips] == [(1.0, 3.5, "new title")]


def test_the_title_is_kept_when_no_new_one_is_given(tmp_path):
    tools = _ffmpeg_or_skip()
    settings, store, job, clip = _prepared(tmp_path, tools)
    updated = trimming.trim(job, store, clip, start=0.0, end=2.0, settings=settings, tools=tools)
    assert updated.title == "old title"


def test_the_trim_endpoint_returns_the_updated_job(tmp_path):
    tools = _ffmpeg_or_skip()
    settings, store, job, _clip = _prepared(tmp_path, tools)
    app = create_app(settings, runner=lambda job_id: None)
    with TestClient(app) as client:
        response = client.post(
            f"/api/jobs/{job.id}/clips/1/trim",
            json={"start": 1.0, "end": 3.0, "title": "via api"},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["clip"]["title"] == "via api"
    assert body["clip"]["start"] == 1.0
    assert body["job"]["clips"][0]["end"] == 3.0
