import pytest
from fastapi.testclient import TestClient

from shortify.api import create_app
from shortify.settings import Settings


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, workers=1), runner=lambda job_id: None)
    with TestClient(app) as test_client:
        yield test_client


def _job_with_two_clips(client, *, status="done"):
    job = client.post(
        "/api/jobs", files={"file": ("talk.mp4", b"data", "video/mp4")}
    ).json()
    directory = client.app.state.settings.jobs_dir / job["id"]
    for index in (1, 2):
        (directory / f"clip_{index:02d}.mp4").write_bytes(b"video")
        (directory / f"clip_{index:02d}.srt").write_bytes(b"srt")
        (directory / f"clip_{index:02d}.txt").write_bytes(b"words")
        (directory / f"cover_{index:02d}.jpg").write_bytes(b"jpeg")
    client.app.state.store.update(
        job["id"],
        status=status,
        clips=[
            {
                "index": index,
                "filename": f"clip_{index:02d}.mp4",
                "title": f"clip {index}",
                "start": float(index),
                "end": float(index) + 10.0,
                "score": 50.0,
                "subtitles": f"clip_{index:02d}.srt",
                "transcript": f"clip_{index:02d}.txt",
            }
            for index in (1, 2)
        ],
    )
    return job["id"], directory


def test_removing_a_clip_takes_its_files_and_leaves_the_other(client):
    job_id, directory = _job_with_two_clips(client)

    response = client.delete(f"/api/jobs/{job_id}/clips/1")

    assert response.status_code == 200
    indices = [clip["index"] for clip in response.json()["job"]["clips"]]
    assert indices == [2]
    for suffix in ("mp4", "srt", "txt"):
        assert not (directory / f"clip_01.{suffix}").exists()
        assert (directory / f"clip_02.{suffix}").exists()
    assert not (directory / "cover_01.jpg").exists()
    assert (directory / "cover_02.jpg").exists()


def test_removing_an_unknown_clip_is_a_404(client):
    job_id, _directory = _job_with_two_clips(client)
    assert client.delete(f"/api/jobs/{job_id}/clips/9").status_code == 404
    assert client.delete("/api/jobs/" + "0" * 32 + "/clips/1").status_code == 404


def test_a_running_job_cannot_lose_a_clip(client):
    job_id, _directory = _job_with_two_clips(client, status="running")
    assert client.delete(f"/api/jobs/{job_id}/clips/1").status_code == 409


def test_a_job_with_no_clips_left_has_no_package(client):
    job_id, _directory = _job_with_two_clips(client)
    assert client.delete(f"/api/jobs/{job_id}/clips/1").status_code == 200
    assert client.delete(f"/api/jobs/{job_id}/clips/2").status_code == 200
    assert client.get(f"/api/jobs/{job_id}/package").status_code == 409
