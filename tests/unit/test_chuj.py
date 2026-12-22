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
