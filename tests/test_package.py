import json
import zipfile
from pathlib import Path

import pytest

from shortify.media.tools import MediaError, Tools, ffmpeg, resolve
from shortify.package import build, submission, tags_from
from shortify.settings import Settings
from shortify.store import ClipRecord, JobStore

SENTENCE = "今天我们聊聊团队为什么放弃微服务架构，因为拆分得太早。"
SENTENCE_FILE = "clip_01.txt"


def _clip(**overrides):
    values = dict(
        index=1,
        filename="clip_01.mp4",
        title="为什么团队放弃微服务",
        start=10.0,
        end=41.5,
        score=72.0,
        subtitles="clip_01.srt",
        transcript="clip_01.txt",
    )
    values.update(overrides)
    return ClipRecord(**values)


def test_a_topic_leads_the_tags():
    tags = tags_from(SENTENCE * 3 + " microservices architecture", topic="微服务架构")
    assert tags[0] == "微服务架构"
    assert "microservices" in tags
    assert len(tags) <= 8


def test_without_a_topic_tags_come_from_frequent_words():
    tags = tags_from(SENTENCE * 3 + " microservices architecture microservices")
    assert "microservices" in tags
    assert len(tags) <= 8
    assert all(len(tag) >= 2 for tag in tags)


def test_the_submission_draft_carries_a_bounded_description():
    entry = submission(_clip(), SENTENCE * 20)
    assert entry["title"] == "为什么团队放弃微服务"
    assert entry["seconds"] == 31.5
    assert len(entry["description"]) <= 220
    assert entry["tags"]


def test_a_clip_without_words_still_has_a_submission():
    entry = submission(_clip(transcript=""), "")
    assert entry["description"] == ""
    assert entry["tags"] == []


def test_the_package_has_the_clip_its_sidecars_and_the_draft(tmp_path):
    store = JobStore(tmp_path / "jobs")
    job = store.create(source="talk.mp4")
    directory = store.dir(job.id)
    (directory / "clip_01.mp4").write_bytes(b"fake video")
    (directory / "clip_01.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    (directory / SENTENCE_FILE).write_text(SENTENCE, encoding="utf-8")
    store.update(job.id, status="done", clips=[_clip()])
    job = store.get(job.id)

    # This ffmpeg does not exist, so the cover is skipped, not fatal.
    target = build(job, store, Tools(ffmpeg="definitely-not-ffmpeg"), tmp_path / "out.zip")

    with zipfile.ZipFile(target) as archive:
        names = set(archive.namelist())
        payload = json.loads(archive.read("submission.json"))
        readme = archive.read("README.txt").decode()
    assert {"clip_01.mp4", "clip_01.srt", SENTENCE_FILE, "submission.json", "README.txt"} <= names
    assert "cover_01.jpg" not in names
    assert payload["clips"][0]["title"] == "为什么团队放弃微服务"
    assert "manual" in readme.lower() or "yourself" in readme.lower()



def test_a_job_without_files_is_refused(tmp_path):
    store = JobStore(tmp_path / "jobs")
    job = store.create(source="talk.mp4")
    store.update(job.id, status="done", clips=[_clip()])
    target = tmp_path / "out.zip"
    with pytest.raises(FileNotFoundError):
        build(store.get(job.id), store, Tools(ffmpeg="none"), target)
    assert not target.exists()


def test_a_real_clip_gets_a_cover(tmp_path):
    try:
        tools = resolve(Settings.from_env())
    except MediaError:
        pytest.skip("ffmpeg is not installed")

    store = JobStore(tmp_path / "jobs")
    job = store.create(source="talk.mp4")
    clip = store.dir(job.id) / "clip_01.mp4"
    ffmpeg(
        tools,
        [
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=15:duration=3",
            "-c:v", "libx264", "-preset", "ultrafast", str(clip),
        ],
        timeout=120,
    )
    store.update(job.id, status="done", clips=[_clip(start=0.0, end=3.0, subtitles="", transcript="")])
    target = build(store.get(job.id), store, tools, tmp_path / "out.zip")
    with zipfile.ZipFile(target) as archive:
        assert "cover_01.jpg" in archive.namelist()
        assert archive.getinfo("cover_01.jpg").file_size > 0
    assert Path(target).exists()


def test_a_cover_already_in_the_job_folder_is_reused(tmp_path):
    store = JobStore(tmp_path / "jobs")
    job = store.create(source="talk.mp4")
    directory = store.dir(job.id)
    (directory / "clip_01.mp4").write_bytes(b"fake video")
    (directory / "cover_01.jpg").write_bytes(b"jpeg from the page")
    store.update(job.id, status="done", clips=[_clip(subtitles="", transcript="")])

    target = build(
        store.get(job.id), store, Tools(ffmpeg="definitely-not-ffmpeg"), tmp_path / "out.zip"
    )
    with zipfile.ZipFile(target) as archive:
        assert archive.read("cover_01.jpg") == b"jpeg from the page"
        payload = json.loads(archive.read("submission.json"))
    assert payload["clips"][0]["cover"] == "cover_01.jpg"
