"""The real Telegram sender: a one-shot ``Bot``, no long-polling ``Application``.

Mode scripts are synchronous and one-shot, so each send creates a ``Bot``, initialises it
(this also validates the token), sends, and shuts it down in one event loop. ``ChatMigrated``
is translated into :class:`~babciobot.delivery.models.GroupMigrated` so delivery can record
the new id and fail with a readable message instead of a raw PTB traceback.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from telegram import Bot, InlineKeyboardMarkup, Message
from telegram.error import ChatMigrated, TelegramError

from babciobot.delivery.models import GroupMigrated, SentMessage


def translate_telegram_error(exc: TelegramError) -> TelegramError | GroupMigrated:
    """Translate PTB's ``ChatMigrated``; every other Telegram error stays as it is."""
    if isinstance(exc, ChatMigrated):
        return GroupMigrated(exc.new_chat_id)
    return exc


class TelegramSender:
    """Send through the Telegram Bot API from a one-shot synchronous process."""

    def __init__(self, token: str) -> None:
        """Store the BotFather token; no network happens until a send call."""
        self._token = token

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        parse_mode: str,
        reply_markup: InlineKeyboardMarkup | None,
    ) -> SentMessage:
        """Send an HTML text message and return the sent Telegram message."""
        return self._run(
            lambda bot: bot.send_message(
                chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup
            )
        )

    def send_photo(
        self,
        chat_id: int,
        photo: Path | bytes,
        *,
        caption: str,
        parse_mode: str,
        reply_markup: InlineKeyboardMarkup,
    ) -> SentMessage:
        """Send a photo with an HTML caption and return the sent Telegram message."""
        return self._run(
            lambda bot: bot.send_photo(
                chat_id,
                photo,
                caption=caption,
                parse_mode=parse_mode,
                reply_markup=reply_markup,
            )
        )

    def _run(self, action: Callable[[Bot], Awaitable[Message]]) -> Message:
        """Create, initialise, use and shut down one Bot inside one event loop."""

        async def _send() -> Message:
            bot = Bot(self._token)
            await bot.initialize()
            try:
                return await action(bot)
            finally:
                await bot.shutdown()

        try:
            return asyncio.run(_send())
        except TelegramError as exc:
            translated = translate_telegram_error(exc)
            if translated is exc:
                raise
            raise translated from exc
