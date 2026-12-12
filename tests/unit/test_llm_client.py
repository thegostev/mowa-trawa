"""Tests for babciobot.llm.client — retry policy, JSON validation, model-not-found, logging.

Uses a fake OpenAI-compatible client injected via ``LLMClient(client=...)`` so no network
and no real API key are needed.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import openai
import pytest

from babciobot.llm import (
    AuthError,
    BadJsonResponse,
    Correction,
    JobNotConfigured,
    LLMClient,
    LlmClientError,
    ModelNotAvailable,
)
from babciobot.llm.logging import LlmCallsLog


class _Usage(SimpleNamespace):
    def __init__(self, p: int, c: int, t: int) -> None:
        super().__init__(prompt_tokens=p, completion_tokens=c, total_tokens=t)


class _Response(SimpleNamespace):
    def __init__(self, content: str, usage: Any | None = None) -> None:
        super().__init__(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=usage,
        )


class _Completions:
    """Records calls and yields the next behavior (content string, (content, usage), or Exception)."""

    def __init__(self, behaviors: list[Any]) -> None:
        self._iter = iter(behaviors)
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def create(self, model: str, messages: list[dict[str, str]]) -> Any:
        self.calls.append((model, messages))
        behavior = next(self._iter)
        if isinstance(behavior, Exception):
            raise behavior
        if isinstance(behavior, tuple):
            content, usage = behavior
        else:
            content, usage = behavior, _Usage(1, 2, 3)
        return _Response(content, usage)


def _fake_client(behaviors: list[Any]) -> SimpleNamespace:
    return SimpleNamespace(chat=SimpleNamespace(completions=_Completions(behaviors)))


def _client(cfg, behaviors, log):
    return LLMClient(cfg, client=_fake_client(behaviors), log=log), log


# --- Exception fakes: subclasses that bypass the openai SDK's __init__ (which needs an httpx.Response). ---


class _FakeNotFound(openai.NotFoundError):
    def __init__(self, message: str = "model not found") -> None:
        Exception.__init__(self, message)


class _FakeAuth(openai.AuthenticationError):
    def __init__(self, message: str = "bad key") -> None:
        Exception.__init__(self, message)


class _FakeTimeout(openai.APITimeoutError):
    def __init__(self, message: str = "timeout") -> None:
        Exception.__init__(self, message)


# --- happy paths ---


def test_complete_returns_content(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    client, _ = _client(tmp_config, [("poprawione", _Usage(7, 3, 10))], log)
    result = client.complete("correction", [{"role": "user", "content": "hi"}])
    assert result == "poprawione"
    rows = log.recent(1)
    assert rows[0]["status"] == "ok"
    assert rows[0]["attempt"] == 1
    assert rows[0]["total_tokens"] == 10
    client.close()


def test_complete_json_happy_path(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    payload = json.dumps({"corrected": "Jestem w domu", "explanation": "jest→jestem"})
    client, _ = _client(tmp_config, [payload], log)
    result = client.complete_json(
        "correction",
        [{"role": "user", "content": "Ja jest w domu"}],
        Correction,
    )
    assert isinstance(result, Correction)
    assert result.corrected == "Jestem w domu"
    assert log.recent(1)[0]["status"] == "ok"
    client.close()


def test_complete_json_strips_code_fences(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    fenced = "```json\n" + json.dumps({"corrected": "x", "explanation": "y"}) + "\n```"
    client, _ = _client(tmp_config, [fenced], log)
    result = client.complete_json("correction", [{"role": "user", "content": "x"}], Correction)
    assert result.corrected == "x"
    client.close()


# --- retries ---


def test_complete_json_retries_on_bad_then_good(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    good = json.dumps({"corrected": "ok", "explanation": "fixed"})
    client, _ = _client(tmp_config, ["not json at all", good], log)
    result = client.complete_json("correction", [{"role": "user", "content": "x"}], Correction)
    assert result.corrected == "ok"
    rows = log.recent(10)
    # two attempts: first error, second ok
    assert len(rows) == 2
    assert rows[1]["status"] == "error"  # newer first → second attempt is rows[0]
    assert rows[1]["attempt"] == 1
    assert rows[0]["status"] == "ok"
    assert rows[0]["attempt"] == 2
    client.close()


def test_complete_json_exhausts_retries_and_raises(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    client, _ = _client(tmp_config, ["nope", "still nope"], log)
    with pytest.raises(BadJsonResponse):
        client.complete_json("correction", [{"role": "user", "content": "x"}], Correction)
    assert log.count() == 2
    assert all(r["status"] == "error" for r in log.recent(2))
    client.close()


def test_transport_retry_then_success(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    client, _ = _client(tmp_config, [_FakeTimeout(), "recovered"], log)
    result = client.complete("correction", [{"role": "user", "content": "x"}])
    assert result == "recovered"
    rows = log.recent(2)
    assert rows[1]["status"] == "error"
    assert rows[0]["status"] == "ok"
    client.close()


def test_transport_exhausts_retries_and_raises(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    client, _ = _client(tmp_config, [_FakeTimeout(), _FakeTimeout()], log)
    from babciobot.llm.client import LlmClientError

    with pytest.raises(LlmClientError):
        client.complete("correction", [{"role": "user", "content": "x"}])
    assert log.count() == 2
    client.close()


# --- non-retryable errors ---


def test_model_not_found_raises_model_not_available(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    client, _ = _client(tmp_config, [_FakeNotFound()], log)
    with pytest.raises(ModelNotAvailable, match="retired"):
        client.complete("correction", [{"role": "user", "content": "x"}])
    assert log.count() == 1  # logged once, not retried
    client.close()


def test_auth_error_raises_auth_error(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    client, _ = _client(tmp_config, [_FakeAuth()], log)
    with pytest.raises(AuthError):
        client.complete("correction", [{"role": "user", "content": "x"}])
    assert log.count() == 1
    client.close()


# --- config resolution ---


def test_job_not_configured_raises_before_any_call(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    client = LLMClient(tmp_config, client=_fake_client([]), log=log)
    with pytest.raises(JobNotConfigured):
        client.complete("essay-grading", [{"role": "user", "content": "x"}])
    # No API call should have been made.
    assert client._client.chat.completions.calls == []
    client.close()


def test_model_override_used(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    client, _ = _client(tmp_config, [("ok", _Usage(1, 1, 2))], log)
    client.complete("correction", [{"role": "user", "content": "x"}], model="override-model")
    assert client._client.chat.completions.calls[0][0] == "override-model"
    client.close()


def test_json_instruction_appended_to_messages(tmp_config):
    log = LlmCallsLog(tmp_config.storage.db_path)
    payload = json.dumps({"corrected": "x", "explanation": "y"})
    client, _ = _client(tmp_config, [payload], log)
    client.complete_json("correction", [{"role": "user", "content": "x"}], Correction)
    sent = client._client.chat.completions.calls[0][1]
    # Original user message plus a trailing system instruction.
    assert sent[0]["role"] == "user"
    assert sent[-1]["role"] == "system"
    assert "valid JSON" in sent[-1]["content"]
    client.close()

def test_messages_without_a_user_turn_are_refused_before_any_call(tmp_config):
    """Ollama Cloud answers a system-only request with empty content (finish_reason "load",
    0 tokens), which then surfaced as a baffling JSON error (LAG-1174 live test)."""
    log = LlmCallsLog(tmp_config.storage.db_path)
    client = LLMClient(tmp_config, client=_fake_client([]), log=log)
    with pytest.raises(LlmClientError, match="user message"):
        client.complete_json("correction", [{"role": "system", "content": "x"}], Correction)
    assert client._client.chat.completions.calls == []
    client.close()


# --- the per-job fallback (LAG-1199) -------------------------------------------------


def _with_fallback(cfg, fallbacks):
    """Return a config whose ``[models.fallback]`` table says ``fallbacks``."""
    return replace(cfg, model_fallbacks=fallbacks)


def test_primary_ok_never_touches_the_fallback(tmp_config):
    """A healthy primary answers on attempt 1; the fallback model is never called."""
    log = LlmCallsLog(tmp_config.storage.db_path)
    config = _with_fallback(tmp_config, {"correction": "fallback-model"})
    client, _ = _client(config, [("primary answered", _Usage(1, 1, 2))], log)
    result = client.complete("correction", [{"role": "user", "content": "x"}])
    assert result == "primary answered"
    assert [call[0] for call in client._client.chat.completions.calls] == ["fake-model"]
    client.close()


def test_retired_model_falls_back_once_and_records_both(tmp_config, caplog):
    """404 on the primary: exactly one call to the fallback, and llm_calls shows both."""
    log = LlmCallsLog(tmp_config.storage.db_path)
    config = _with_fallback(tmp_config, {"correction": "fallback-model"})
    client, _ = _client(config, [_FakeNotFound(), ("fallback answered", _Usage(1, 1, 2))], log)
    with caplog.at_level(logging.WARNING):
        result = client.complete("correction", [{"role": "user", "content": "x"}])
    assert result == "fallback answered"
    calls = client._client.chat.completions.calls
    assert [call[0] for call in calls] == ["fake-model", "fallback-model"]
    rows = log.recent(2)  # newest first
    assert [(r["model"], r["status"]) for r in rows] == [
        ("fallback-model", "ok"),
        ("fake-model", "error"),
    ]
    assert rows[0]["attempt"] == 1  # the fallback is tried exactly once
    assert "trying fallback fallback-model once" in caplog.text
    client.close()


def test_bad_json_after_retries_falls_back(tmp_config):
    """The primary exhausted its JSON retries: the fallback's first reply validates."""
    log = LlmCallsLog(tmp_config.storage.db_path)
    config = _with_fallback(tmp_config, {"correction": "fallback-model"})
    good = json.dumps({"corrected": "ok", "explanation": "fixed"})
    client, _ = _client(config, ["nope", "still nope", good], log)
    result = client.complete_json("correction", [{"role": "user", "content": "x"}], Correction)
    assert isinstance(result, Correction)
    rows = list(reversed(log.recent(3)))
    assert [(r["model"], r["status"]) for r in rows] == [
        ("fake-model", "error"),
        ("fake-model", "error"),
        ("fallback-model", "ok"),
    ]
    client.close()


