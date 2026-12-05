import pytest
from fastapi.testclient import TestClient

from shortify.api import create_app
from shortify.settings import Settings


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, workers=1), runner=lambda job_id: None)
    with TestClient(app) as test_client:
        yield test_client


def test_the_interface_is_served_at_the_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "shortify" in response.text.lower()


def test_static_files_are_served(client):
    css = client.get("/styles.css")
    assert css.status_code == 200
    assert "--accent" in css.text
    script = client.get("/app.js")
    assert script.status_code == 200
    assert "schedulePoll" in script.text


def test_the_api_is_not_shadowed_by_the_static_mount(client):
    response = client.get("/api/config")
    assert response.status_code == 200
    assert "clip_min_seconds" in response.json()


def test_unknown_paths_are_404(client):
    assert client.get("/does-not-exist.js").status_code == 404
    assert client.get("/../pyproject.toml").status_code == 404


def test_subtitles_are_served_as_text(client):
    job = client.post(
        "/api/jobs", files={"file": ("clip.mp4", b"data", "video/mp4")}
    ).json()
    directory = client.app.state.settings.jobs_dir / job["id"]
    (directory / "clip_01.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    client.app.state.store.update(
        job["id"],
        status="done",
        clips=[
            {
                "index": 1,
                "filename": "clip_01.mp4",
                "title": "one",
                "start": 0.0,
                "end": 1.0,
                "score": 1.0,
                "subtitles": "clip_01.srt",
            }
        ],
    )
    response = client.get(f"/api/jobs/{job['id']}/clips/1/subtitles")
    assert response.status_code == 200
    assert "00:00:01,000" in response.text
