"""Tests for the Gemini image provider (LAG-1176) — offline, fake transport only."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from babciobot.config import ConfigError
from babciobot.db.schema import init_db
from babciobot.images import (
    GeminiImageProvider,
    ImageGenerationError,
    SqliteImageCallLog,
)

from .fakes import FakeClient, image_response


def _provider(tmp_config, client, log) -> GeminiImageProvider:
    """Build a provider around the fake transport and an explicit log."""
    return GeminiImageProvider(tmp_config, client=client, log=log)


def _log(tmp_path: Path, tmp_config) -> SqliteImageCallLog:
    """Create the real llm_calls log on a temp database."""
    db_path = init_db(tmp_path / "data" / "test.db")
    return SqliteImageCallLog(db_path)


def test_generate_returns_bytes_and_logs_one_ok_row(tmp_path: Path, tmp_config) -> None:
    """A successful call returns the image and writes exactly one llm_calls row."""
    log = _log(tmp_path, tmp_config)
    client = FakeClient(response=image_response(b"\x89PNG...", "image/png"))

    result = _provider(tmp_config, client, log).generate("a cat on a windowsill")

    assert result.image_bytes == b"\x89PNG..."
    assert result.mime_type == "image/png"
    assert result.prompt == "a cat on a windowsill"
    assert result.model == tmp_config.images.model

    rows = log.recent(limit=10)
    assert len(rows) == 1
    row = rows[0]
    assert row["job"] == "image"
    assert row["model"] == tmp_config.images.model
    assert row["attempt"] == 1
    assert row["status"] == "ok"
    assert row["error"] is None
    assert row["latency_ms"] is not None
    assert "image/png" in row["response_preview"]
    log.close()


def test_generate_passes_prompt_and_model_to_transport(tmp_config) -> None:
    """The prompt reaches the transport as contents and the configured model as model."""
    client = FakeClient()
    log = SqliteImageCallLog(tmp_config.storage.db_path)
    _provider(tmp_config, client, log).generate("scene prompt")
    call = client.models.calls[0]
    assert call["model"] == tmp_config.images.model
    assert call["contents"] == "scene prompt"
    log.close()


def test_missing_key_raises_config_error(tmp_config, monkeypatch) -> None:
    """No key anywhere and no injected client fails with the exact env var."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("babciobot.config._keychain_secret", lambda service: None)
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        GeminiImageProvider(tmp_config, log=None)


def test_api_error_is_logged_and_wrapped(tmp_path: Path, tmp_config) -> None:
    """A transport failure writes one error row, then raises ImageGenerationError."""
    log = _log(tmp_path, tmp_config)
    client = FakeClient(error=RuntimeError("quota exceeded"))

    with pytest.raises(ImageGenerationError, match="quota exceeded"):
        _provider(tmp_config, client, log).generate("prompt")

    rows = log.recent(limit=10)
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert "quota exceeded" in rows[0]["error"]
    log.close()


def test_blocked_response_is_logged_and_wrapped(tmp_path: Path, tmp_config) -> None:
    """A response with no image part is an error, not silently empty bytes."""
    log = _log(tmp_path, tmp_config)
    blocked = SimpleNamespace(
        candidates=[], prompt_feedback=SimpleNamespace(block_reason="SAFETY")
    )
    client = FakeClient(response=blocked)

    with pytest.raises(ImageGenerationError, match="no image"):
        _provider(tmp_config, client, log).generate("prompt")

    rows = log.recent(limit=10)
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    log.close()
