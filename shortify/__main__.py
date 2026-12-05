"""``python -m shortify``: start the server with the environment's settings."""

from __future__ import annotations

import os

from .settings import Settings


def main() -> None:
    import uvicorn

    settings = Settings.from_env()
    settings.ensure_dirs()
    uvicorn.run(
        "shortify.api:app",
        host=os.environ.get("SHORTIFY_HOST", "127.0.0.1"),
        port=int(os.environ.get("SHORTIFY_PORT", "8000")),
        log_level=os.environ.get("SHORTIFY_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    main()
