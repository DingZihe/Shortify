"""Asking for a clip about a specific question, and checking the answer.

The local selector picks good moments; it cannot know which of them answers
what the creator asked. This step gives the model the shortlist plus the
transcript around it and lets it propose its own boundaries — a clip that
starts a sentence earlier often reads far better.

Every boundary it proposes is validated here: inside the source, within the
length band, and overlapping one of the candidates it was shown. Two rounds at
most: if the first answer says the material does not answer the topic, the
second is given the surrounding transcript and that reason. If it still finds
nothing, the caller is told why, and the local picks stand.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .llm import DEFAULT_TIMEOUT, LlmError, ask_json

# A revision must share at least this much of its length with a candidate, so
# the model can move a boundary but not invent a moment elsewhere.
MIN_SHARED = 0.25
# Numbers are allowed to be a little off the band for rounding; more is dropped.
LENGTH_TOLERANCE = 0.6
MAX_TITLE = 64
MAX_REASON = 200


class NoAnswer(LlmError):
    """The model examined the material and found no answer to the topic."""


@dataclass(frozen=True)
class Revision:
    start: float
    end: float
    title: str
    reason: str = ""

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)


PROMPT = """\
A creator wants one short vertical clip about this:

{topic}

The moments already selected are listed below. You may move their boundaries
(the sentence before a point often carries its premise), but a clip must stay
close to one of them — it must overlap at least a quarter of its own length.

Selected moments:
{candidates}

Transcript around them:
{context}
{widening}
Answer with JSON only:
{{"revisions": [{{"start": 12.5, "end": 71.0, "title": "...", "reason": "..."}}]}}

Rules:
- start and end are seconds in the source, end after start, both within
  0 and {total}.
- the clip lasts between {minimum} and {maximum} seconds.
- title: at most 9 words, in the language of the transcript.
- reason: one short sentence saying what the clip answers.
- If the material does not answer the request, do not invent anything: answer
  {{"insufficient": "why it cannot be answered"}}.
"""

_ROUND_TWO = """
A previous attempt answered that the material does not answer the request:
{reason}
Look at the transcript above again before giving up. Only answer
{{"insufficient": ...}} if there really is no passage that answers it.
"""


def neighbourhood(
    segments: Sequence,
    start: float,
    end: float,
) -> tuple[str, str]:
    """The text inside ``[start, end]`` and the lines before and after it.

    The revision step gets the first on round one and both on round two; the
    evaluator uses it the same way, so the two never disagree about what the
    model was shown.
    """
    inside = [s for s in segments if s.end > start and s.start < end]
    before = [s for s in segments if s.end <= start][-3:]
    after = [s for s in segments if s.start >= end][:3]
    context = "\n".join(f"{s.start:.1f}s: {s.text}" for s in inside)
    surroundings = "\n".join(
        [f"{s.start:.1f}s: {s.text}" for s in before]
        + [f"{s.start:.1f}s: {s.text}" for s in after]
    )
    return context, surroundings


def _overlaps(start: float, end: float, candidates: Sequence[tuple[float, float]]) -> bool:
    length = end - start
    for candidate_start, candidate_end in candidates:
        shared = min(end, candidate_end) - max(start, candidate_start)
        if shared > 0 and shared >= MIN_SHARED * length:
            return True
    return False


def validate(
    payload: dict,
    *,
    candidates: Sequence[tuple[float, float]],
    total: float,
    min_seconds: float,
    max_seconds: float,
) -> list[Revision]:
    """Accepted revisions from one answer; anything out of bounds is dropped."""
    raw = payload.get("revisions")
    if not isinstance(raw, list):
        return []

    revisions: list[Revision] = []
    seen: set[tuple[float, float]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(start) and math.isfinite(end)):
            continue
        if start < 0 or end > total + LENGTH_TOLERANCE or end <= start:
            continue
        length = end - start
        if length < max(1.0, min_seconds - LENGTH_TOLERANCE):
            continue
        if length > max_seconds + LENGTH_TOLERANCE:
            continue
        if not _overlaps(start, end, candidates):
            continue
        title = " ".join(str(item.get("title") or "").split())[:MAX_TITLE].strip(" \"'")
        if not title:
            continue
        key = (round(start, 1), round(end, 1))
        if key in seen:
            continue
        seen.add(key)
        reason = " ".join(str(item.get("reason") or "").split())[:MAX_REASON]
        revisions.append(
            Revision(
                start=round(start, 3),
                end=round(end, 3),
                title=title,
                reason=reason,
            )
        )
        if len(revisions) >= len(candidates):
            break
    return revisions


def propose(
    *,
    topic: str,
    candidates: Sequence[tuple[float, float]],
    context: str,
    neighbours: str = "",
    total: float,
    min_seconds: float,
    max_seconds: float,
    base_url: str,
    model: str,
    api_key: str = "",
    rounds: int = 2,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[Revision]:
    """One or two requests; returns accepted revisions or raises."""
    if not topic.strip() or not candidates:
        raise NoAnswer("no topic or no candidates")

    listed = "\n".join(
        f"#{index} {start:.1f}s - {end:.1f}s"
        for index, (start, end) in enumerate(candidates, start=1)
    )
    last_reason = ""
    for attempt in range(max(1, rounds)):
        widening = ""
        # The first round sees the candidates' own text. The second adds the
        # transcript around them and the reason the first round gave up: a
        # premise that sits just outside the clip is the usual answer.
        body = context
        if attempt > 0:
            widening = _ROUND_TWO.format(reason=last_reason or "the topic is not answered")
            if neighbours:
                body = f"{context}\n\n{neighbours}"
        prompt = PROMPT.format(
            topic=topic.strip(),
            candidates=listed,
            context=body[:6000],
            widening=widening,
            total=round(total, 1),
            minimum=round(min_seconds, 1),
            maximum=round(max_seconds, 1),
        )
        payload = ask_json(
            prompt, base_url=base_url, model=model, api_key=api_key, timeout=timeout
        )
        if isinstance(payload.get("insufficient"), str):
            last_reason = str(payload["insufficient"])[:MAX_REASON]
            continue
        revisions = validate(
            payload,
            candidates=candidates,
            total=total,
            min_seconds=min_seconds,
            max_seconds=max_seconds,
        )
        if revisions:
            return revisions
        last_reason = "the proposed boundaries did not fit the source or the length band"

    raise NoAnswer(last_reason or "nothing usable was proposed")
