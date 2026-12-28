"""Tests for the hidden street-slang joke command (``/zart``, formerly ``/chuj``).

No network: the joke job is faked and the Telegram message is a fake.
"""

from __future__ import annotations

from typing import Any

import pytest

from babciobot.bot import handlers, zart
from babciobot.coach.messages import coach_failed
from babciobot.delivery.markdown import markdown_to_html
from tests.unit.test_bot import PRIVATE, FakeMessage, make_context, make_update

JOKE = zart.Joke(polish="Siema, co tam?", ukrainian="Привіт, як справи?")


def _expected_markdown(joke: zart.Joke) -> str:
    """The Markdown the handler renders for one joke."""
    return f"**{joke.polish}**\n\n{joke.ukrainian}"


@pytest.mark.asyncio
async def test_zart_command_replies_with_the_joke_as_html(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A DM ``/zart`` sends the Polish joke and its translation through the HTML path."""
    monkeypatch.setattr(handlers, "fetch_joke", lambda config: JOKE)
    update = make_update("/zart", chat_id=111111, chat_type=PRIVATE)

    await handlers.zart_command(update, make_context(configured_config))

    message = update.effective_message
    assert message.replies == [markdown_to_html(_expected_markdown(JOKE))]
    assert message.parse_modes == ["HTML"]


@pytest.mark.asyncio
async def test_zart_command_falls_back_to_plain_text_when_telegram_rejects_html(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A formatting bug must not cost the learner the joke."""
    from telegram.error import BadRequest

    class StrictMessage(FakeMessage):
        """Reject the first HTML attempt, then accept anything."""

        def __init__(self) -> None:
            super().__init__("/zart")
            self.failed = False

        async def reply_text(self, text: str, **kwargs: Any) -> None:
            if kwargs.get("parse_mode") and not self.failed:
                self.failed = True
                raise BadRequest("can't parse entities")
            await super().reply_text(text, **kwargs)

    monkeypatch.setattr(handlers, "fetch_joke", lambda config: JOKE)
    update = make_update("/zart", chat_id=111111, chat_type=PRIVATE)
    update.effective_message = StrictMessage()

    await handlers.zart_command(update, make_context(configured_config))

    assert update.effective_message.replies == [_expected_markdown(JOKE)]
    assert update.effective_message.parse_modes == [None]


@pytest.mark.asyncio
async def test_zart_command_sends_the_failure_line_when_the_model_fails(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed joke job gets the one-line apology, not silence."""
    monkeypatch.setattr(handlers, "fetch_joke", lambda config: None)
    update = make_update("/zart", chat_id=111111, chat_type=PRIVATE)

    await handlers.zart_command(update, make_context(configured_config))

    assert update.effective_message.replies == [coach_failed("uk")]
