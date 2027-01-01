"""Tests for the DM learner commands ``/dalej``, ``/koniec`` and ``/pomoc`` (LAG-1439)."""

from __future__ import annotations

import dataclasses
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from telegram.ext import CommandHandler

from babciobot.bot import coaching, handlers
from babciobot.bot.app import build_application
from babciobot.coach.messages import (
    help_text,
    no_open_talk,
    nothing_to_close,
    talk_closed,
)
from babciobot.config import LearnerConfig
from babciobot.db import connect, init_db
from babciobot.db.learners import ensure_learner
from babciobot.materials import MaterialsRepository
from tests.unit.test_bot import PRIVATE, SUPERGROUP, make_context, make_update

NOW = "2026-12-11T09:00:00+00:00"
ANSWER = "Наступна картка: Вона любить спорт."


class StubMode:
    """A mode whose ``on_reply`` records the forwarded command and answers without the LLM."""

    def __init__(self) -> None:
        """Start with an empty call log."""
        self.seen: list[tuple[int, int, str]] = []

    def on_reply(self, talk: Any, material: Any, text: str) -> str | None:
        """Record the command and answer it."""
        self.seen.append((talk.id, material.id, text))
        return ANSWER

    def coach_brief(self, material: Any) -> str:
        """No material brief for the command test."""
        return ""


def _seed(
    config: Any, *, material: bool = True, talk: bool = True,
    closed: bool = False, last_active_at: str | None = None,
) -> tuple[int | None, int | None]:
    """Seed learner Ania with an optional material and talk; return their ids."""
    init_db(config.storage.db_path)
    when = last_active_at or datetime.now(tz=UTC).isoformat()
    conn = connect(config.storage.db_path)
    try:
        learner = ensure_learner(conn, slug="ania", display_name="Ania", now_iso=NOW)
        repo = MaterialsRepository(conn)
        material_id = repo.create(mode="stub", group_slug="g", content_json="{}", now_iso=NOW).id if material else None
        talk_id = None
        if talk:
            opened = (repo.open_talk(learner_id=learner.id, material_id=material_id, now_iso=when)
                      if material_id is not None else repo.open_free_talk(learner_id=learner.id, now_iso=when))
            talk_id = opened.id
            if closed:
                repo.close_talk(talk_id, now_iso=NOW)
        return material_id, talk_id
    finally:
        conn.close()


