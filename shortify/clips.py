"""Removing a clip from a finished job.

A clip nobody wants is noise in the page, in the package and in the download
all. Removing it takes its record and its sidecars (captions, words) with it,
and leaves the rest of the job alone.
"""

from __future__ import annotations

from .store import ClipRecord, JobRecord, JobStore


def remove(job: JobRecord, store: JobStore, clip: ClipRecord) -> JobRecord:
    """Delete ``clip`` and its files; returns the updated job."""
    directory = store.dir(job.id)
    for name in (clip.filename, clip.subtitles, clip.transcript):
        if not name:
            continue
        path = store.file(job.id, name)
        if path is not None and path.exists():
            path.unlink()
    # A cover taken for this clip belongs to it as well.
    cover = directory / f"cover_{clip.index:02d}.jpg"
    cover.unlink(missing_ok=True)

    remaining = [item for item in job.clips if item.index != clip.index]
    store.update(job.id, clips=remaining)
    return store.get(job.id) or job
