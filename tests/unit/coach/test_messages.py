"""Tests for the short coach-voice command lines in ``babciobot.coach.messages``."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from babciobot.coach.messages import help_text, nothing_to_close, talk_closed
from babciobot.coach.persona import DEFAULT_COACH_LANGUAGE, SUPPORTED_COACH_LANGUAGES

COMMANDS = ("/dalej", "/zglos", "/koniec", "/pomoc")
LINES = (help_text, talk_closed, nothing_to_close)


@pytest.mark.parametrize("language", SUPPORTED_COACH_LANGUAGES)
def test_help_text_lists_every_visible_command_and_never_the_easter_egg(language: str) -> None:
    text = help_text(language)
    assert all(command in text for command in COMMANDS)
    assert "/zart" not in text.lower()
    assert "/chuj" not in text.lower()


@pytest.mark.parametrize("line", LINES)
def test_each_line_defaults_and_falls_back_to_the_default_language(line: Callable[[str], str]) -> None:
    assert line() == line(DEFAULT_COACH_LANGUAGE) == line("xx")


@pytest.mark.parametrize("line", LINES)
def test_each_line_is_non_empty_and_written_in_every_language(line: Callable[[str], str]) -> None:
    texts = [line(language) for language in SUPPORTED_COACH_LANGUAGES]
    assert all(text.strip() for text in texts)
    assert len(set(texts)) == len(SUPPORTED_COACH_LANGUAGES)


@pytest.mark.parametrize("language", SUPPORTED_COACH_LANGUAGES)
def test_nothing_to_close_differs_from_talk_closed(language: str) -> None:
    assert nothing_to_close(language) != talk_closed(language)
