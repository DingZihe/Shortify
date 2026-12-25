import pytest
from fastapi.testclient import TestClient

from shortify import api as api_module
from shortify.api import create_app
from shortify.media.tools import MediaError, ffmpeg, resolve
from shortify.settings import Settings


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, workers=1), runner=lambda job_id: None)
    with TestClient(app) as test_client:
        yield test_client


def _job(client, **overrides):
    job = client.post(
        "/api/jobs", files={"file": ("talk.mp4", b"data", "video/mp4")}
    ).json()
    directory = client.app.state.settings.jobs_dir / job["id"]
    (directory / "clip_01.mp4").write_bytes(b"not a real video")
    values = dict(
        status="done",
        info={"duration": 4.0},
        clips=[
            {
                "index": 1,
                "filename": "clip_01.mp4",
                "title": "a moment",
                "start": 0.0,
                "end": 4.0,
                "score": 50.0,
                "subtitles": "",
                "transcript": "",
            }
        ],
    )
    values.update(overrides)
    client.app.state.store.update(job["id"], **values)
    return job["id"], directory


def test_a_cover_for_an_unknown_clip_is_a_404(client):
    job_id, _directory = _job(client)
    assert client.get(f"/api/jobs/{job_id}/clips/9/cover").status_code == 404
    assert client.get("/api/jobs/" + "0" * 32 + "/clips/1/cover").status_code == 404


def test_a_missing_clip_file_is_a_404(client):
    job_id, directory = _job(client)
    (directory / "clip_01.mp4").unlink()
    assert client.get(f"/api/jobs/{job_id}/clips/1/cover").status_code == 404


def test_without_ffmpeg_the_cover_is_a_503(client, monkeypatch):
    job_id, _directory = _job(client)

    def missing(settings):
        raise MediaError("ffmpeg was not found")

    monkeypatch.setattr(api_module, "resolve", missing)
    assert client.get(f"/api/jobs/{job_id}/clips/1/cover").status_code == 503


def test_a_real_clip_gets_a_jpeg_cover_and_keeps_it(client, monkeypatch):
    try:
        tools = resolve(Settings.from_env())
    except MediaError:
        pytest.skip("ffmpeg is not installed")
    monkeypatch.setattr(api_module, "resolve", lambda settings: tools)

    job_id, directory = _job(client)
    clip = directory / "clip_01.mp4"
    ffmpeg(
        tools,
        [
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=2",
            "-c:v", "libx264", "-preset", "ultrafast", str(clip),
        ],
        timeout=120,
    )

    first = client.get(f"/api/jobs/{job_id}/clips/1/cover")
    assert first.status_code == 200
    assert first.headers["content-type"] == "image/jpeg"
    assert first.content[:2] == b"\xff\xd8"  # JPEG start of image
    cover = directory / "cover_01.jpg"
    assert cover.exists()

    # A second request reuses the file rather than asking ffmpeg again.
    calls = []
    monkeypatch.setattr(
        api_module, "grab_cover", lambda *a, **k: calls.append(1) or a[1]
    )
    second = client.get(f"/api/jobs/{job_id}/clips/1/cover")
    assert second.status_code == 200
    assert calls == []


def test_a_trimmed_clip_gets_a_fresh_cover(client, monkeypatch):
    try:
        tools = resolve(Settings.from_env())
    except MediaError:
        pytest.skip("ffmpeg is not installed")
    monkeypatch.setattr(api_module, "resolve", lambda settings: tools)

    job_id, directory = _job(client)
    clip = directory / "clip_01.mp4"
    ffmpeg(
        tools,
        [
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=2",
            "-c:v", "libx264", "-preset", "ultrafast", str(clip),
        ],
        timeout=120,
    )
    assert client.get(f"/api/jobs/{job_id}/clips/1/cover").status_code == 200

    # Touching the clip makes the cached cover older than its source.
    clip.touch()
    import os
    os.utime(directory / "cover_01.jpg", (0, 0))
    calls = []
    monkeypatch.setattr(
        api_module, "grab_cover", lambda *a, **k: calls.append(1) or a[1]
    )
    assert client.get(f"/api/jobs/{job_id}/clips/1/cover").status_code == 200
    assert calls == [1]
