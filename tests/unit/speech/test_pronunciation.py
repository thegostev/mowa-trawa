"""Tests for the Gemini pronunciation hint: it returns text or None, never raises."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from babciobot.speech import pronunciation

REPO_ROOT = Path(__file__).resolve().parents[3]


class FakeModels:
    """Records generate_content calls and returns canned text or raises."""

    def __init__(self, *, text: str = "Stress the final syllable.", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        """Record the call, then return the canned response or raise."""
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(text=self.text)


class FakeClient:
    """Minimal ``google.genai.Client`` stand-in."""

    def __init__(self, **kwargs: Any) -> None:
        self.models = FakeModels(**kwargs)


class FakeLog:
    """Records llm_calls rows without a database."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def log(self, **kwargs: Any) -> int:
        """Record one row and return a fake id."""
        self.rows.append(kwargs)
        return len(self.rows)


def config(tmp_config: Any) -> Any:
    """Point the config's repo_root at the real repo so the prompt file is found."""
    return dataclasses.replace(tmp_config, repo_root=REPO_ROOT)


def test_hint_returns_text_and_logs_ok(tmp_path: Path, tmp_config: Any) -> None:
    """The audio and a coach-language prompt go to Gemini; the text comes back."""
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"wav-bytes")
    client, log = FakeClient(), FakeLog()

    hint = pronunciation.pronunciation_hint(
        config(tmp_config), wav, "uk", client=client, log=log
    )

    assert hint == "Stress the final syllable."
    call = client.models.calls[0]
    assert call["model"] == "gemini-3.8-flash"
    assert "Ukrainian" in call["contents"][0]
    assert len(call["contents"]) == 2
    assert log.rows[0]["job"] == "pronunciation"
    assert log.rows[0]["status"] == "ok"


def test_a_model_failure_returns_none_and_logs(tmp_path: Path, tmp_config: Any) -> None:
    """A failed hint must not fail the coach's answer."""
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"wav-bytes")
    log = FakeLog()

    hint = pronunciation.pronunciation_hint(
        config(tmp_config),
        wav,
        "pl",
        client=FakeClient(error=RuntimeError("quota")),
        log=log,
    )

    assert hint is None
    assert log.rows[0]["status"] == "error"
    assert "quota" in log.rows[0]["error"]


def test_an_empty_answer_is_not_a_hint(tmp_path: Path, tmp_config: Any) -> None:
    """No text means no separate message, not a blank one."""
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"wav-bytes")

    hint = pronunciation.pronunciation_hint(
        config(tmp_config), wav, "en", client=FakeClient(text="  "), log=FakeLog()
    )

    assert hint is None


def test_disabled_hint_makes_no_call(tmp_path: Path, tmp_config: Any) -> None:
    """``[speech] hint_enabled = false`` skips the model entirely."""
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"wav-bytes")
    disabled = dataclasses.replace(
        config(tmp_config),
        speech=dataclasses.replace(tmp_config.speech, hint_enabled=False),
    )
    client = FakeClient()

    hint = pronunciation.pronunciation_hint(
        disabled, wav, "uk", client=client, log=FakeLog()
    )

    assert hint is None
    assert client.models.calls == []
