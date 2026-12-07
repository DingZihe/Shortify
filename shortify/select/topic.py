"""Matching a requested topic against candidate windows.

A creator who knows what they want ("45 seconds on why the guest dropped
microservices") should not have to read fifteen clips to find it. The topic is
turned into a handful of terms and each window is scored on how many of them it
actually contains.

Cheap lexical matching on purpose: it runs before any model call, it is the
whole topic feature when no model is configured, and it gives the model call a
shortlist instead of the entire transcript.
"""

from __future__ import annotations

import re

from .types import Window

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'_-]+")

# "why" and "how" are deliberately absent: in a topic they carry the question.
EN_STOP = frozenset(
    "the and for with that this from have has was were are you your what "
    "when which about into over under they them then than there here".split()
)
CJK_STOP = frozenset(
    """我们 你们 他们 她们 它们 这个 那个 这些 那些 就是 然后 因为 所以 但是 不过
    可以 没有 什么 怎么 为何 这样 那样 一个 现在 今天 大家 时候 如果 还是 已经
    不是 不会 不能 自己 知道 觉得 其实 应该 需要 可能 比较 非常 真的 一下 一点""".split()
)

MAX_TERMS = 12
BOOST = 30.0


def terms(topic: str, limit: int = MAX_TERMS) -> tuple[str, ...]:
    """Latins words and CJK bigrams from the topic, in order, without stopwords."""
    found: list[str] = []
    for word in _LATIN_WORD.findall(topic or ""):
        lowered = word.lower()
        if len(lowered) >= 3 and lowered not in EN_STOP:
            found.append(lowered)
    for run in _CJK_RUN.findall(topic or ""):
        if len(run) == 1:
            continue
        # A short run is a phrase: keep it whole, then its bigrams, so that
        # "微服务架构" matches as a phrase and still matches its parts.
        if len(run) <= 6 and run not in CJK_STOP:
            found.append(run)
        pairs = [run[index:index + 2] for index in range(len(run) - 1)]
        found.extend(pair for pair in pairs if pair not in CJK_STOP)

    unique: list[str] = []
    for term in found:
        if term not in unique:
            unique.append(term)
    return tuple(unique[: max(1, limit)])


def relevance(text: str, topic_terms: tuple[str, ...]) -> float:
    """Share of the topic's terms this text contains, 0-1."""
    if not topic_terms:
        return 0.0
    haystack = (text or "").lower()
    hits = sum(1 for term in topic_terms if term in haystack)
    return hits / len(topic_terms)


def apply(windows: list[Window], topic: str, *, boost: float = BOOST) -> tuple[str, ...]:
    """Raise the score of windows that mention the topic, and say with what.

    The boost is additive and capped, so a topical window cannot outrank every
    other signal on its own, and a window with no match is left exactly where
    the local score put it.
    """
    topic_terms = terms(topic)
    if not topic_terms:
        return topic_terms
    for window in windows:
        window.relevance = round(relevance(window.text, topic_terms), 3)
        if window.relevance <= 0:
            continue
        window.score = round(min(100.0, window.score + boost * window.relevance), 1)
        window.reasons = window.reasons + (f"topic {int(window.relevance * 100)}%",)
    return topic_terms


def best_match(windows: list[Window]) -> float:
    return max((window.relevance for window in windows), default=0.0)
