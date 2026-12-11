"""The transcription seam every speech backend implements, plus its failures."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from babciobot.speech.models import Transcript


class TranscriptionError(Exception):
    """A voice answer could not be transcribed."""


class TranscriberBusy(TranscriptionError):
    """Superwhisper (or its shared lock) is in use; the learner may retry shortly."""


class Transcriber(Protocol):
    """Turn one WAV file into a transcript with word timestamps. Blocking."""

    def transcribe(self, wav: Path) -> Transcript:
        """Transcribe ``wav`` and return the text with word timestamps."""
        ...
