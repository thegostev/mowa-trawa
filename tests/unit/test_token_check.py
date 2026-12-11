"""`run_bot.py --check` must ask Telegram, not only look for a token in .env."""

from __future__ import annotations

import pytest
from telegram.error import InvalidToken, NetworkError

from babciobot.bot.token_check import TokenRejected, verify_token
from babciobot.config import ConfigError

TOKEN = "8758882471:AAESzfC3DjN7zrr3b0ERFUjOMcLBhyBGVSU"


async def _accepts(token: str) -> str:
    return "babciobot"


async def _rejects(token: str) -> str:
    raise InvalidToken(f"The token `{token}` was rejected by the server.")


async def _offline(token: str) -> str:
    raise NetworkError("connection refused")


def test_valid_token_returns_the_bot_username() -> None:
    assert verify_token(TOKEN, get_me=_accepts) == "babciobot"


def test_rejected_token_raises_a_config_error_that_names_the_fix() -> None:
    """A revoked token is a config problem with one fix; the message says which."""
    with pytest.raises(TokenRejected) as info:
        verify_token(TOKEN, env_var="TELEGRAM_BOT_TOKEN", get_me=_rejects)
    message = str(info.value)
    assert isinstance(info.value, ConfigError)
    assert "bin/set-secret TELEGRAM_BOT_TOKEN" in message
    assert "8758882471:AAES…" in message
    assert "zfC3DjN7" not in message


def test_network_failure_is_not_reported_as_a_bad_token() -> None:
    """No network says nothing about the token; let the caller see a network error."""
    with pytest.raises(NetworkError):
        verify_token(TOKEN, get_me=_offline)
