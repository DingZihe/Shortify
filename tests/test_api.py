import pytest
from fastapi.testclient import TestClient

from shortify.api import create_app
from shortify.settings import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, workers=1, max_upload_mb=1)


@pytest.fixture
def client(settings):
    app = create_app(settings, runner=lambda job_id: None)
    with TestClient(app) as test_client:
        yield test_client


def _upload(client, name="clip.mp4", payload=b"\x00\x00\x00\x18ftypmp42"):
    return client.post("/api/jobs", files={"file": (name, payload, "video/mp4")})


def test_health_and_config(client):
    assert client.get("/api/health").json()["ok"] is True
    config = client.get("/api/config").json()
    assert config["max_upload_mb"] == 1
    assert "clip_min_seconds" in config


def test_upload_creates_a_queued_job(client, settings):
    response = _upload(client)
    assert response.status_code == 201
    job = response.json()
    assert job["status"] == "queued"
    assert len(job["id"]) == 32
    assert job["source"] == "clip.mp4"
    assert (settings.jobs_dir / job["id"] / "source.mp4").exists()

    polled = client.get(f"/api/jobs/{job['id']}").json()
    assert polled["status"] == "queued"


def test_unsupported_type_is_refused(client):
    response = _upload(client, name="notes.txt")
    assert response.status_code == 415
    assert client.get("/api/jobs").json()["jobs"] == []


def test_empty_file_leaves_nothing_behind(client, settings):
    response = _upload(client, payload=b"")
    assert response.status_code == 400
    assert list(settings.jobs_dir.iterdir()) == []


def test_a_file_over_the_limit_is_refused(client, settings):
    response = _upload(client, payload=b"x" * (1024 * 1024 + 10))
    assert response.status_code == 413
    assert list(settings.jobs_dir.iterdir()) == []


def test_file_and_link_are_mutually_exclusive(client):
    response = client.post(
        "/api/jobs",
        files={"file": ("clip.mp4", b"data", "video/mp4")},
        data={"url": "https://example.com/v"},
    )
    assert response.status_code == 400


def test_nothing_to_do_is_refused(client):
    assert client.post("/api/jobs").status_code == 400


def test_a_bad_link_is_refused_before_any_job_exists(client, settings):
    response = client.post("/api/jobs", data={"url": "file:///etc/passwd"})
    assert response.status_code == 400
    assert list(settings.jobs_dir.iterdir()) == []


def test_listing_shows_the_job(client):
    job = _upload(client).json()
    listed = client.get("/api/jobs").json()["jobs"]
    assert [item["id"] for item in listed] == [job["id"]]
    assert "log" not in listed[0]


def test_unknown_job_is_a_404(client):
    assert client.get("/api/jobs/" + "0" * 32).status_code == 404
    assert client.get("/api/jobs/not-an-id").status_code == 404


def test_cancelling_a_queued_job_keeps_its_document(client):
    job = _upload(client).json()
    response = client.delete(f"/api/jobs/{job['id']}")
    assert response.status_code == 202
    polled = client.get(f"/api/jobs/{job['id']}").json()
    assert polled["status"] == "cancelled"


def test_deleting_a_finished_job_removes_it(client):
    job = _upload(client).json()
    client.app.state.store.update(job["id"], status="done")
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 202
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_missing_clip_is_a_404(client):
    job = _upload(client).json()
    assert client.get(f"/api/jobs/{job['id']}/clips/1").status_code == 404
    assert client.get(f"/api/jobs/{job['id']}/clips/1/subtitles").status_code == 404


def test_a_clip_is_served_from_the_job_folder(client, settings):
    job = _upload(client).json()
    directory = settings.jobs_dir / job["id"]
    (directory / "clip_01.mp4").write_bytes(b"fake video")
    client.app.state.store.update(
        job["id"],
        status="done",
        clips=[
            {
                "index": 1,
                "filename": "clip_01.mp4",
                "title": "A moment",
                "start": 0.0,
                "end": 30.0,
                "score": 50.0,
                "subtitles": "",
            }
        ],
    )
    response = client.get(f"/api/jobs/{job['id']}/clips/1")
    assert response.status_code == 200
    assert response.content == b"fake video"
    assert "inline" in response.headers["content-disposition"]


def test_a_topic_travels_with_the_job(client):
    response = client.post(
        "/api/jobs",
        files={"file": ("clip.mp4", b"data", "video/mp4")},
        data={"topic": "  微服务   架构 "},
    )
    assert response.status_code == 201
    assert response.json()["topic"] == "微服务 架构"


def test_an_over_long_topic_is_refused_before_anything_is_created(client, settings):
    response = client.post(
        "/api/jobs", data={"url": "https://example.com/v", "topic": "x" * 301}
    )
    assert response.status_code == 400
    assert list(settings.jobs_dir.iterdir()) == []


def test_the_package_is_only_for_a_finished_job(client):
    job = _upload(client).json()
    assert client.get(f"/api/jobs/{job['id']}/package").status_code == 409


def test_a_finished_job_ships_a_zip(client, settings):
    import io
    import zipfile

    job = _upload(client).json()
    directory = settings.jobs_dir / job["id"]
    (directory / "clip_01.mp4").write_bytes(b"fake video")
    client.app.state.store.update(
        job["id"],
        status="done",
        clips=[
            {
                "index": 1,
                "filename": "clip_01.mp4",
                "title": "one moment",
                "start": 0.0,
                "end": 30.0,
                "score": 50.0,
                "subtitles": "",
                "transcript": "",
            }
        ],
    )
    response = client.get(f"/api/jobs/{job['id']}/package")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert "clip_01.mp4" in archive.namelist()
        assert "submission.json" in archive.namelist()




def test_control_characters_never_reach_the_topic(client):
    topic = "  微服务" + chr(0) + "   架构" + chr(7) + " "
    response = client.post(
        "/api/jobs",
        files={"file": ("clip.mp4", b"data", "video/mp4")},
        data={"topic": topic},
    )
    assert response.status_code == 201
    assert response.json()["topic"] == "微服务 架构"
