"""Tests for the DM learner commands ``/dalej``, ``/koniec`` and ``/pomoc`` (LAG-1439)."""

from __future__ import annotations

import dataclasses
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from babciobot.bot import handlers
from babciobot.coach.messages import help_text, nothing_to_close, talk_closed
from babciobot.config import LearnerConfig
from babciobot.db import connect, init_db
from babciobot.db.learners import ensure_learner
from babciobot.materials import MaterialsRepository
from tests.unit.test_bot import PRIVATE, SUPERGROUP, make_context, make_update

NOW = "2026-12-11T09:00:00+00:00"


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


@pytest.mark.parametrize("command", ["koniec", "pomoc"])
@pytest.mark.asyncio
async def test_group_command_nudges_and_touches_no_talk(
    configured_config: Any, command: str
) -> None:
    """A group command gets the one-line nudge; no talk is closed."""
    _seed(configured_config)
    update = make_update(f"/{command}", chat_id=-1001234567890, chat_type=SUPERGROUP)
    await getattr(handlers, f"{command}_command")(update, make_context(configured_config))
    assert "priv" in update.effective_message.replies[0]
    assert _rows(configured_config, "SELECT closed_at FROM talks")[0]["closed_at"] is None
