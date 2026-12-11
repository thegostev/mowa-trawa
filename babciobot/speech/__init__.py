"""Voice answers: audio conversion, Superwhisper transcription and speech numbers."""

from __future__ import annotations

from babciobot.config import Config, ConfigError
from babciobot.speech.audio import AudioError, AudioTooLong, check_length, duration_seconds, to_wav
from babciobot.speech.models import SpeechNumbers, Transcript, Word
from babciobot.speech.numbers import speech_numbers
from babciobot.speech.pronunciation import pronunciation_hint
from babciobot.speech.superwhisper import SuperwhisperSettings, SuperwhisperTranscriber
from babciobot.speech.transcriber import Transcriber, TranscriberBusy, TranscriptionError

_BACKENDS = {"superwhisper": SuperwhisperTranscriber}


def make_transcriber(config: Config) -> Transcriber:
    """Build the transcriber named by ``[speech] backend``.

    Raises:
        ConfigError: if the backend is unknown, naming the known ones.
    """
    backend = config.speech.backend
    factory = _BACKENDS.get(backend)
    if factory is None:
        known = ", ".join(sorted(_BACKENDS))
        raise ConfigError(
            f"Unknown [speech] backend {backend!r}. Known backends: {known}."
        )
    return factory(
        SuperwhisperSettings(
            mode_key=config.speech.mode_key,
            restore_mode_key=config.speech.restore_mode_key,
            recordings_dir=config.speech.recordings_dir,
            lock_path=config.speech.lock_path,
            timeout_seconds=config.speech.timeout_seconds,
            lock_timeout_seconds=config.speech.lock_timeout_seconds,
            modes_dir=config.speech.modes_dir,
        )
    )


__all__ = [
    "AudioError",
    "AudioTooLong",
    "SpeechNumbers",
    "SuperwhisperSettings",
    "SuperwhisperTranscriber",
    "Transcriber",
    "TranscriberBusy",
    "TranscriptionError",
    "Transcript",
    "Word",
    "check_length",
    "duration_seconds",
    "make_transcriber",
    "pronunciation_hint",
    "speech_numbers",
    "to_wav",
]
