"""Audio conversion and length checks for a Telegram voice note.

Telegram sends OGG/Opus. Superwhisper's handoff is measured against the file's duration, and
``afinfo``/``ffprobe`` read WAV reliably, so every note is converted to 16 kHz mono WAV
first. ffmpeg is a host dependency (LAG-1200), not a Python package.
"""

from __future__ import annotations

import subprocess
from pathlib import Path


class AudioError(Exception):
    """The voice file could not be read, converted or measured."""


class AudioTooLong(AudioError):
    """The note exceeds the product's limit; it must be sent in parts."""

    def __init__(self, seconds: float, max_seconds: int) -> None:
        super().__init__(f"voice note is {seconds:.0f} s, limit {max_seconds} s")
        self.seconds = seconds
        self.max_seconds = max_seconds


def to_wav(source: Path, target: Path) -> None:
    """Convert any audio file to 16 kHz mono WAV.

    Raises:
        AudioError: if ffmpeg fails.
    """
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source),
                "-ac",
                "1",
                "-ar",
                "16000",
                str(target),
            ],
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise AudioError(f"ffmpeg could not convert {source}: {exc}") from exc


def duration_seconds(path: Path) -> float:
    """Return an audio file's duration in seconds, read with ffprobe.

    Raises:
        AudioError: if ffprobe fails or reports no duration.
    """
    try:
        output = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return float(output)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        raise AudioError(f"ffprobe could not measure {path}: {exc}") from exc


def check_length(seconds: float, max_seconds: int) -> None:
    """Raise :class:`AudioTooLong` when the note exceeds the product limit."""
    if seconds > max_seconds:
        raise AudioTooLong(seconds, max_seconds)