def test_transport_exhaustion_falls_back(tmp_config):
    """Timeouts on every primary attempt: the fallback rescues the call."""
    log = LlmCallsLog(tmp_config.storage.db_path)
    config = _with_fallback(tmp_config, {"correction": "fallback-model"})
    client, _ = _client(config, [_FakeTimeout(), _FakeTimeout(), "rescued"], log)
    result = client.complete("correction", [{"role": "user", "content": "x"}])
    assert result == "rescued"
    assert log.count() == 3
    assert log.recent(1)[0]["model"] == "fallback-model"
    client.close()


def test_both_models_failing_raises_the_primary_error(tmp_config):
    """If the fallback fails too, the original error surfaces: it names the broken id."""
    log = LlmCallsLog(tmp_config.storage.db_path)
    config = _with_fallback(tmp_config, {"correction": "fallback-model"})
    client, _ = _client(config, [_FakeNotFound(), _FakeNotFound()], log)
    with pytest.raises(ModelNotAvailable, match="fake-model"):
        client.complete("correction", [{"role": "user", "content": "x"}])
    assert log.count() == 2
    client.close()


def test_auth_failure_does_not_fall_back(tmp_config):
    """A bad key fails for every model: the second call would only burn quota."""
    log = LlmCallsLog(tmp_config.storage.db_path)
    config = _with_fallback(tmp_config, {"correction": "fallback-model"})
    client, _ = _client(config, [_FakeAuth()], log)
    with pytest.raises(AuthError):
        client.complete("correction", [{"role": "user", "content": "x"}])
    assert client._client.chat.completions.calls == [
        ("fake-model", [{"role": "user", "content": "x"}])
    ]
    client.close()


def test_fallback_equal_to_the_primary_is_not_called(tmp_config):
    """Pointing the fallback at the primary is a config slip, not a second attempt."""
    log = LlmCallsLog(tmp_config.storage.db_path)
    config = _with_fallback(tmp_config, {"correction": "fake-model"})
    client, _ = _client(config, [_FakeNotFound()], log)
    with pytest.raises(ModelNotAvailable):
        client.complete("correction", [{"role": "user", "content": "x"}])
    assert len(client._client.chat.completions.calls) == 1
    client.close()
