"""Tests for the hidden /chuj easter egg LLM job (no Telegram, no network)."""

from __future__ import annotations

from pathlib import Path

import pytest

from babciobot.bot import chuj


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
