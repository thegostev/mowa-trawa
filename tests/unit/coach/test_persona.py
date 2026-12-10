"""Tests for the versioned coach persona prompt."""

from __future__ import annotations

from pathlib import Path

import pytest

from babciobot.coach.persona import (
    DEFAULT_COACH_LANGUAGE,
    PROMPT_PATH,
    SUPPORTED_COACH_LANGUAGES,
    CoachLanguageError,
    PersonaError,
    coach_system_prompt,
    compose_system_prompt,
    language_name,
    load_persona_text,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_prompt_file_lives_in_the_repo() -> None:
    """The persona is a versioned file in prompts/, never a string in code."""
    assert PROMPT_PATH == REPO_ROOT / "prompts" / "coach.md"
    assert PROMPT_PATH.is_file()


def test_persona_text_is_nonempty_and_has_the_language_placeholder() -> None:
    text = load_persona_text()
    assert "{{coach_language}}" in text
    assert len(text) > 200


def test_persona_requires_polish_examples_and_plain_words() -> None:
    """The spec's teaching rules are in the file, not only in this test's head."""
    text = load_persona_text().lower()
    assert "polish" in text
    assert "grammar" in text  # always in a prohibition: no grammar terminology
    assert "examples" in text
    assert "plain words" in text


def test_load_persona_text_reads_an_explicit_path(tmp_path: Path) -> None:
    path = tmp_path / "coach.md"
    path.write_text("Be patient. Explain in {{coach_language}}.", encoding="utf-8")
    assert load_persona_text(path) == "Be patient. Explain in {{coach_language}}."


def test_missing_persona_file_raises(tmp_path: Path) -> None:
    with pytest.raises(PersonaError, match="not found"):
        load_persona_text(tmp_path / "missing.md")


def test_persona_without_the_placeholder_raises(tmp_path: Path) -> None:
    path = tmp_path / "coach.md"
    path.write_text("No language slot here.", encoding="utf-8")
    with pytest.raises(PersonaError, match="coach_language"):
        load_persona_text(path)


def test_default_language_is_ukrainian() -> None:
    prompt = coach_system_prompt()
    assert DEFAULT_COACH_LANGUAGE == "uk"
    assert "Ukrainian" in prompt
    assert "{{coach_language}}" not in prompt


@pytest.mark.parametrize(
    ("code", "name"),
    [("uk", "Ukrainian"), ("pl", "Polish"), ("en", "English"), ("ru", "Russian")],
)
def test_every_supported_language_is_filled_in(code: str, name: str) -> None:
    prompt = coach_system_prompt(code)
    assert name in prompt
    assert "{{coach_language}}" not in prompt


def test_supported_languages_are_the_config_ones() -> None:
    """config.py cannot import coach (layer rule), so the two sets must not drift."""
    from babciobot.config import COACH_LANGUAGES

    assert set(SUPPORTED_COACH_LANGUAGES) == set(COACH_LANGUAGES)


def test_unknown_language_raises_a_clear_error() -> None:
    with pytest.raises(CoachLanguageError, match="de"):
        language_name("de")
    with pytest.raises(CoachLanguageError):
        compose_system_prompt("Explain in {{coach_language}}.", "de")


def test_compose_is_pure_and_leaves_the_template_alone() -> None:
    template = "Explain in {{coach_language}}. Polish examples."
    first = compose_system_prompt(template, "en")
    second = compose_system_prompt(template, "en")
    assert first == second
    assert template == "Explain in {{coach_language}}. Polish examples."


def test_golden_correction_prompt_is_unaffected_by_the_persona() -> None:
    """The golden set scores corrections; the coach persona must not leak into it."""
    from scripts.benchmark.prompts import build_correction_messages
    from scripts.correct import SYSTEM_PROMPT

    persona = load_persona_text()
    messages = build_correction_messages("Ja jest w domu")
    assert messages == [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "Ja jest w domu"},
    ]
    assert persona not in messages[0]["content"]
