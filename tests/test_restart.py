import time

from fastapi.testclient import TestClient

from shortify.api import create_app
from shortify.settings import Settings
from shortify.store import JobStore


def _wait_for(predicate, seconds=3.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_a_queued_job_is_handed_to_a_worker_at_startup(tmp_path):
    settings = Settings(data_dir=tmp_path, workers=1, cleanup_minutes=0)
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    waiting = store.create(source="talk.mp4")
    started: list[str] = []

    app = create_app(settings, runner=lambda job_id: started.append(job_id))
    with TestClient(app):
        assert _wait_for(lambda: waiting.id in started)
    assert started == [waiting.id]


def test_a_running_job_is_closed_as_interrupted_not_resumed(tmp_path):
    settings = Settings(data_dir=tmp_path, workers=1, cleanup_minutes=0)
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    running = store.create(source="talk.mp4")
    store.update(running.id, status="running")
    started: list[str] = []

    app = create_app(settings, runner=lambda job_id: started.append(job_id))
    with TestClient(app):
        pass

    assert started == []
    closed = store.get(running.id)
    assert closed.status == "failed"
    assert closed.stage == "interrupted"
    assert "restarted" in closed.error


def test_finished_jobs_are_not_run_again(tmp_path):
    settings = Settings(data_dir=tmp_path, workers=1, cleanup_minutes=0)
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    done = store.create(source="talk.mp4")
    store.update(done.id, status="done")
    started: list[str] = []

    app = create_app(settings, runner=lambda job_id: started.append(job_id))
    with TestClient(app):
        pass
    assert started == []
