"""Speech numbers from word timestamps: pace, pauses over one second, filler count.

Pure functions only, so the facts are testable without audio or a model. The filler list is
the Polish one from the LAG-1200 research: ``yyy``, ``eee``, ``yhm``, ``no``, ``jakby``,
``wiesz``. ``no`` is also an ordinary Polish word, so the count is a hint, not a verdict.
"""

from __future__ import annotations

import re

from babciobot.speech.models import SpeechNumbers, Transcript

FILLERS = frozenset({"yyy", "eee", "yhm", "no", "jakby", "wiesz"})
_WORD = re.compile(r"\b\w+\b", re.UNICODE)

#: A break longer than this many seconds counts as one long pause.
PAUSE_SECONDS = 1.0


def speech_numbers(transcript: Transcript) -> SpeechNumbers:
    """Compute the factual numbers for one transcript.

    Args:
        transcript: The transcript, with the word timestamps the engine returned.
    """
    words = transcript.words
    duration = words[-1].end if words else 0.0
    wpm = len(words) / duration * 60.0 if duration > 0 else 0.0
    pauses = sum(
        1
        for previous, current in zip(words, words[1:], strict=False)
        if current.start - previous.end > PAUSE_SECONDS
    )
    fillers = sum(
        1 for token in _WORD.findall(transcript.text.casefold()) if token in FILLERS
    )
    return SpeechNumbers(
        words_per_minute=round(wpm, 1),
        pauses_over_second=pauses,
        filler_count=fillers,
        duration_seconds=round(duration, 1),
    )
