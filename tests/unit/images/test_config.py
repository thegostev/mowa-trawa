"""Tests for the [images] config section (LAG-1176)."""

from __future__ import annotations

from pathlib import Path

from babciobot.config import load_config

_HEADER = """
[llm]
base_url = "https://example.invalid/v1"
timeout_seconds = 30
max_retries = 1
retry_backoff_seconds = 0
"""


def _write(tmp_path: Path, body: str) -> Path:
    """Write a minimal config.toml and return its path."""
    path = tmp_path / "config.toml"
    path.write_text(_HEADER + body, encoding="utf-8")
    return path


def test_parses_images_section(tmp_path: Path) -> None:
    """Explicit [images] values land on Config.images."""
    path = _write(
        tmp_path,
        """
[images]
provider = "gemini"
model = "gemini-3.1-flash-image"
timeout_seconds = 45
""",
    )
    cfg = load_config(path, load_secrets=False)
    assert cfg.images.provider == "gemini"
    assert cfg.images.model == "gemini-3.1-flash-image"
    assert cfg.images.timeout_seconds == 45


def test_images_defaults_when_section_absent(tmp_path: Path) -> None:
    """A config without [images] falls back to gemini and the documented model."""
    cfg = load_config(_write(tmp_path, ""), load_secrets=False)
    assert cfg.images.provider == "gemini"
    assert cfg.images.model == "gemini-3.1-flash-image"
    assert cfg.images.timeout_seconds > 0
