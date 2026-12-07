"""The small value objects the selector passes around."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Latin words and CJK characters are counted separately and added: a transcript
# is often one or the other, and "words per second" is meaningless if a Chinese
# window always reads as zero words.
_LATIN_WORD = re.compile(r"[A-Za-z0-9']+")
_CJK_CHAR = re.compile(r"[㐀-䶿一-鿿豈-﫿぀-ヿ]")


def words_in(text: str) -> int:
    """A script-neutral word count for density: latin words + CJK characters."""
    return len(_LATIN_WORD.findall(text)) + len(_CJK_CHAR.findall(text))


@dataclass(frozen=True)
class Segment:
    """One transcribed phrase, in source seconds."""

    start: float
    end: float
    text: str

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def words(self) -> int:
        return words_in(self.text)


@dataclass
class Window:
    """A candidate stretch of the source, with the text spoken in it."""

    start: float
    end: float
    text: str
    score: float = 0.0
    relevance: float = 0.0
    reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def words(self) -> int:
        return words_in(self.text)


@dataclass(frozen=True)
class Pick:
    """A window that survived ranking, ready to be cut."""

    start: float
    end: float
    title: str
    score: float
    basis: str = "transcript"

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)
