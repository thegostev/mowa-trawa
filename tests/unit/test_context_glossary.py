"""Guard tests for the CONTEXT glossary (LAG-1194, LAG-1452).

Code, tests and prompts use the glossary's words. These tests keep the talk-routing and
product terms from being dropped and keep retired words out of the active vocabulary.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTEXT = REPO_ROOT / "CONTEXT.md"
REQUIRED_TERMS = (
    "**Coaching talk**",
    "**Free chat**",
    "**Ask on return**",
    "**Work button**",
    "**Training plugin**",
    "**Task format**",
    "**Voice answer**",
    "**Speech numbers**",
    "**Pronunciation hint**",
    "**B2 line**",
    "**Flagged set**",
    "**Group settings**",
    "**Catalog**",
    "**Streak**",
)
RETIRED_TERMS = ("session", "card loop", "seam", "anchor time", "Discuss button")


def _read() -> str:
    """Read CONTEXT.md as UTF-8 text."""
    return CONTEXT.read_text(encoding="utf-8")


def test_context_keeps_the_glossary_terms() -> None:
    """Every LAG-1194 term has its entry in the glossary."""
    text = " ".join(_read().split())
    for term in REQUIRED_TERMS:
        assert term in text, term


def test_context_describes_talk_routing() -> None:
    """The glossary keeps one open talk, stickiness and the lazy idle close."""
    text = " ".join(_read().split())
    assert "at most one open talk" in text
    assert "sticky" in text
    assert "closes lazily" in text
    assert "talk_idle_minutes" in text


def test_free_chat_is_documented_as_built() -> None:
    """Free chat has no material and is not marked planned or blocked on the schema."""
    text = " ".join(_read().split())
    assert "**Free chat** - a coaching talk with no material (`material_id` NULL)." in text
    assert "planned, LAG-1195) a coaching talk" not in text
    assert "talks.material_id` to become nullable" not in text


def test_retired_words_stay_out_of_the_active_glossary() -> None:
    """Retired words live only in the Retired words section."""
    body, marker, retired = _read().partition("## Retired words")
    assert marker, "Retired words section is missing"
    for word in RETIRED_TERMS:
        assert word in retired, word
    for word in ("card loop", "seam", "anchor time", "Discuss button"):
        assert word not in body, word
