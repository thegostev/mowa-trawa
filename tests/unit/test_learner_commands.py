"""Tests for the DM learner commands ``/dalej``, ``/koniec`` and ``/pomoc`` (LAG-1439)."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from babciobot.bot import handlers
from babciobot.coach.messages import help_text
from babciobot.config import LearnerConfig
from tests.unit.test_bot import PRIVATE, make_context, make_update


def _polish_config(config: Any) -> Any:
    """Return the config with Ania's coach language set to Polish."""
    learner = LearnerConfig(key="ania", display_name="Ania", coach_language="pl")
    return dataclasses.replace(config, learners={**config.learners, "ania": learner})


@pytest.mark.asyncio
async def test_pomoc_replies_with_the_help_text(configured_config: Any) -> None:
    """A DM ``/pomoc`` sends the help text in the coach language."""
    update = make_update("/pomoc", chat_id=111111, chat_type=PRIVATE)
    await handlers.pomoc_command(update, make_context(configured_config))
    assert update.effective_message.replies == [help_text("uk")]
    update = make_update("/pomoc", chat_id=111111, chat_type=PRIVATE)
    await handlers.pomoc_command(update, make_context(_polish_config(configured_config)))
    assert update.effective_message.replies == [help_text("pl")]
