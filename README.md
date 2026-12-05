# Shortify

Long videos in, vertical highlights out.

Shortify takes a recording or a video link, finds the moments worth watching,
cuts them, and renders them as 9:16 clips with captions burned in.

```
 source ──▶ probe ──▶ transcribe ──▶ select ──▶ render ──▶ clips
                          │            │
                          │            └─ transcript windows, or audio
                          └─ word/segment timings     energy when silent
```

## Status

Early. The pipeline, the HTTP API and a small web interface are in place.

## Requirements

- Python 3.10+
- `ffmpeg` and `ffprobe` on `PATH` (or `SHORTIFY_FFMPEG` / `SHORTIFY_FFPROBE`)

## Run

```bash
pip install -e ".[dev]"
python -m shortify
# open http://localhost:8000
```

Configuration lives in the environment; see `.env.example` for the full list.

## Test

```bash
pytest
```

## Licence

MIT — see [LICENSE](LICENSE).