def _rows(config: Any, sql: str) -> list[sqlite3.Row]:
    """Run one read-only query on the temp database."""
    conn = connect(config.storage.db_path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _polish_config(config: Any) -> Any:
    """Return the config with Ania's coach language set to Polish."""
    learner = LearnerConfig(key="ania", display_name="Ania", coach_language="pl")
    return dataclasses.replace(config, learners={**config.learners, "ania": learner})


@pytest.mark.asyncio
async def test_pomoc_replies_with_the_help_text(configured_config: Any) -> None:
    """A DM ``/pomoc`` sends the help text in the coach language."""
    update = make_update("/pomoc", chat_id=111111, chat_type=PRIVATE)
    await handlers.pomoc_command(update, make_context(configured_config))
    assert update.effective_message.replies == [help_text("uk")]
    update = make_update("/pomoc", chat_id=111111, chat_type=PRIVATE)
    await handlers.pomoc_command(update, make_context(_polish_config(configured_config)))
    assert update.effective_message.replies == [help_text("pl")]


@pytest.mark.asyncio
async def test_koniec_closes_the_open_talk_now(configured_config: Any) -> None:
    """A DM ``/koniec`` closes the open talk even when the idle mark has passed."""
    stale = (datetime.now(tz=UTC) - timedelta(hours=2)).isoformat()
    _, talk_id = _seed(configured_config, last_active_at=stale)
    update = make_update("/koniec", chat_id=111111, chat_type=PRIVATE)
    await handlers.koniec_command(update, make_context(configured_config))
    conn = connect(configured_config.storage.db_path)
    try:
        row = conn.execute("SELECT id, closed_at FROM talks").fetchone()
    finally:
        conn.close()
    assert row is not None and row["id"] == talk_id and row["closed_at"] is not None
    assert update.effective_message.replies == [talk_closed("uk")]


@pytest.mark.asyncio
async def test_koniec_with_no_open_talk_says_nothing_to_close(configured_config: Any) -> None:
    """With no open talk the learner gets ``nothing_to_close`` and the row is unchanged."""
    _seed(configured_config, closed=True)
    before = _rows(configured_config, "SELECT closed_at FROM talks")[0]["closed_at"]
    update = make_update("/koniec", chat_id=111111, chat_type=PRIVATE)
    await handlers.koniec_command(update, make_context(_polish_config(configured_config)))
    assert _rows(configured_config, "SELECT closed_at FROM talks")[0]["closed_at"] == before
    assert update.effective_message.replies == [nothing_to_close("pl")]


@pytest.mark.asyncio
async def test_koniec_runs_the_sync_close_off_the_event_loop(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sync close helper runs in a worker thread, never on the event loop."""
    seen: list[int] = []

    def fake_close(config: Any, learner: Any) -> bool:
        seen.append(threading.get_ident())
        return True

    monkeypatch.setattr(handlers, "close_open_talk", fake_close)
    update = make_update("/koniec", chat_id=111111, chat_type=PRIVATE)
    await handlers.koniec_command(update, make_context(configured_config))
    assert len(seen) == 1 and seen[0] != threading.get_ident()
    assert update.effective_message.replies == [talk_closed("uk")]


@pytest.mark.parametrize("command", ["dalej", "koniec", "pomoc"])
@pytest.mark.asyncio
async def test_group_command_nudges_and_touches_no_talk(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    """A group command gets the one-line nudge; no talk is closed or forwarded."""
    _seed(configured_config)
    monkeypatch.setattr(
        handlers, "handle_dm", lambda *a, **k: pytest.fail("must not forward in the group")
    )
    update = make_update(f"/{command}", chat_id=-1001234567890, chat_type=SUPERGROUP)
    await getattr(handlers, f"{command}_command")(update, make_context(configured_config))
    assert "priv" in update.effective_message.replies[0]
    assert _rows(configured_config, "SELECT closed_at FROM talks")[0]["closed_at"] is None


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param({"material": False, "talk": False}, id="no-talk"),
        pytest.param({"closed": True}, id="closed-material-talk"),
        pytest.param({"material": False}, id="free-talk"),
    ],
)
@pytest.mark.asyncio
async def test_dalej_with_no_open_material_talk_gets_the_work_button_line(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch, setup: dict[str, bool]
) -> None:
    """No open material talk means the Work-button line, never an LLM turn or pending DM."""
    _seed(configured_config, **setup)
    monkeypatch.setattr(
        handlers, "handle_dm", lambda *a, **k: pytest.fail("must not forward without a talk")
    )
    update = make_update("/dalej", chat_id=111111, chat_type=PRIVATE)
    await handlers.dalej_command(update, make_context(configured_config))
    assert update.effective_message.replies == [no_open_talk("uk")]
    assert _rows(configured_config, "SELECT direction FROM messages") == []


@pytest.mark.asyncio
async def test_dalej_lazily_closes_an_idle_talk_and_gets_the_work_button_line(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An idle talk is closed on ``/dalej`` instead of answering in a stale talk."""
    stale = (datetime.now(tz=UTC) - timedelta(hours=2)).isoformat()
    _seed(configured_config, last_active_at=stale)
    monkeypatch.setattr(
        handlers, "handle_dm", lambda *a, **k: pytest.fail("must not forward in an idle talk")
    )
    update = make_update("/dalej", chat_id=111111, chat_type=PRIVATE)
    await handlers.dalej_command(update, make_context(configured_config))
    assert _rows(configured_config, "SELECT closed_at FROM talks")[0]["closed_at"] is not None
    assert update.effective_message.replies == [no_open_talk("uk")]


@pytest.mark.asyncio
async def test_dalej_forwards_off_the_event_loop(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sync ``handle_dm`` runs in a worker thread, never on the event loop."""
    _seed(configured_config)
    seen: list[int] = []

    def fake_handle_dm(config: Any, learner: Any, chat_id: int, text: str) -> Any:
        seen.append(threading.get_ident())
        return coaching.CoachAnswer(ANSWER, talk_id=1, message_row_id=None)

    monkeypatch.setattr(handlers, "handle_dm", fake_handle_dm)
    update = make_update("/dalej", chat_id=111111, chat_type=PRIVATE)
    await handlers.dalej_command(update, make_context(configured_config))
    assert len(seen) == 1 and seen[0] != threading.get_ident()
    assert update.effective_message.replies == [ANSWER]


def test_application_registers_the_three_learner_commands(configured_config: Any) -> None:
    """``/dalej``, ``/koniec`` and ``/pomoc`` are wired into the application."""
    app = build_application(configured_config, "123456:fake-token-for-tests")
    commands = {
        c for g in app.handlers.values() for h in g if isinstance(h, CommandHandler)
        for c in h.commands
    }
    assert {"dalej", "koniec", "pomoc"} <= commands


@pytest.mark.asyncio
async def test_dalej_forwards_the_command_to_the_open_talks_mode(
    configured_config: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``/dalej`` reaches the open talk's mode through ``handle_dm`` and stores the turn."""
    material_id, talk_id = _seed(configured_config)
    mode = StubMode()
    monkeypatch.setattr(coaching, "mode_for", lambda name: mode)
    update = make_update("/dalej", chat_id=111111, chat_type=PRIVATE)
    await handlers.dalej_command(update, make_context(configured_config))
    assert mode.seen == [(talk_id, material_id, "/dalej")]
    assert update.effective_message.replies == [ANSWER]
    assert update.effective_message.parse_modes == ["HTML"]
    rows = _rows(configured_config, "SELECT direction, text FROM messages ORDER BY id")
    assert [(r["direction"], r["text"]) for r in rows] == [("in", "/dalej"), ("out", ANSWER)]
