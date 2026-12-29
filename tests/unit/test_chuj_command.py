"""Tests for the hidden street-slang joke command (``/zart``, formerly ``/chuj``).

No network: the joke job is faked and the Telegram message is a fake.
"""

from __future__ import annotations

import dataclasses
import threading
from typing import Any

import pytest
from telegram.ext import CommandHandler

from babciobot.bot import handlers, zart
from babciobot.bot.app import build_application
from babciobot.coach.messages import coach_failed, help_text
from babciobot.config import LearnerConfig
from babciobot.delivery.markdown import markdown_to_html
from tests.unit.test_bot import (
    PRIVATE,
    SUPERGROUP,
    FakeMessage,
    make_context,
    make_update,
)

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


@pytest.mark.asyncio
async def test_zart_command_failure_line_uses_the_learners_coach_language(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Polish-coach learner gets the failure line in Polish."""
    config = dataclasses.replace(
        configured_config,
        learners={
            **configured_config.learners,
            "ania": LearnerConfig(key="ania", display_name="Ania", coach_language="pl"),
        },
    )
    monkeypatch.setattr(handlers, "fetch_joke", lambda config: None)
    update = make_update("/zart", chat_id=111111, chat_type=PRIVATE)

    await handlers.zart_command(update, make_context(config))

    assert update.effective_message.replies == [coach_failed("pl")]


@pytest.mark.asyncio
async def test_zart_command_runs_the_job_off_the_event_loop(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sync LLM client must run in a worker thread, never on the event loop."""
    seen: list[threading.Thread] = []

    def fake_fetch(config: Any) -> zart.Joke:
        seen.append(threading.current_thread())
        return JOKE

    monkeypatch.setattr(handlers, "fetch_joke", fake_fetch)
    update = make_update("/zart", chat_id=111111, chat_type=PRIVATE)

    await handlers.zart_command(update, make_context(configured_config))

    assert len(seen) == 1
    assert seen[0] is not threading.main_thread()


@pytest.mark.asyncio
async def test_zart_command_in_the_group_nudges_to_the_dm_without_calling_the_model(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The group gets the one-line nudge; the joke job never runs there."""
    called = False

    def fake_fetch(config: Any) -> zart.Joke:
        nonlocal called
        called = True
        return JOKE

    monkeypatch.setattr(handlers, "fetch_joke", fake_fetch)
    update = make_update("/zart", chat_id=-1001234567890, chat_type=SUPERGROUP)

    await handlers.zart_command(update, make_context(configured_config))

    assert called is False
    assert update.effective_message.replies
    assert "priv" in update.effective_message.replies[0]


@pytest.mark.asyncio
async def test_zart_command_ignores_an_unknown_chat(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unconfigured chat is ignored silently and never reaches the model."""
    called = False

    def fake_fetch(config: Any) -> zart.Joke:
        nonlocal called
        called = True
        return JOKE

    monkeypatch.setattr(handlers, "fetch_joke", fake_fetch)
    update = make_update("/zart", chat_id=987654, chat_type=PRIVATE)

    await handlers.zart_command(update, make_context(configured_config))

    assert called is False
    assert update.effective_message.replies == []




def test_fetch_joke_closes_its_llm_client(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The handler's sync wrapper builds a client, calls the zart job, and closes it."""
    events: list[str] = []

    class FakeClient:
        def __init__(self, config: Any) -> None:
            events.append("open")

        def close(self) -> None:
            events.append("close")

    def fake_tell(client: Any) -> zart.Joke:
        events.append("tell")
        return JOKE

    monkeypatch.setattr(handlers, "LLMClient", FakeClient)
    monkeypatch.setattr(handlers.zart, "tell_joke", fake_tell)

    assert handlers.fetch_joke(configured_config) == JOKE
    assert events == ["open", "tell", "close"]


def test_application_registers_zart_and_help_text_hides_it(configured_config: Any) -> None:
    """The command is wired into the app but stays out of /pomoc."""
    app = build_application(configured_config, "123456:fake-token-for-tests")
    commands = {
        command
        for group in app.handlers.values()
        for handler in group
        if isinstance(handler, CommandHandler)
        for command in handler.commands
    }
    assert "zart" in commands
    for language in ("uk", "pl", "en", "ru"):
        assert "/zart" not in help_text(language).lower()
        assert "/chuj" not in help_text(language).lower()
