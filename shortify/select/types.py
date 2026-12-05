"""The small value objects the selector passes around."""

from __future__ import annotations

from dataclasses import dataclass, field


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
        return len(self.text.split())


@dataclass
class Window:
    """A candidate stretch of the source, with the text spoken in it."""

    start: float
    end: float
    text: str
    score: float = 0.0
    reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def words(self) -> int:
        return len(self.text.split())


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
