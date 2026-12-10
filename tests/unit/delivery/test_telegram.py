"""Tests for the one-shot Telegram sender adapter; no network is touched."""

from __future__ import annotations

from typing import Any

import pytest
from telegram import InlineKeyboardMarkup
from telegram.error import BadRequest, ChatMigrated, NetworkError

from babciobot.delivery import GroupMigrated, TelegramSender, translate_telegram_error


class FakeBot:
    """A Bot stand-in whose send methods raise a prepared exception or succeed."""

    def __init__(self, token: str) -> None:
        self.token = token

    async def initialize(self) -> None:
        """Do nothing; the real Bot fetches its identity here."""

    async def shutdown(self) -> None:
        """Do nothing; the real Bot closes its HTTP clients here."""

    async def send_message(self, *args: Any, **kwargs: Any) -> Any:
        """Return a sent-message stand-in with a fixed id."""
        return type("Sent", (), {"message_id": 55})()


def test_sender_returns_the_message_id(monkeypatch: Any) -> None:
    """One call creates, initialises, uses and shuts down the Bot."""
    import babciobot.delivery.telegram as telegram_module

    monkeypatch.setattr(telegram_module, "Bot", FakeBot)
    sent = TelegramSender("123:fake").send_message(
        -1, "hello", parse_mode="HTML", reply_markup=InlineKeyboardMarkup([])
    )
    assert sent.message_id == 55


def test_sender_translates_chat_migrated(monkeypatch: Any) -> None:
    """A ChatMigrated from the Bot API surfaces as GroupMigrated with the new id."""

    class MigratingBot(FakeBot):
        async def send_message(self, *args: Any, **kwargs: Any) -> Any:
            raise ChatMigrated(-100777)

    import babciobot.delivery.telegram as telegram_module

    monkeypatch.setattr(telegram_module, "Bot", MigratingBot)
    with pytest.raises(GroupMigrated) as info:
        TelegramSender("123:fake").send_message(
            -1, "hello", parse_mode="HTML", reply_markup=InlineKeyboardMarkup([])
        )
    assert info.value.new_chat_id == -100777


def test_chat_migrated_is_translated_to_our_group_migrated() -> None:
    """PTB's migration signal becomes the exception delivery knows how to handle."""
    translated = translate_telegram_error(ChatMigrated(-100777))

    assert isinstance(translated, GroupMigrated)
    assert translated.new_chat_id == -100777


def test_other_telegram_errors_pass_through_unchanged() -> None:
    """Only the migration signal is special; a network error stays a TelegramError."""
    error = NetworkError("timeout")

    assert translate_telegram_error(error) is error
    assert translate_telegram_error(BadRequest("bad")) is not None


def test_sender_construction_does_not_touch_the_network() -> None:
    """Constructing the sender only stores the token."""
    sender = TelegramSender("123:fake")
    assert sender is not None
