"""Tests for the Superwhisper transcriber: mode lookup, word parsing, wait, cleanup."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from babciobot.speech import superwhisper
from babciobot.speech.models import Transcript
from babciobot.speech.superwhisper import (
    SuperwhisperSettings,
    SuperwhisperTranscriber,
    _duration_matches,
    find_mode_key,
    parse_words,
)
from babciobot.speech.transcriber import TranscriberBusy


def settings(tmp_path: Path) -> SuperwhisperSettings:
    """Build settings with temp dirs and a short timeout."""
    modes = tmp_path / "modes"
    modes.mkdir()
    (modes / "custom-ANID.json").write_text(
        json.dumps({"name": "Mowa", "key": "custom-ANID"}), encoding="utf-8"
    )
    return SuperwhisperSettings(
        mode_key="mowa",
        restore_mode_key="custom",
        recordings_dir=tmp_path / "recordings",
        lock_path=tmp_path / ".superwhisper.lock",
        timeout_seconds=10,
        lock_timeout_seconds=2,
        modes_dir=modes,
    )


def test_mode_key_is_found_by_display_name(tmp_path: Path) -> None:
    """Superwhisper's generated key wins over a stale configured key."""
    assert (
        find_mode_key(settings(tmp_path).modes_dir, "Mowa", fallback="mowa")
        == "custom-ANID"
    )


def test_mode_lookup_falls_back_to_the_configured_key(tmp_path: Path) -> None:
    """No mode file at all keeps the configured key, so the error is visible later."""
    assert find_mode_key(tmp_path / "empty", "Mowa", fallback="mowa") == "mowa"


def test_parse_words_skips_malformed_segments() -> None:
    """Only segments with numeric start/end and text become words."""
    words = parse_words(
        [
            {"start": 0.0, "end": 0.5, "text": "Dzień"},
            {"start": "bad", "end": 1.0, "text": "dobry"},
            {"start": 1.0, "end": 1.5},
            "not a dict",
        ]
    )
    assert [(word.start, word.end, word.text) for word in words] == [(0.0, 0.5, "Dzień")]


def test_duration_match_uses_five_percent() -> None:
    """A recording of the wrong file must not be accepted."""
    assert _duration_matches(30_000, 30.0)
    assert _duration_matches(31_000, 30.0)
    assert not _duration_matches(32_000, 30.0)
    assert _duration_matches(None, 30.0)


class FakeOpener:
    """Records open calls and fabricates a completed recording on the file handoff."""

    def __init__(self, recordings_dir: Path) -> None:
        self.recordings_dir = recordings_dir
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, target: str, *, app: str | None = None) -> None:
        self.calls.append((target, app))
        if app == "Superwhisper" and target.endswith(".wav"):
            directory = self.recordings_dir / "new-recording"
            directory.mkdir(parents=True)
            (directory / "meta.json").write_text(
                json.dumps(
                    {
                        "duration": 30_000,
                        "processingTime": 1200,
                        "rawResult": "Dzień dobry, to jest próbka.",
                        "modelName": "Scribe (Cloud)",
                        "segments": [
                            {"start": 0.0, "end": 0.4, "text": "Dzień"},
                            {"start": 0.5, "end": 0.9, "text": "dobry"},
                        ],
                    }
                ),
                encoding="utf-8",
            )


class FakeClock:
    """A monotonic clock that only moves when asked."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        """Advance time instead of waiting."""
        self.now += seconds


def test_transcribe_returns_words_and_deletes_the_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The happy path: hand off, wait, parse, mark consumed, delete learner audio."""
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"fake")
    monkeypatch.setattr(superwhisper, "duration_seconds", lambda path: 30.0)
    clock = FakeClock()
    opener = FakeOpener(recordings)
    transcriber = SuperwhisperTranscriber(
        settings(tmp_path), opener=opener, clock=clock, sleep=clock.sleep
    )

    result = transcriber.transcribe(wav)

    assert isinstance(result, Transcript)
    assert result.text == "Dzień dobry, to jest próbka."
    assert [(word.start, word.text) for word in result.words] == [
        (0.0, "Dzień"),
        (0.5, "dobry"),
    ]
    assert result.engine == "Scribe (Cloud)"
    assert not (recordings / "new-recording").exists()
    targets = [target for target, _ in opener.calls]
    assert "superwhisper://mode?key=custom-ANID" in targets
    assert "superwhisper://mode?key=custom" in targets


def test_a_fresh_stub_makes_the_transcriber_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unfinished recording means the app is busy; do not hand off another file."""
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    (recordings / "stub").mkdir()
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"fake")
    monkeypatch.setattr(superwhisper, "duration_seconds", lambda path: 30.0)
    clock = FakeClock()

    transcriber = SuperwhisperTranscriber(
        settings(tmp_path), opener=FakeOpener(recordings), clock=clock, sleep=clock.sleep
    )

    with pytest.raises(TranscriberBusy):
        transcriber.transcribe(wav)


class TimeoutOpener:
    """Records calls but never produces a recording."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, target: str, *, app: str | None = None) -> None:
        self.calls.append(target)


def test_timeout_restores_the_meeting_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A silent Superwhisper fails the answer but never leaves the Mac on Mowa."""
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"fake")
    monkeypatch.setattr(superwhisper, "duration_seconds", lambda path: 30.0)
    clock = FakeClock()
    opener = TimeoutOpener()
    transcriber = SuperwhisperTranscriber(
        settings(tmp_path), opener=opener, clock=clock, sleep=clock.sleep
    )

    with pytest.raises(superwhisper.TranscriptionError):
        transcriber.transcribe(wav)
    assert "superwhisper://mode?key=custom" in opener.calls
