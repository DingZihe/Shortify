# How Shortify works

The pipeline is five steps, each in its own module, each able to say what it
did. This document records the decisions that are not obvious from the code,
and what was traded away for them.

```
probe ──▶ transcribe ──▶ select ──▶ render ──▶ done
  │           │             │          │
  │           │             │          └─ cut, 9:16, captions
  │           │             └─ windows + score, or loudness
  │           └─ optional; its absence is a supported state
  └─ duration, size, frame rate, audio
```

Every step writes its name, its progress and its log lines to the job document
before it starts working, so a poll always sees the step that is running rather
than waiting for one jump at the end.

## Probing

`ffprobe -print_format json` when it is installed. When it is not, ffmpeg prints
a banner for any input and that banner carries the same facts — duration,
streams, size, frame rate — so one binary is enough to run Shortify. Parsing
that banner is a pure function, which is why it has its own test with a fixture
rather than a sample file.

The output folder is created before ffmpeg is invoked. Given a missing
directory ffmpeg can sit on the output path until the timeout instead of
failing, and a typo in a data directory should not be able to do that.

## Transcribing

Two backends, imported lazily:

| backend | why |
|---|---|
| faster-whisper | CTranslate2, no torch, several times faster on a CPU |
| openai-whisper | the reference implementation, used when the first is absent |

No backend installed is a supported state, not an error. The selector then
ranks the audio. A backend that is installed but crashes is reported as a
failure and the job continues on the audio path, with a line in the log saying
so — silence about a broken recogniser would look like a quality problem.

## Selecting

### Windows

Windows are built by walking transcribed segments, not by slicing on a clock:

- a window closes once it reaches ~85% of the target length (90 s by default),
  so a long segment cannot drag it far past the target;
- the next window starts *before* the previous one ended (25 s of overlap), so a
  moment on a boundary is a candidate in at least one window;
- the walk always advances, even when segments are longer than the overlap,
  which is what keeps a single 200-second monologue from looping forever.

### Score

The score is local and explainable. It counts cues that survive translation and
transcription:

| cue | weight | why |
|---|---|---|
| questions | 9 | a question is a reason to keep watching |
| second person | 5 | "you" talks to the viewer, not about a topic |
| numbers | 4 | figures, prices, counts read as specific |
| curiosity words | 4.5 | secret, never, mistake, why, how… |
| contrast | 3 | "but", "instead", "unless": a turn |
| openers | 4 | "here's", "imagine", "watch" |
| filler / housekeeping | −3 / −6 | um, subscribe, sponsor |
| speech density | ±8 | words per second |
| length | +7 / −10 | 22–48 s is the sweet spot |
| cold open | −6 | the first 8% of a recording is usually setup |

A model could do better on any single window. This cannot be worse on average,
is deterministic, costs nothing, and its reasons appear in the log when a pick
looks odd.

### Shortlist

Ranking is by score, but two windows sharing most of their seconds are one
moment delivered twice. A clip is kept only when it overlaps what is already in
the list by less than a third of the shorter one. Windows are then fitted to the
configured length band **around their middle**, so both the moment and its
context survive.

### No speech

Music, game footage and muted microphones have no transcript. RMS loudness per
tenth of a second is smoothed and its peaks become clips, at least 80% of a clip
length apart. The reference level is the loud end of the recording (95th
percentile, floored at half the maximum) rather than the median: a mostly quiet
capture would otherwise normalise so that everything counts as a peak. A
recording with no clear peaks at all still gets the requested number of clips,
evenly spaced, because returning nothing is the worst answer.

### The optional model

If `SHORTIFY_LLM_BASE_URL` and `SHORTIFY_LLM_MODEL` are set, one request goes to
an OpenAI-compatible `/chat/completions`: *given these numbered candidates,
which read best on their own, and what would you call them*.

The model cannot add a moment. Its answer is validated index by index — an
invented number, a duplicate, an empty title or a non-JSON reply is dropped and
the local title stands. Servers that reject `response_format` are asked a second
time without it. Any failure is one line in the log.

## Rendering

Three ways to fill a vertical frame, all ending in `yuv420p` with the audio
track kept:

- **blur** — the whole source scaled to the frame width over a blurred,
  oversized copy of itself. Nothing is cropped, which is what makes a wide
  podcast survivable on a phone.
- **crop** — scaled to cover the frame, sides cut evenly.
- **pad** — fitted inside the frame with black bars.

The cuts re-encode rather than stream-copy: keyframes rarely line up with a
moment someone picked, and a copy gives a clip that starts a second early with a
frozen first frame.

### Captions

An SRT is written next to each clip, clipped to the clip and shifted onto its
timeline; segments shorter than a quarter second are dropped as unreadable.

Burning needs ffmpeg with libass. When this build cannot draw text, the SRT is
muxed in as a `mov_text` track instead. The point is that a missing caption
costs the captions and not the clip. Windows paths are escaped carefully, since
a drive letter's colon is also the separator between ffmpeg filter options.

## Storage

A job is a folder:

```
data/jobs/<id>/
  job.json        the whole state: status, stage, progress, clips, log
  source.mp4      what was uploaded or downloaded
  clip_01.mp4     a finished clip
  clip_01.srt     its captions
```

`job.json` is written through a temporary file and `os.replace`, so a reader
never sees half a document. Nothing about a job lives in the process's memory,
which is what makes a restart a non-event: the API answers from the file, and
the startup recovery closes anything that was still marked queued or running
with a line saying it was interrupted.

There is no queue on disk. A job that was waiting when the process died is not
silently revived — it is marked failed, because pretending otherwise would hide
a real loss.

## HTTP

Uploads are streamed to disk against the configured limit and a type allowlist;
a file that is too large is deleted along with its folder before the error is
returned. Clips are served from the job folder only after the requested path is
resolved inside it.

The interface is a plain STATIC mount at `/`, registered after the routes, so it
cannot shadow `/api`. It has no build step: `app.js` talks to the same endpoints
any script would.
