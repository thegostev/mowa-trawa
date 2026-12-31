"""Tests for the Telegram command menu (LAG-1440).

The four visible learner commands are published with ``set_my_commands`` at startup; the
hidden ``/zart`` easter egg stays out of the menu. No network: the bot is a fake recorder.
"""

from __future__ import annotations

import pytest
from telegram import BotCommand

from babciobot.bot.commands import register_menu

MENU_COMMAND_NAMES = ["dalej", "zglos", "koniec", "pomoc"]


class FakeMenuBot:
    """Stand-in for a Telegram bot that records the published command menu."""

    def __init__(self) -> None:
        """Start with no menu published."""
        self.published: list[list[BotCommand]] | None = None

    async def set_my_commands(self, commands: list[BotCommand]) -> None:
        """Record the menu Telegram would show in the ``/`` autocomplete."""
        self.published = list(commands)


@pytest.mark.asyncio
async def test_register_menu_publishes_exactly_the_four_learner_commands() -> None:
    """The menu holds /dalej, /zglos, /koniec and /pomoc, in that order."""
    bot = FakeMenuBot()

    await register_menu(bot)

    assert bot.published is not None
    assert [entry.command for entry in bot.published] == MENU_COMMAND_NAMES
    assert all(isinstance(entry, BotCommand) for entry in bot.published)
    assert all(entry.description.strip() for entry in bot.published)
