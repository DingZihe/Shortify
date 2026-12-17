"""What a link resolves to, without downloading it.

Plan item one for any site is "did the link resolve to the file we expected".
This asks the downloader (yt-dlp) for the metadata only — the same ``noplaylist``
request the real download makes — and prints the title, duration, part count,
the part that would be fetched, and the best height and audio the formats offer.

It is a verification aid: run it on material you are allowed to process before
asking Shortify to clip it.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from typing import Sequence

from .sources import SourceError, check_url

EXTRACT_TIMEOUT = 60.0


@dataclass(frozen=True)
class LinkInfo:
    url: str
    title: str
    duration: float
    uploader: str
    parts: int
    selected_part: int
    max_height: int
    has_audio: bool


def _number(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _height(formats: Sequence[dict]) -> int:
    heights = [
        int(_number(fmt.get("height")))
        for fmt in formats
        if isinstance(fmt, dict)
        and str(fmt.get("vcodec") or "") != "none"
        and _number(fmt.get("height")) > 0
    ]
    return max(heights, default=0)


def _has_audio(info: dict, formats: Sequence[dict]) -> bool:
    if str(info.get("acodec") or "none") not in {"none", ""}:
        return True
    return any(
        isinstance(fmt, dict) and str(fmt.get("acodec") or "none") not in {"none", ""}
        for fmt in formats
    )


def summarize(info: dict, *, url: str = "") -> LinkInfo:
    """Reduce a yt-dlp info dict to the facts a person checks before clipping."""
    entries = [entry for entry in (info.get("entries") or []) if isinstance(entry, dict)]
    parts = int(_number(info.get("playlist_count"), 0)) or len(entries) or 1
    selected = int(_number(info.get("playlist_index"), 1)) or 1

    item = info
    if entries:
        if 1 <= selected <= len(entries):
            item = entries[selected - 1]
        else:
            item = entries[0]

    formats = [fmt for fmt in (item.get("formats") or []) if isinstance(fmt, dict)]
    if not formats and item.get("url"):
        formats = [item]

    return LinkInfo(
        url=str(url or info.get("webpage_url") or ""),
        title=str(item.get("title") or info.get("title") or "").strip(),
        duration=round(_number(item.get("duration") or info.get("duration")), 3),
        uploader=str(item.get("uploader") or item.get("channel") or info.get("uploader") or ""),
        parts=max(1, parts),
        selected_part=max(1, selected),
        max_height=_height(formats),
        has_audio=_has_audio(item, formats),
    )


def check(url: str, *, timeout: float = EXTRACT_TIMEOUT) -> LinkInfo:
    """Resolve a link the way a job would, without downloading the media."""
    clean = check_url(url)
    try:
        import yt_dlp  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SourceError(
            "Reading a link needs yt-dlp: pip install 'shortify[download]'."
        ) from exc

    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        # The same choice the download makes: one video, and the part the URL
        # names when the page holds several (Bilibili's ?p=).
        "noplaylist": True,
        "socket_timeout": timeout,
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(clean, download=False)
    except Exception as exc:  # yt-dlp raises its own hierarchy
        raise SourceError(f"could not read {clean}: {exc}") from exc
    if not isinstance(info, dict):
        raise SourceError(f"{clean}: the downloader returned nothing")
    return summarize(info, url=clean)


def describe(result: LinkInfo) -> str:
    lines = [
        f"title      {result.title or '(no title)'}",
        f"uploader   {result.uploader or '(unknown)'}",
        f"duration   {result.duration:.1f}s ({result.duration / 60:.1f} min)",
        f"parts      {result.parts} (this link: {result.selected_part})",
        f"best video {result.max_height}p" if result.max_height else "best video unknown",
        f"audio      {'yes' if result.has_audio else 'no'}",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve a video link without downloading it.")
    parser.add_argument("url")
    parser.add_argument("--json", action="store_true", help="print JSON instead of lines")
    args = parser.parse_args(argv)

    try:
        result = check(args.url)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    else:
        print(describe(result))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
