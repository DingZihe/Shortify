"""A local, explainable score for a candidate window.

No model is required to rank a transcript: the cues that make a moment worth
watching are linguistic, and counting them is cheap, deterministic and easy to
argue with. A configured model (``select.llm``) may reorder the shortlist
afterwards; this is the floor it starts from, and the whole selector when no
model is configured.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .types import Window

# label, pattern, weight, contribution cap
CUES: tuple[tuple[str, str, float, float], ...] = (
    ("question", r"\?", 9.0, 18.0),
    ("second person", r"\b(you|your|you're|you'll|yours)\b", 5.0, 15.0),
    ("numbers", r"\b\d+(?:[.,]\d+)?%?\b|\b(one|two|three|four|five|ten|twenty|hundred|thousand|million|billion)\b", 4.0, 12.0),
    ("curiosity", r"\b(secret|nobody|never|mistake|truth|why|how|actually|worst|best|free|easy|stop|warning|nobody|everyone|almost)\b", 4.5, 13.5),
    ("contrast", r"\b(but|however|instead|unless|except|although|even though)\b", 3.0, 6.0),
    ("concrete opener", r"\b(here's|listen|look|imagine|watch|think about)\b", 4.0, 8.0),
)

PENALTIES: tuple[tuple[str, str, float, float], ...] = (
    ("filler", r"\b(um+|uh+|erm+|hmm+|you know|sort of|kind of)\b", -3.0, -9.0),
    ("housekeeping", r"\b(subscribe|smash|like and|patreon|sponsor|today's video)\b", -6.0, -12.0),
)

_WORD = re.compile(r"[A-Za-z0-9']+")


@dataclass(frozen=True)
class Score:
    value: float
    reasons: tuple[str, ...] = ()


def _density(text: str, duration: float) -> float:
    words = len(_WORD.findall(text))
    return words / duration if duration > 0 else 0.0


def score(text: str, duration: float, *, position: float = 0.5) -> Score:
    """Score one window, 0-100, with the reasons that moved it.

    ``position`` is where the window sits in the source, 0-1. The opening of a
    recording is usually setup, so it is discounted rather than encouraged.
    """
    lowered = " " + text.lower() + " "
    total = 12.0
    reasons: list[str] = []

    for label, pattern, weight, cap in CUES:
        hits = len(re.findall(pattern, lowered))
        if not hits:
            continue
        added = min(cap, hits * weight)
        total += added
        reasons.append(f"{label} x{hits}")

    for label, pattern, weight, cap in PENALTIES:
        hits = len(re.findall(pattern, lowered))
        if not hits:
            continue
        total += max(cap, hits * weight)
        reasons.append(f"{label} x{hits}")

    density = _density(text, duration)
    if density >= 2.4:
        total += 8
        reasons.append("dense speech")
    elif density >= 1.6:
        total += 3
    elif density < 0.9:
        total -= 6
        reasons.append("sparse speech")

    if 22.0 <= duration <= 48.0:
        total += 7
        reasons.append("good length")
    elif duration <= 8.0:
        total -= 10
        reasons.append("too short")

    if position < 0.08:
        total -= 6
        reasons.append("cold open")

    return Score(value=round(max(0.0, min(100.0, total)), 1), reasons=tuple(reasons))


def score_window(window: Window, *, position: float = 0.5) -> Window:
    result = score(window.text, window.duration, position=position)
    window.score = result.value
    window.reasons = result.reasons
    return window
