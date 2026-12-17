from pathlib import Path

import pytest

from shortify.store import JobStore, timestamp


@pytest.fixture
def store(tmp_path):
    return JobStore(tmp_path / "jobs")


def test_create_writes_a_document_and_a_folder(store):
    job = store.create(source="talk.mp4")
    assert len(job.id) == 32
    assert store.dir(job.id).is_dir()
    assert (store.dir(job.id) / "job.json").is_file()
    assert store.get(job.id).source == "talk.mp4"


def test_update_persists_across_reads(store):
    job = store.create(source="a.mp4")
    store.update(job.id, status="running", stage="probing", progress=0.5)
    reloaded = store.get(job.id)
    assert reloaded.status == "running"
    assert reloaded.stage == "probing"
    assert reloaded.progress == 0.5


def test_unknown_field_is_refused(store):
    job = store.create()
    with pytest.raises(AttributeError):
        store.update(job.id, nonsense=True)


def test_log_is_bounded(store):
    job = store.create()
    for index in range(12):
        store.note(job.id, f"line {index}", keep=5)
    assert len(store.get(job.id).log) == 5
    assert store.get(job.id).log[-1].endswith("line 11")


def test_writes_are_atomic(store):
    job = store.create()
    store.update(job.id, status="running")
    leftovers = list(store.dir(job.id).glob("*.tmp"))
    assert leftovers == []


def test_delete_removes_the_folder(store):
    job = store.create()
    assert store.delete(job.id)
    assert store.get(job.id) is None
    assert not store.dir(job.id).exists()
    assert store.delete(job.id) is False


def test_invalid_ids_are_not_paths(store):
    assert store.get("../../etc/passwd") is None
    with pytest.raises(ValueError):
        store.dir("../../etc/passwd")


def test_file_never_escapes_the_job_folder(store):
    job = store.create()
    (store.dir(job.id) / "clip.mp4").write_bytes(b"x")
    assert store.file(job.id, "clip.mp4").is_file()
    assert store.file(job.id, "../other/clip.mp4") is None
    assert store.file(job.id, str(Path("/etc/passwd"))) is None


def test_recover_closes_running_jobs_and_leaves_queued_ones(store):
    running = store.create(source="a.mp4")
    store.update(running.id, status="running")
    queued = store.create(source="b.mp4")
    done = store.create(source="c.mp4")
    store.update(done.id, status="done")

    assert store.recover() == 1
    assert store.get(running.id).status == "failed"
    assert store.get(running.id).stage == "interrupted"
    assert store.get(queued.id).status == "queued"
    assert store.get(done.id).status == "done"


def test_queued_jobs_are_listed_oldest_first(store):
    first = store.create(source="a.mp4")
    second = store.create(source="b.mp4")
    done = store.create(source="c.mp4")
    store.update(done.id, status="done")
    store.update(first.id, created_at="2026-01-01T00:00:00Z")
    store.update(second.id, created_at="2026-02-01T00:00:00Z")
    assert [job.id for job in store.queued()] == [first.id, second.id]


def test_listing_is_newest_first(store):
    first = store.create(source="a.mp4")
    second = store.create(source="b.mp4")
    store.update(first.id, created_at="2026-01-01T00:00:00Z")
    store.update(second.id, created_at="2026-02-01T00:00:00Z")
    ids = [job.id for job in store.list_jobs()]
    assert ids == [second.id, first.id]


def test_timestamp_is_utc_iso():
    value = timestamp()
    assert value.endswith("Z")
    assert value[4] == "-" and value[10] == "T"
