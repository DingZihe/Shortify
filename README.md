# Shortify

**Long videos in, vertical highlights out.**

Shortify takes a recording or a video link, finds the moments worth watching,
cuts them, and renders them as 9:16 clips with captions burned in. It runs
locally, needs no database, and does the video work with ffmpeg.

```
 source ──▶ probe ──▶ transcribe ──▶ select ──▶ render ──▶ clips
                        │             │
                        │             ├─ transcript windows, scored locally
                        │             └─ loudness, when there is no speech
                        └─ optional: faster-whisper / openai-whisper
```

## What it does

- Cuts the best few moments out of a talk, podcast, stream or tutorial (5 by default)
- Frames them 9:16 with blurred backdrop, centre crop or letterbox
- Burns captions from the transcript, and keeps the SRT next to the clip
- Ranks by what actually makes a short work: questions, second person, numbers,
  curiosity, speech density, length — no API key required
- Falls back to loudness for footage with no usable speech (music, game capture)
- Scores Chinese as well as English: CJK density, ？/吗/为什么, Chinese numbers
  and filler
- Works from a **topic**: "45 seconds on why the guest dropped microservices".
  Matching windows rise, and with a model configured the clip boundaries can be
  revised around the request
- Exports a **submission package** per job: clips, SRT, a cover each, and a
  first draft of title, description and tags
- Optionally asks any OpenAI-compatible model to re-rank the shortlist and
  write the titles
- Serves a small web interface and a JSON API from the same process

## Quick start

### Docker

```bash
docker compose up --build
# http://localhost:8000
```

Transcription is off in the default image. To include faster-whisper:

```bash
WITH_TRANSCRIBE=1 docker compose up --build
```

### Local

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m shortify            # http://127.0.0.1:8000
```

`ffmpeg` must be on `PATH` (or set `SHORTIFY_FFMPEG`). `ffprobe` is optional: the
probe reads ffmpeg's own banner when it is absent. If neither is installed but
`imageio-ffmpeg` is, its bundled binary is used.

### Transcription (optional)

```bash
pip install -e ".[transcribe]"   # faster-whisper
pip install -e ".[download]"     # yt-dlp, to accept links
```

With no recogniser installed Shortify still works: it ranks the audio instead
and the clips come back without captions.

## API

The same endpoints the interface uses. Interactive docs at `/docs`.

```bash
# from a file
curl -F file=@talk.mp4 http://localhost:8000/api/jobs

# from a link (needs the download extra)
curl -F url=https://www.youtube.com/watch?v=… http://localhost:8000/api/jobs

# ask for a specific topic
curl -F file=@talk.mp4 -F "topic=why the guest dropped microservices" http://localhost:8000/api/jobs

# choose the clip count and the framing for this job
curl -F file=@talk.mp4 -F clips=3 -F mode=crop http://localhost:8000/api/jobs

# poll
curl http://localhost:8000/api/jobs/<job_id>

# list, filter, download, cancel
curl http://localhost:8000/api/jobs
curl "http://localhost:8000/api/jobs?status=done"
curl -OJ "http://localhost:8000/api/jobs/<job_id>/clips/1?download=1"
curl -o cover.jpg http://localhost:8000/api/jobs/<job_id>/clips/1/cover
curl -OJ http://localhost:8000/api/jobs/<job_id>/package
curl -X DELETE http://localhost:8000/api/jobs/<job_id>

# move a clip's boundaries, re-rendering only that clip
curl -X POST http://localhost:8000/api/jobs/<job_id>/clips/1/trim -H "Content-Type: application/json" -d '{"start": 12.5, "end": 38.0}'

