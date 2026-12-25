"""Guard tests for ADR 0004: the accepted voice answers pipeline.

The speech package and the coach cite this ADR as the source of the voice pipeline.
These tests keep the decision, the spike table and the alternatives from being dropped
or rewritten without a deliberate change to the record.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ADR_0004 = REPO_ROOT / "docs" / "adr" / "0004-voice-answers-pipeline.md"

REQUIRED_SECTIONS = (
    "## Context",
    "## Decision",
    "## Spike result (2026-12-11)",
    "## Consequences",
    "## Alternatives considered",
)


def _read() -> str:
    """Read ADR 0004 as UTF-8 text."""
    return ADR_0004.read_text(encoding="utf-8")


def test_adr_0004_exists_and_is_accepted() -> None:
    """ADR 0004 is committed as an accepted decision."""
    text = _read()
    assert text.startswith("# 0004 - ")
    assert "Status: accepted" in text
    for section in REQUIRED_SECTIONS:
        assert section in text, section


def test_adr_0004_decides_superwhisper_numbers_and_gemini_hint() -> None:
    """The decision keeps the three parts of the pipeline and the fallbacks."""
    text = " ".join(_read().split())
    assert "Superwhisper's `Mowa` mode" in text
    assert "Scribe" in text
    assert "computed in code from the" in text
    assert "**Pronunciation hint: Gemini audio input**" in text
    assert "If it fails, the feedback goes out without it." in text
    assert "mlx-whisper stays a documented fallback" in text
    assert "`coach.reply()`" in text


def test_adr_0004_keeps_the_spike_table_and_its_numbers() -> None:
    """The spike result table records the three measured runs and the p50 target."""
    text = _read()
    rows = re.findall(r"^\| ([^|]+)\|", text, flags=re.MULTILINE)
    assert "Input " in rows
    assert "30 s " in rows
    assert "2 min, AI on " in rows
    assert "2 min, AI off " in rows
    assert "**7 s**" in text
    assert "p50 target of 15 s" in text
    assert "Not measured:" in text


def test_adr_0004_lists_the_alternatives_considered() -> None:
    """Every rejected option keeps its reason."""
    text = _read()
    for option in (
        "**Local mlx-whisper**",
        "**Gemini for everything**",
        "**Superwhisper built-in analysis**",
        "**Text only**",
    ):
        assert option in text, option


def test_adr_0004_has_no_personal_data() -> None:
    """The committed ADR carries no email address or real learner data."""
    assert "@" not in _read()
