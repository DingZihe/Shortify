"""The submission package: the clips, a cover each, and the text that goes with them.

Publishing is manual on purpose — every platform wants its own fields filled a
little differently, and an account the user has not connected is not Shortify's
to post to. This is the material: the vertical MP4, its caption file, a cover,
and a first draft of title, description and tags that a person edits before
uploading.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from .media.cover import grab
from .media.tools import MediaError, Tools
from .select.topic import terms
from .store import ClipRecord, JobRecord, JobStore

DESCRIPTION_CHARS = 220
MAX_TAGS = 8

README = """\
Shortify submission package
===========================

Each clip comes as:

  clip_XX.mp4    the vertical video, already framed and captioned
  clip_XX.srt    its captions (if it has any)
  clip_XX.txt    what is said in it (if it has a transcript)
  cover_XX.jpg   a frame from about a third of the way in

submission.json lists, per clip, the title and a first draft of the
description and tags. They are a starting point: read them before publishing.

Nothing here has been posted. Upload the files to the platform yourself, or
connect an account in whatever publishing tool you already use.
"""


def tags_from(text: str, topic: str = "", limit: int = MAX_TAGS) -> list[str]:
    """Topics and words worth tagging, most used first.

    The topic, when there is one, is the most reliable signal and comes first.
    Without it, Latin words and CJK bigrams are collected by how often they
    recur; bigrams are a rough stand-in for words in Chinese, so the package
    says the tags are a draft.
    """
    words = " ".join((text or "").split())
    ordered: list[str] = []
    for term in terms(topic) if topic else ():
        if term in words and term not in ordered:
            ordered.append(term)

    candidates = [term for term in terms(words, limit=40) if len(term) >= 2]
    counts = {term: words.count(term) for term in candidates}

    def by_use(bucket: list[str]) -> list[str]:
        return [
            term
            for _position, term in sorted(
                enumerate(bucket), key=lambda pair: (-counts[pair[1]], pair[0])
            )
        ]

    # Latin words, then CJK phrases, then bigrams as filler: a bigram is the
    # weakest kind of tag, so it should not crowd out a real word.
    latin = [term for term in candidates if term.isascii()]
    phrases = [term for term in candidates if not term.isascii() and len(term) > 2]
    pairs = [term for term in candidates if not term.isascii() and len(term) == 2]
    for term in by_use(latin) + by_use(phrases) + by_use(pairs):
        if term not in ordered:
            ordered.append(term)
    return ordered[:limit]


def submission(clip: ClipRecord, text: str = "", topic: str = "") -> dict:
    """The metadata draft for one clip, from the clip and its transcript."""
    words = " ".join((text or "").split())
    return {
        "index": clip.index,
        "file": clip.filename,
        "title": clip.title,
        "description": words[:DESCRIPTION_CHARS],
        "tags": tags_from(words, topic),
        "start": clip.start,
        "end": clip.end,
        "seconds": round(clip.end - clip.start, 2),
    }


def build(
    job: JobRecord,
    store: JobStore,
    tools: Tools | None,
    destination: Path | str,
) -> Path:
    """Write the zip for a finished job and return its path."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    entries: list[dict] = []

    directory = store.dir(job.id)
    with tempfile.TemporaryDirectory(prefix="shortify-cover-") as scratch:
        covers = Path(scratch)
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
            for clip in job.clips:
                media = store.file(job.id, clip.filename)
                if media is None or not media.exists():
                    continue
                archive.write(media, clip.filename)

                for optional in (clip.subtitles, clip.transcript):
                    if not optional:
                        continue
                    path = store.file(job.id, optional)
                    if path is not None and path.exists():
                        archive.write(path, optional)

                text = ""
                if clip.transcript:
                    path = store.file(job.id, clip.transcript)
                    if path is not None and path.exists():
                        text = path.read_text(encoding="utf-8", errors="replace")

                # A cover is nice to have. No ffmpeg, or a clip this build
                # cannot decode, must not cost the package.
                cover = covers / f"cover_{clip.index:02d}.jpg"
                if tools is None:
                    cover = None
                else:
                    # The page's cover endpoint leaves a cover next to the clip.
                    # Reuse it when it is newer than the clip, rather than
                    # decoding the clip again for a frame that already exists.
                    cached = directory / f"cover_{clip.index:02d}.jpg"
                    try:
                        if cached.exists() and cached.stat().st_mtime >= media.stat().st_mtime:
                            cover = cached
                        else:
                            grab(media, cover, tools, duration=clip.duration)
                    except (MediaError, FileNotFoundError, OSError):
                        cover = None
                if cover is not None:
                    archive.write(cover, cover.name)

                entry = submission(clip, text, job.topic)
                entry["cover"] = cover.name if cover is not None else ""
                entries.append(entry)

            archive.writestr(
                "submission.json",
                json.dumps({"job": job.id, "clips": entries}, ensure_ascii=False, indent=2),
            )
            archive.writestr("README.txt", README)

    if not entries:
        destination.unlink(missing_ok=True)
        raise FileNotFoundError("this job has no clip file to package")
    return destination


def discard(path: Path | str) -> None:
    Path(path).unlink(missing_ok=True)