# drop a clip you do not want; its files go with it
curl -X DELETE http://localhost:8000/api/jobs/<job_id>/clips/2
```

`GET /api/health` reports the version, whether ffmpeg was found, and which
speech recogniser is available — the same facts `/api/config` gives the
interface.

In the page, each finished clip has a **trim** control: set a new start and end
(source seconds) and only that clip is rendered again, then reloaded in place.

A job document looks like this while it runs:

```json
{
  "id": "7f6c…",
  "status": "running",
  "stage": "rendering",
  "progress": 0.62,
  "info": { "duration": 612.4, "width": 1920, "height": 1080, "has_audio": true },
  "topic": "why the guest dropped microservices",
  "clips_limit": 3,
  "render_mode": "crop",
  "clips": [
    { "index": 1, "filename": "clip_01.mp4", "title": "The one thing nobody tells you",
      "start": 128.4, "end": 171.9, "score": 78.5, "subtitles": "clip_01.srt",
      "transcript": "clip_01.txt" }
  ],
  "log": ["…"]
}
```

## Checking a link

Before clipping something from a link, see what the downloader resolves — title,
duration, part, best height and whether it has audio — without downloading it:

```bash
pip install -e ".[download]"
python -m shortify.linkcheck https://www.bilibili.com/video/BV...?p=1
```

It makes the same request the job will (`noplaylist`, the part the URL names),
so a link that reads fine here downloads the same way.

## Configuration

Everything is read from the environment once at start-up. `.env.example` has the
full list with comments.

| Variable | Default | What it does |
|---|---|---|
| `SHORTIFY_DATA_DIR` | `data` | Where the job folders live |
| `SHORTIFY_HOST` / `SHORTIFY_PORT` | `127.0.0.1` / `8000` | Where the server listens |
| `SHORTIFY_LOG_LEVEL` | `info` | uvicorn log level |
| `SHORTIFY_WORKERS` | `1` | Jobs rendered at the same time |
| `SHORTIFY_MAX_UPLOAD_MB` | `2048` | Upload and download ceiling |
| `SHORTIFY_CLIPS_PER_JOB` | `5` | Most clips one video may return |
| `SHORTIFY_CLIP_MIN_SECONDS` | `15` | Shortest accepted clip |
| `SHORTIFY_CLIP_MAX_SECONDS` | `60` | Longest accepted clip |
| `SHORTIFY_RENDER_MODE` | `blur` | `blur`, `crop` or `pad` |
| `SHORTIFY_SUBTITLES` | `1` | Burn captions when a transcript exists |
| `SHORTIFY_TRANSCRIBE_MODEL` | *(auto)* | whisper model name, e.g. `small` |
| `SHORTIFY_LLM_BASE_URL` | *(empty)* | e.g. `http://localhost:11434/v1` |
| `SHORTIFY_LLM_MODEL` | *(empty)* | model name on that endpoint |
| `SHORTIFY_FFMPEG` / `SHORTIFY_FFPROBE` | *(PATH)* | Binary overrides |
| `SHORTIFY_JOB_RETENTION_HOURS` | `168` | Finished jobs older than this are deleted (`0` keeps them) |
| `SHORTIFY_STORAGE_MAX_MB` | `0` | Cap for all job folders; oldest finished go first (`0` = off) |
| `SHORTIFY_CLEANUP_MINUTES` | `60` | How often housekeeping runs (`0` = at start-up only) |

## How it works

See [docs/how-it-works.md](docs/how-it-works.md) for the reasoning behind the
window size, the score, the vertical compositions and the subtitle fallback.

## Evaluation

[`shortify/evaluate.py`](shortify/evaluate.py) compares the three selection
strategies (`local`, `topic`, `revise`) on the same transcripts and requests,
and writes a shuffled, mode-hidden sheet for rating. It only selects, so a run
costs model calls and seconds, not ffmpeg. See
[docs/evaluation.md](docs/evaluation.md).

```
shortify/
  api.py          HTTP routes, upload streaming, the static interface
  pipeline.py     probe → transcribe → select → render, with progress on disk
  store.py        one folder per job, one JSON document as its state
  transcribe.py   faster-whisper / openai-whisper, imported lazily
  sources.py      link fetching, with the address check in front of it
  media/          ffmpeg discovery, probing, cutting, 9:16, subtitles
  select/         windows, scoring, shortlist, loudness fallback, optional model
  web/            index.html, styles.css, app.js — no build step
```

## Limits and notes

- One process runs both the API and the jobs. `SHORTIFY_WORKERS` above the
  number of cores you are willing to give ffmpeg will not make it faster.
- A restart re-submits jobs that were still queued; a job that was mid-render
  is marked failed, because there is nothing to resume from.
- Jobs are folders under `SHORTIFY_DATA_DIR`. Housekeeping deletes finished
  jobs older than `SHORTIFY_JOB_RETENTION_HOURS`, and the oldest finished ones
  while the folder is over `SHORTIFY_STORAGE_MAX_MB`. A queued or running job
  is never touched, whatever the limits say.
- A link is fetched with `yt-dlp` and only after its host resolves to public
  addresses. There is no cookie support, so a video that needs a sign-in will
  fail with the downloader's message.
- The vertical layout does not track faces: `blur` keeps the whole frame and
  `crop` cuts the sides evenly. Face tracking is the obvious next step.
- A topic needs a transcript. Without a recogniser it is recorded in the log
  and the clips are chosen from the audio, which cannot match words.
- The submission package is material, not publishing: nothing is posted, and
  the description and tags are a first draft meant to be edited. Chinese tags
  are bigrams and phrases, not segmented words.
- Trimming re-renders one clip from the source, so it works only while the
  source is still in the job folder (until housekeeping removes the job). The
  new clip is framed like the job's framing, not like the old clip's per-scene
  decisions.

## Test

```bash
pytest
```

The pipeline test renders a real six-second clip and is skipped when ffmpeg is
not installed.

## Licence

MIT — see [LICENSE](LICENSE).
