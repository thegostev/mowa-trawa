"""Tests for the committed product PRDs: the marketplace decision and telc ranking.

These guard the two docs that every training plugin cites, so a deleted file, a dropped
section or a broken ranking table fails ``make check`` instead of going unnoticed.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PRD_DIR = REPO_ROOT / "docs" / "prd"
MARKETPLACE_PRD = PRD_DIR / "0001-telc-training-marketplace.md"
TELC_AREAS = PRD_DIR / "telc-areas.md"

REQUIRED_MARKETPLACE_SECTIONS = (
    "## Decision",
    "## MVP",
    "## Non-goals",
    "## Consequences",
    "## Alternatives considered",
)


def _read(path: Path) -> str:
    """Read one committed PRD as UTF-8 text."""
    return path.read_text(encoding="utf-8")


def test_marketplace_prd_has_the_group_decision_mvp_and_non_goals() -> None:
    """PRD 0001 keeps the group-as-shelf decision, MVP table and non-goals."""
    text = _read(MARKETPLACE_PRD)
    assert "Status: accepted" in text
    assert "**Group = shelf.**" in text
    assert "| Plugin | Task format | What the learner does |" in text
    for section in REQUIRED_MARKETPLACE_SECTIONS:
        assert section in text, section


def test_marketplace_prd_uses_only_the_fake_learners() -> None:
    """Examples name Ania and Piotr; the PRD carries no real learner data."""
    text = _read(MARKETPLACE_PRD)
    assert "Ania" in text
    assert "Piotr" in text
    assert "@" not in text


def test_telc_areas_ranks_every_task_format_once() -> None:
    """The ranking lists ranks 1-8 in order and the rules every plugin follows."""
    text = _read(TELC_AREAS)
    ranks = [int(rank) for rank in re.findall(r"^\| (\d+) \|", text, flags=re.MULTILINE)]
    assert ranks == list(range(1, 9))
    assert "## Rules for plugins" in text
    assert "Every plugin names its task format and the points it moves." in text


def test_marketplace_prd_points_at_the_telc_ranking() -> None:
    """PRD 0001 cites ``telc-areas.md`` as the source of the MVP order."""
    assert "telc-areas.md" in _read(MARKETPLACE_PRD)
