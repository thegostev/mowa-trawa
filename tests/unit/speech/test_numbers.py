"""Tests for the factual speech numbers: pace, long pauses and fillers."""

from __future__ import annotations

from babciobot.speech.models import Transcript, Word
from babciobot.speech.numbers import FILLERS, speech_numbers


def transcript(words: tuple[Word, ...], text: str) -> Transcript:
    """Build a transcript around the given words."""
    return Transcript(text=text, words=words, engine="fake")


def test_pace_uses_word_timestamps() -> None:
    """Six words across six seconds is 60 words per minute."""
    words = tuple(Word(start=index, end=index + 1.0, text="słowo") for index in range(6))

    numbers = speech_numbers(transcript(words, "słowo " * 6))

    assert numbers.words_per_minute == 60.0
    assert numbers.duration_seconds == 6.0


def test_pauses_over_one_second_are_counted() -> None:
    """A gap of 1.5 s counts; a gap of 0.4 s does not."""
    words = (
        Word(0.0, 0.5, "Jestem"),
        Word(0.9, 1.4, "tutaj"),
        Word(2.9, 3.4, "i"),
        Word(3.8, 4.3, "mówię"),
    )

    numbers = speech_numbers(transcript(words, "Jestem tutaj i mówię"))

    assert numbers.pauses_over_second == 1


def test_fillers_are_counted_from_the_text() -> None:
    """The Polish filler list is matched case-insensitively on word boundaries."""
    words = (Word(0.0, 1.0, "yyy"), Word(1.1, 2.0, "eee"), Word(2.1, 3.0, "tak"))

    numbers = speech_numbers(transcript(words, "Yyy eee tak, no jakby"))

    assert numbers.filler_count == 4
    assert "no" in FILLERS


def test_empty_transcript_is_zero_not_a_crash() -> None:
    """A note with no word timestamps still yields numbers the coach can read."""
    numbers = speech_numbers(Transcript(text="", words=(), engine="fake"))

    assert numbers.words_per_minute == 0.0
    assert numbers.pauses_over_second == 0
    assert numbers.duration_seconds == 0.0
    assert "0.0 words/min" in numbers.coach_note()
