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

Chinese is not a special case with a switch on it. Density counts CJK
characters as well as Latin words (`words_in`), so a Chinese window no longer
reads as zero words and takes the "sparse speech" penalty. Questions are
recognised by the interrogatives as well as the marks, because recognisers drop
punctuation: 为什么, 怎么, 吗, 呢 and ？ all count. The other cue lists carry their
Chinese equivalents, and a title splits on 。！？ and is cut by characters when
there are no spaces to cut on.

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

## Topics

A creator who knows what they want should not have to read fifteen clips to find
it. `POST /api/jobs` takes an optional `topic` (300 characters, stored on the
job).

**Locally**, the topic becomes Latin words and CJK bigrams, with a short phrase
kept whole (`微服务架构`). Each window is scored on how many of those terms it
contains, and a match adds up to 30 points — capped, so it cannot on its own
outrank everything else. If no window mentions the topic, the log says so and
the best moments are returned anyway: an unmatched topic is not a failed job.

**With a model configured**, the topic also drives the boundary revision
(`select/revisions.py`). The model is shown the selected moments, the transcript
inside them and the request, and may move a boundary — the sentence before a
point often carries its premise. Its answer is validated here:

- inside the source, and within the configured length band;
- overlapping one of the candidates it was shown by at least a quarter of its
  own length, so it can adjust a clip but not invent one elsewhere;
- a title is required, duplicates are dropped, and there are never more
  revisions than candidates.

Two rounds at most: if the first answer says the material does not answer the
topic, the second adds the surrounding transcript and that reason, because a
premise just outside the clip is the usual answer. If it still finds nothing,
the job keeps its local picks and logs the reason.

Without a transcript the topic cannot match anything. The job records that and
clips from the audio, rather than pretending to have searched the words.

## Submission package

`GET /api/jobs/{id}/package` returns one zip per finished job:

```
clip_01.mp4   the vertical clip
clip_01.srt   its captions
clip_01.txt   the words spoken in it
cover_01.jpg  a frame from about a third of the way in
submission.json  title, description and tags, per clip
README.txt    what all of that is
```

Publishing stays manual. Every platform wants its fields filled a little
differently, and an account the user has not connected is not Shortify's to post
to, so the package is the material and a draft.

The description is the clip's own words, bounded; the tags prefer the requested
topic, then Latin words, then CJK phrases, then bigrams. A Chinese tag without a
segmenter is approximate and the package says so. A cover that cannot be taken
(no ffmpeg, an undecodable clip) costs the cover and not the package — the same
rule as captions.

## Trimming a clip

`POST /api/jobs/{id}/clips/{index}/trim` takes `start`, `end` (source seconds)
and an optional `title`, and re-renders that one clip. The source is still in
the job folder right after a render, so there is no reason to re-run the job:
the range is cut again, framed with the job's framing, captioned from
`transcript.json` and written back over the clip's own file.

Validation happens before ffmpeg is looked for, so a bad range is a 400 and a
missing source a 409 on any host. The range must be inside the source, at least
a second long and no longer than the configured maximum. Trims are serialised
(one at a time), since each rewrites a file in place.

The honest limitation: Shortify stores no render plan — scene layouts, punch-ins
and per-scene framing are not kept — so a trimmed clip is framed the way the job
was, not the way the old clip was. That is why the transcript and the job's
framing choice are kept.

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
  clip_01.txt     what is said in it
  transcript.json the transcript, kept for re-timing an edit
```

`job.json` is written through a temporary file and `os.replace`, so a reader
never sees half a document. Nothing about a job lives in the process's memory,
which is what makes a restart a non-event: the API answers from the file, and
the startup recovery closes anything that was still marked queued or running
with a line saying it was interrupted.

A restart is divided by what had actually happened. A job that was **queued**
never started: its source is on disk and nothing was rendered, so the API hands
it to a worker again before serving the first request. A job that was
**running** was in the middle of ffmpeg with nothing saved to resume from, so it
is closed as failed with a line saying the server restarted. Reviving it would
mean pretending a half-render was not lost.

Housekeeping (`JobStore.prune`) deletes finished jobs by age and, when
`SHORTIFY_STORAGE_MAX_MB` is set, the oldest finished ones until the total fits.
It runs before the first request and then on a timer, in a worker thread since
walking thousands of directories is disk work. A queued or running job is never
a candidate: its folder *is* the job.

## HTTP

Uploads are streamed to disk against the configured limit and a type allowlist;
a file that is too large is deleted along with its folder before the error is
returned. Clips are served from the job folder only after the requested path is
resolved inside it.

The interface is a plain STATIC mount at `/`, registered after the routes, so it
cannot shadow `/api`. It has no build step: `app.js` talks to the same endpoints
any script would.
