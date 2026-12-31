"""Tests for the Telegram command menu (LAG-1440).

The four visible learner commands are published with ``set_my_commands`` at startup; the
hidden ``/zart`` easter egg stays out of the menu. No network: the bot is a fake recorder.
"""

from __future__ import annotations

from typing import Any

import pytest
from telegram import BotCommand

from babciobot.bot import app as app_module
from babciobot.bot import commands
from babciobot.bot.app import build_application
from babciobot.bot.commands import MENU, register_menu
from babciobot.coach.messages import help_text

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


@pytest.mark.asyncio
async def test_menu_hides_the_easter_egg_and_internal_commands() -> None:
    """``/zart`` (formerly ``/chuj``), ``/start`` and ``/status`` never reach the menu."""
    bot = FakeMenuBot()

    await register_menu(bot)

    published = {entry.command for entry in bot.published or []}
    assert "zart" not in published
    assert "chuj" not in published
    assert "start" not in published
    assert "status" not in published


def test_menu_names_survive_the_telegram_command_format() -> None:
    """Command names are lowercase Latin, without the slash Telegram rejects."""
    for entry in MENU:
        assert entry.command == entry.command.lower()
        assert entry.command.isascii() and entry.command.isalpha()
        assert 1 <= len(entry.description) <= 256


def test_menu_agrees_with_the_pomoc_help_text() -> None:
    """Every menu command is listed in ``/pomoc``, so the two cannot drift apart."""
    help_uk = help_text("uk")
    for entry in MENU:
        assert f"/{entry.command}" in help_uk


@pytest.mark.asyncio
async def test_post_init_registers_the_menu(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Startup publishes the menu through the same bot the application runs."""
    recorded: list[Any] = []

    async def fake_register(bot: Any) -> None:
        recorded.append(bot)

    async def no_loop(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(commands, "register_menu", fake_register)
    monkeypatch.setattr(app_module, "start_ping_loop", no_loop)
    monkeypatch.setattr(app_module.last_seen, "start_last_seen_loop", no_loop)
    app = build_application(configured_config, "123456:fake-token-for-tests")

    await app.post_init(app)

    assert recorded == [app.bot]
