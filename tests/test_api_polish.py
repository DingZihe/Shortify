import pytest
from fastapi.testclient import TestClient

from shortify import api as api_module
from shortify.api import create_app, _safe_name
from shortify.media.tools import MediaError, Tools
from shortify.settings import Settings


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, workers=1), runner=lambda job_id: None)
    with TestClient(app) as test_client:
        yield test_client


def _done_job(client, *, title="A moment", index=1):
    job = client.post(
        "/api/jobs", files={"file": ("talk.mp4", b"data", "video/mp4")}
    ).json()
    directory = client.app.state.settings.jobs_dir / job["id"]
    filename = f"clip_{index:02d}.mp4"
    (directory / filename).write_bytes(b"fake video")
    client.app.state.store.update(
        job["id"],
        status="done",
        clips=[
            {
                "index": index,
                "filename": filename,
                "title": title,
                "start": 0.0,
                "end": 30.0,
                "score": 50.0,
                "subtitles": "",
                "transcript": "",
            }
        ],
    )
    return job["id"]


def test_safe_name_turns_a_title_into_a_file_name():
    assert _safe_name("The one thing: nobody tells you!", "clip_01.mp4") == (
        "The-one-thing-nobody-tells-you.mp4"
    )
    assert _safe_name("为什么放弃微服务", "clip_01.mp4") == "clip_01.mp4"
    assert _safe_name("   ", "clip_01.mp4") == "clip_01.mp4"


def test_a_download_is_named_after_the_title(client):
    job_id = _done_job(client, title="Why teams drop microservices")
    response = client.get(f"/api/jobs/{job_id}/clips/1?download=1")
    assert response.status_code == 200
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="Why-teams-drop-microservices.mp4"'
    )


def test_an_inline_clip_keeps_its_own_name(client):
    job_id = _done_job(client, title="Why teams drop microservices")
    response = client.get(f"/api/jobs/{job_id}/clips/1")
    assert 'filename="clip_01.mp4"' in response.headers["content-disposition"]


def test_a_chinese_title_falls_back_instead_of_mangling_the_header(client):
    job_id = _done_job(client, title="为什么放弃微服务")
    response = client.get(f"/api/jobs/{job_id}/clips/1?download=1")
    assert 'filename="clip_01.mp4"' in response.headers["content-disposition"]


def test_health_reports_ffmpeg(monkeypatch, client):
    monkeypatch.setattr(api_module, "resolve", lambda settings: Tools(ffmpeg="ffmpeg"))
    assert client.get("/api/health").json()["ffmpeg"] is True


def test_health_says_when_ffmpeg_is_missing(monkeypatch, client):
    def missing(settings):
        raise MediaError("not found")

    monkeypatch.setattr(api_module, "resolve", missing)
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert body["ffmpeg"] is False


def test_the_job_list_can_be_filtered_by_status(client):
    store = client.app.state.store
    done = store.create(source="a.mp4")
    store.update(done.id, status="done")
    failed = store.create(source="b.mp4")
    store.update(failed.id, status="failed")
    store.create(source="c.mp4")

    listed = client.get("/api/jobs", params={"status": "done"}).json()["jobs"]
    assert [job["id"] for job in listed] == [done.id]
    assert len(client.get("/api/jobs", params={"status": "failed"}).json()["jobs"]) == 1
    assert len(client.get("/api/jobs").json()["jobs"]) == 3


def test_an_unknown_status_is_refused(client):
    assert client.get("/api/jobs", params={"status": "sleeping"}).status_code == 400


def test_a_clip_url_carrying_a_cache_buster_is_still_served(client):
    job_id = _done_job(client)
    response = client.get(f"/api/jobs/{job_id}/clips/1?v=1.0-3.5")
    assert response.status_code == 200
    assert response.content == b"fake video"
