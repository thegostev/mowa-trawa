"""Speech domain objects: one transcript, its word timestamps, and the derived numbers.

Plain frozen dataclasses, no I/O. :class:`SpeechNumbers` is computed from the word
timestamps by :mod:`babciobot.speech.numbers`; it is factual (pace, pauses, fillers) and
never a model's opinion.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Word:
    """One transcribed word with its start and end offset in seconds."""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Transcript:
    """A spoken answer as text plus the word timestamps that produced it."""

    text: str
    words: tuple[Word, ...]
    engine: str


@dataclass(frozen=True)
class SpeechNumbers:
    """Facts about a voice answer: pace, long pauses and filler words."""

    words_per_minute: float
    pauses_over_second: int
    filler_count: int
    duration_seconds: float

    def coach_note(self) -> str:
        """Return the one factual line the coach sees about the voice answer."""
        return (
            f"{self.words_per_minute:.1f} words/min, "
            f"{self.pauses_over_second} pause(s) over 1 s, "
            f"{self.filler_count} filler(s) "
            f"(yyy, eee, yhm, no, jakby, wiesz), "
            f"{self.duration_seconds:.0f} s long"
        )
