"""Fetching a source from a link, and refusing links that point at the inside.

Install ``yt-dlp`` (``pip install shortify[download]``) to use it. The URL check
does not depend on that package: it runs before any download, resolves the
host, and refuses private, loopback, link-local and reserved addresses, so a
link cannot be used to make the server fetch something only it can reach.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from pathlib import Path
from urllib.parse import urlparse

ALLOWED_SCHEMES = ("http", "https")


class SourceError(RuntimeError):
    """The link is not acceptable, or the download failed."""


def _addresses(host: str) -> list[str]:
    try:
        return [info[4][0] for info in socket.getaddrinfo(host, None)]
    except socket.gaierror as exc:
        raise SourceError(f"{host}: cannot be resolved ({exc})") from exc


def _is_public(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    return not (
        parsed.is_private
        or parsed.is_loopback
        or parsed.is_link_local
        or parsed.is_reserved
        or parsed.is_multicast
        or parsed.is_unspecified
    )


def check_url(url: str) -> str:
    """Validate a link and return it stripped.

    Raises :class:`SourceError` for anything that is not a plain http(s) URL
    pointing outside the machine.
    """
    url = (url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise SourceError("Only http and https links are accepted.")
    if not parsed.hostname:
        raise SourceError("The link has no host.")
    if parsed.username or parsed.password:
        raise SourceError("Links with credentials are refused.")
    host = parsed.hostname
    if host.lower() in {"localhost", "localhost.localdomain"}:
        raise SourceError("That host is not reachable from here.")
    addresses = _addresses(host)
    if not addresses or not all(_is_public(address) for address in addresses):
        raise SourceError("That host is not reachable from here.")
    return url


def download(url: str, destination: Path | str, *, max_mb: int = 2048) -> Path:
    """Download ``url`` next to ``destination`` and return the resulting file."""
    try:
        import yt_dlp  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SourceError(
            "Downloading from a link needs yt-dlp: pip install 'shortify[download]'."
        ) from exc

    check_url(url)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    template = str(destination.with_name("source.%(ext)s"))
    options = {
        "outtmpl": template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": max_mb * 1024 * 1024,
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
        "merge_output_format": "mp4",
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
            produced = Path(ydl.prepare_filename(info))
    except Exception as exc:  # yt-dlp raises its own hierarchy
        raise SourceError(f"download failed: {exc}") from exc

    if not produced.exists():
        candidates = sorted(destination.parent.glob("source.*"))
        if not candidates:
            raise SourceError("the download produced no file")
        produced = candidates[0]

    final = destination.with_suffix(produced.suffix)
    os.replace(produced, final)
    return final
