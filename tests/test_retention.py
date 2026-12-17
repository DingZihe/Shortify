import time

import pytest
from fastapi.testclient import TestClient

from shortify.api import create_app
from shortify.settings import Settings
from shortify.store import JobStore


@pytest.fixture
def store(tmp_path):
    settings = Settings(data_dir=tmp_path)
    settings.ensure_dirs()
    return JobStore(settings.jobs_dir)


def _job(store, *, status="done", age_hours=0.0, size=0, name="talk.mp4"):
    job = store.create(source=name)
    store.update(job.id, status=status)
    if size:
        (store.dir(job.id) / "clip_01.mp4").write_bytes(b"x" * size)
    if age_hours:
        stamp = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age_hours * 3600)
        )
        # Rewrite updated_at without touching the rest of the document.
        import json

        path = store.dir(job.id) / "job.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["updated_at"] = stamp
        payload["created_at"] = stamp
        path.write_text(json.dumps(payload), encoding="utf-8")
    return job


def test_old_finished_jobs_are_removed_and_fresh_ones_kept(store):
    old = _job(store, age_hours=48)
    fresh = _job(store, age_hours=1)
    removed = store.prune(retention_hours=24, max_mb=0)
    assert removed == [old.id]
    assert store.get(fresh.id) is not None


def test_open_jobs_are_never_removed(store):
    queued = _job(store, status="queued", age_hours=500)
    running = _job(store, status="running", age_hours=500)
    removed = store.prune(retention_hours=1, max_mb=0)
    assert removed == []
    assert store.get(queued.id) is not None
    assert store.get(running.id) is not None


def test_a_zero_retention_keeps_everything_by_age(store):
    old = _job(store, age_hours=10_000)
    assert store.prune(retention_hours=0, max_mb=0) == []
    assert store.get(old.id) is not None


def test_the_size_cap_removes_the_oldest_finished_first(store):
    oldest = _job(store, age_hours=30, size=600_000)
    middle = _job(store, age_hours=20, size=600_000)
    newest = _job(store, age_hours=1, size=600_000)
    removed = store.prune(retention_hours=0, max_mb=1)  # 1.8 MB of jobs, 1 MB cap
    assert removed == [oldest.id, middle.id]
    assert store.get(newest.id) is not None


def test_the_size_cap_leaves_open_jobs_alone(store):
    running = _job(store, status="running", age_hours=100, size=5_000_000)
    done = _job(store, age_hours=1, size=10)
    removed = store.prune(retention_hours=0, max_mb=1)
    assert removed == [done.id]
    assert store.get(running.id) is not None


def test_size_counts_everything_in_the_job_folder(store):
    job = store.create(source="a.mp4")
    (store.dir(job.id) / "clip_01.mp4").write_bytes(b"x" * 1000)
    (store.dir(job.id) / "clip_01.srt").write_bytes(b"y" * 500)
    assert store.size_bytes(job.id) >= 1500


def test_a_stale_job_is_pruned_when_the_app_starts(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        job_retention_hours=1.0,
        storage_max_mb=0,
        cleanup_minutes=0,
    )
    settings.ensure_dirs()
    store = JobStore(settings.jobs_dir)
    old = _job(store, age_hours=5)
    fresh = _job(store, age_hours=0)

    with TestClient(create_app(settings, runner=lambda job_id: None)) as client:
        jobs = client.get("/api/jobs").json()["jobs"]
        ids = {job["id"] for job in jobs}

    assert old.id not in ids
    assert fresh.id in ids


def test_the_limits_are_reported_by_config(tmp_path):
    settings = Settings(
        data_dir=tmp_path, job_retention_hours=12.0, storage_max_mb=250, cleanup_minutes=0
    )
    with TestClient(create_app(settings, runner=lambda job_id: None)) as client:
        config = client.get("/api/config").json()
    assert config["job_retention_hours"] == 12.0
    assert config["storage_max_mb"] == 250
