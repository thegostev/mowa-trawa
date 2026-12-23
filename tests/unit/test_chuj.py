"""Tests for the hidden /chuj easter egg LLM job (no Telegram, no network)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from babciobot.bot import chuj
from babciobot.llm import LLMClient
from babciobot.llm.logging import LlmCallsLog


class _Completions:
    """Fake OpenAI completions recording each request and replaying scripted replies."""

    def __init__(self, replies: list[str]) -> None:
        self._replies = iter(replies)
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def create(self, *, model: str, messages: list[dict[str, str]]) -> Any:
        self.calls.append((model, messages))
        return SimpleNamespace(
            choices=[
                SimpleNamespace(message=SimpleNamespace(content=next(self._replies)))
            ],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=2, total_tokens=3),
        )


def _client(config: Any, replies: list[str]) -> tuple[LLMClient, _Completions, LlmCallsLog]:
    """Build an LLMClient over a fake OpenAI endpoint and a temp llm_calls log."""
    completions = _Completions(replies)
    log = LlmCallsLog(config.storage.db_path)
    fake = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return LLMClient(config, client=fake, log=log), completions, log


def test_read_prompt_reads_the_committed_file() -> None:
    """The committed prompt asks for a Polish street-slang joke and Ukrainian translation."""
    text = chuj.read_prompt()
    assert "street" in text.lower()
    assert "ukrainian" in text.lower()


def test_read_prompt_rejects_missing_and_empty_files(tmp_path: Path) -> None:
    """A missing or blank prompt raises PromptError naming the problem."""
    with pytest.raises(chuj.PromptError):
        chuj.read_prompt(tmp_path / "missing.md")
    empty = tmp_path / "empty.md"
    empty.write_text("  \n", encoding="utf-8")
    with pytest.raises(chuj.PromptError):
        chuj.read_prompt(empty)


def test_tell_joke_returns_the_joke_and_logs_under_chuj(tmp_config: Any) -> None:
    """The job sends the committed prompt and logs its ok attempt under job chuj."""
    config = replace(tmp_config, models={"chuj": "fake-model"})
    payload = json.dumps({"polish": "Siema, co tam?", "ukrainian": "Привіт, як справи?"})
    client, completions, log = _client(config, [payload])

    result = chuj.tell_joke(client)

    assert result == chuj.Joke(polish="Siema, co tam?", ukrainian="Привіт, як справи?")
    model, messages = completions.calls[0]
    assert model == "fake-model"
    user_messages = [m["content"] for m in messages if m["role"] == "user"]
    assert chuj.read_prompt() in user_messages[0]
    rows = log.recent(10)
    assert len(rows) == 1
    assert rows[0]["job"] == "chuj"
    assert rows[0]["status"] == "ok"
    client.close()
    log.close()


@pytest.mark.parametrize("name", ["missing.md", "empty.md"])
def test_tell_joke_returns_none_on_prompt_failure(
    tmp_path: Path, tmp_config: Any, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    """A missing or blank prompt returns None, logs a warning, and never calls the model."""
    path = tmp_path / name
    if name == "empty.md":
        path.write_text(" \n", encoding="utf-8")
    config = replace(tmp_config, models={"chuj": "fake-model"})
    client, completions, log = _client(config, [])

    assert chuj.tell_joke(client, prompt_path=path) is None

    assert completions.calls == []
    assert "chuj job skipped" in caplog.text
    client.close()
    log.close()


def test_tell_joke_returns_none_and_logs_every_failed_attempt(tmp_config: Any) -> None:
    """Bad model output returns None; every retry attempt is logged under job chuj."""
    config = replace(tmp_config, models={"chuj": "fake-model"})
    client, completions, log = _client(config, ["not json", "still not json"])

    assert chuj.tell_joke(client) is None

    assert len(completions.calls) == 2
    rows = log.recent(10)
    assert len(rows) == 2
    assert all(row["job"] == "chuj" and row["status"] == "error" for row in rows)
    client.close()
    log.close()


def test_tell_joke_returns_none_when_no_model_is_configured(tmp_config: Any) -> None:
    """A missing model configuration is a model failure, not an exception."""
    client, completions, log = _client(tmp_config, [])

    assert chuj.tell_joke(client) is None

    assert completions.calls == []
    client.close()
    log.close()


def test_tell_joke_returns_none_on_blank_joke(tmp_config: Any) -> None:
    """An empty Polish or Ukrainian field is rejected at the JSON edge and returns None."""
    config = replace(tmp_config, models={"chuj": "fake-model"})
    blank = json.dumps({"polish": "   ", "ukrainian": "Привіт"})
    client, completions, log = _client(config, [blank, blank])

    assert chuj.tell_joke(client) is None

    assert len(completions.calls) == 2
    assert all(row["status"] == "error" for row in log.recent(10))
    client.close()
    log.close()
