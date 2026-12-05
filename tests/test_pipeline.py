import pytest

from shortify.media.probe import probe
from shortify.media.tools import MediaError, ffmpeg, resolve
from shortify.pipeline import Pipeline
from shortify.settings import Settings
from shortify.store import JobStore


def _tools_or_skip():
    try:
        return resolve(Settings.from_env())
    except MediaError:
        pytest.skip("ffmpeg is not installed")


@pytest.fixture
def settings(tmp_path):
    tools = _tools_or_skip()
    return Settings(
        data_dir=tmp_path,
        workers=1,
        clips_per_job=1,
        clip_min_seconds=3,
        clip_max_seconds=5,
        window_seconds=30,
        subtitles=False,
        ffmpeg_bin=tools.ffmpeg,
        ffprobe_bin=tools.ffprobe or "",
    )


def _sample(settings, path):
    tools = resolve(settings)
    ffmpeg(
        tools,
        [
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=6",
            "-f", "lavfi", "-i", "sine=frequency=300:duration=6",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(path),
        ],
        timeout=120,
    )


def test_a_job_becomes_a_vertical_clip(settings):
    store = JobStore(settings.jobs_dir)
    settings.ensure_dirs()
    job = store.create(source="sample.mp4")
    _sample(settings, store.dir(job.id) / "source.mp4")
    store.update(job.id, source_path="source.mp4")

    Pipeline(settings, store).run(job.id)

    finished = store.get(job.id)
    assert finished.status == "done", finished.error
    assert len(finished.clips) == 1
    clip = finished.clips[0]
    assert store.file(job.id, clip.filename).is_file()
    info = probe(store.file(job.id, clip.filename), resolve(settings))
    assert (info.width, info.height) == (1080, 1920)
    assert 3 <= info.duration <= 6


def test_a_missing_source_fails_the_job_with_a_reason(settings):
    store = JobStore(settings.jobs_dir)
    settings.ensure_dirs()
    job = store.create(source="gone.mp4")
    store.update(job.id, source_path="gone.mp4")

    Pipeline(settings, store).run(job.id)

    failed = store.get(job.id)
    assert failed.status == "failed"
    assert "missing" in failed.error.lower()


def test_a_cancelled_job_stops_before_rendering(settings):
    store = JobStore(settings.jobs_dir)
    settings.ensure_dirs()
    job = store.create(source="sample.mp4")
    _sample(settings, store.dir(job.id) / "source.mp4")
    store.update(job.id, source_path="source.mp4")

    pipeline = Pipeline(settings, store)
    store.update(job.id, status="cancelled")
    pipeline.run(job.id)  # not "queued": the run is a no-op
    assert store.get(job.id).clips == []
