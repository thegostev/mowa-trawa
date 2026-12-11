"""Ask Telegram whether the bot token works, for ``scripts/run_bot.py --check``.

Finding a token in ``.env`` proves nothing: a revoked token resolves fine and then makes
the launchd service crash-loop. ``getMe`` is the cheapest call that proves the token.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

from telegram import Bot
from telegram.error import InvalidToken

from babciobot.config import ConfigError
from babciobot.logmask import mask_secrets

GetMe = Callable[[str], Coroutine[Any, Any, str]]


class TokenRejected(ConfigError):
    """Telegram refused the bot token: it was revoked or mistyped."""


async def _telegram_get_me(token: str) -> str:
    """Call ``getMe`` with a one-shot Bot and return the bot's username."""
    async with Bot(token) as bot:
        me = await bot.get_me()
    return me.username or ""


def verify_token(token: str, *, env_var: str = "TELEGRAM_BOT_TOKEN", get_me: GetMe | None = None) -> str:
    """Return the bot username if Telegram accepts ``token``.

    Args:
        token: The resolved bot token.
        env_var: Name of the .env key, used in the fix-it hint.
        get_me: Injectable ``getMe`` call (tests); defaults to the real Bot API.

    Raises:
        TokenRejected: if Telegram rejects the token. The message is masked.
        telegram.error.NetworkError: if Telegram cannot be reached (says nothing about
            the token, so it is not reported as a bad one).
    """
    fetch = get_me if get_me is not None else _telegram_get_me
    try:
        return asyncio.run(fetch(token))
    except InvalidToken:
        raise TokenRejected(
            f"Telegram rejected the bot token {mask_secrets(token)} (revoked or mistyped). "
            f"Put the current BotFather token in place with: bin/set-secret {env_var} "
            "— then restart the service."
        ) from None


__all__ = ["TokenRejected", "verify_token"]
