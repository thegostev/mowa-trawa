"""Mask Telegram bot tokens and check-service ping URLs in any text that may reach a log.

Two libraries print the token without asking: ``httpx`` logs every Bot API URL
(``/bot<token>/method``), and python-telegram-bot puts the whole token into its
``InvalidToken`` message. Masking the final formatted line covers both, plus tracebacks.
The bot id (before the colon) is public; the first four secret characters stay so an old
token can be told from a new one when reading a log.

A healthchecks.io ping URL is a secret too (LAG-1216): anyone holding it can silence the
dead-man alert, so a URL that reaches a log keeps its host and loses its UUID.
"""

from __future__ import annotations

import logging
import re

# A BotFather token: numeric bot id, a colon, then ~35 URL-safe characters.
TOKEN_PATTERN = re.compile(r"(?<!\d)(\d{6,}):([A-Za-z0-9_-]{4})[A-Za-z0-9_-]{26,}")

# A check-service ping URL: https://<host>/<uuid>[/fail], the UUID shortened to its first 8.
PING_URL_PATTERN = re.compile(
    r"(https?://[^\s]+/)([0-9a-fA-F]{8})[-0-9a-fA-F]{20,}(/fail)?"
)


def mask_secrets(text: str) -> str:
    """Return ``text`` with bot tokens and ping URLs shortened to their public part."""
    masked = TOKEN_PATTERN.sub(r"\1:\2…", text)
    return PING_URL_PATTERN.sub(r"\1\2…\3", masked)


class MaskingFormatter(logging.Formatter):
    """A Formatter whose output, traceback included, holds no token and no ping URL."""

    def format(self, record: logging.LogRecord) -> str:
        """Format as usual, then mask the whole line."""
        return mask_secrets(super().format(record))


__all__ = ["PING_URL_PATTERN", "TOKEN_PATTERN", "MaskingFormatter", "mask_secrets"]
