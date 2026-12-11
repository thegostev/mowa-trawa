"""Mask Telegram bot tokens in any text that may reach a log file.

Two libraries print the token without asking: ``httpx`` logs every Bot API URL
(``/bot<token>/method``), and python-telegram-bot puts the whole token into its
``InvalidToken`` message. Masking the final formatted line covers both, plus tracebacks.
The bot id (before the colon) is public; the first four secret characters stay so an old
token can be told from a new one when reading a log.
"""

from __future__ import annotations

import logging
import re

# A BotFather token: numeric bot id, a colon, then ~35 URL-safe characters.
TOKEN_PATTERN = re.compile(r"(?<!\d)(\d{6,}):([A-Za-z0-9_-]{4})[A-Za-z0-9_-]{26,}")


def mask_secrets(text: str) -> str:
    """Return ``text`` with every bot token shortened to ``<id>:<first 4>…``."""
    return TOKEN_PATTERN.sub(r"\1:\2…", text)


class MaskingFormatter(logging.Formatter):
    """A Formatter whose output, traceback included, never holds a bot token."""

    def format(self, record: logging.LogRecord) -> str:
        """Format as usual, then mask the whole line."""
        return mask_secrets(super().format(record))


__all__ = ["TOKEN_PATTERN", "MaskingFormatter", "mask_secrets"]
