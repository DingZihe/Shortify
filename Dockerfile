# Shortify runs as one process: the HTTP API and the job worker share it, and
# ffmpeg does the heavy lifting in a child process. There is no database — a
# job is a folder on the mounted volume.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY shortify ./shortify

# WITH_TRANSCRIBE=1 adds faster-whisper. The model itself is downloaded on the
# first transcription and cached in the image's cache dir, so the first job on
# a fresh container waits for it.
ARG WITH_TRANSCRIBE=0
RUN if [ "$WITH_TRANSCRIBE" = "1" ]; then       pip install --no-cache-dir ".[transcribe]";     else       pip install --no-cache-dir .;     fi

RUN useradd --create-home --uid 10001 app \
 && mkdir -p /data \
 && chown -R app:app /app /data

USER app

ENV SHORTIFY_DATA_DIR=/data \
    SHORTIFY_HOST=0.0.0.0 \
    SHORTIFY_PORT=8000

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["shortify"]
