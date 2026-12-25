"""Tests for babciobot.db.pending — the waiting DM in the runtime ``config`` table."""

from __future__ import annotations

from pathlib import Path

import pytest

from babciobot.db import connect, init_db
from babciobot.db.pending import PENDING_DM_KEY_PREFIX, PendingDm, save_pending_dm, take_pending_dm


@pytest.fixture
def conn(tmp_path: Path):
    """An open connection to a freshly initialised database."""
    connection = connect(init_db(tmp_path / "bot.db"))
    try:
        yield connection
    finally:
        connection.close()


def _rows(conn, slug: str):
    """Return the config rows under this learner's pending-DM key."""
    return conn.execute("SELECT key, value FROM config WHERE key = ?", (f"{PENDING_DM_KEY_PREFIX}{slug}",)).fetchall()


def test_take_pending_dm_is_none_when_nothing_is_waiting(conn):
    """A learner with no waiting DM has nothing to take."""
    assert take_pending_dm(conn, "ania") is None


def test_save_and_take_round_trip_the_learners_message(conn):
    """A saved message comes back with its learner and saved instant."""
    saved = save_pending_dm(conn, learner_slug="ania", text="Chcę ćwiczyć", now_iso="2026-12-24T09:30:00+00:00")
    assert saved == PendingDm("ania", "Chcę ćwiczyć", "2026-12-24T09:30:00+00:00")
    assert take_pending_dm(conn, "ania") == saved


def test_pending_dm_lives_in_the_runtime_config_table(conn):
    """The waiting DM is one row under the learner's namespaced config key."""
    save_pending_dm(conn, learner_slug="ania", text="Gdzie jest dworzec?")
    assert [(r["key"], r["value"]) for r in _rows(conn, "ania")] == [
        (f"{PENDING_DM_KEY_PREFIX}ania", "Gdzie jest dworzec?")
    ]


def test_take_removes_the_pending_dm_so_a_second_take_returns_none(conn):
    """A waiting DM is answered exactly once: taking it consumes the row."""
    save_pending_dm(conn, learner_slug="ania", text="Co znaczy 'właśnie'?")
    assert take_pending_dm(conn, "ania") is not None
    assert take_pending_dm(conn, "ania") is None
    assert _rows(conn, "ania") == []


def test_pending_dm_survives_a_restart(tmp_path: Path):
    """The waiting DM outlives the connection, so a button tap after a restart finds it."""
    db = init_db(tmp_path / "bot.db")
    first = connect(db)
    try:
        save_pending_dm(first, learner_slug="ania", text="Nie rozumiem tego zdania")
    finally:
        first.close()
    second = connect(db)
    try:
        taken = take_pending_dm(second, "ania")
    finally:
        second.close()
    assert taken is not None and taken.text == "Nie rozumiem tego zdania"


def test_saving_again_overwrites_the_waiting_message(conn):
    """A newer DM replaces the older waiting one, keeping one row per learner."""
    save_pending_dm(conn, learner_slug="ania", text="pierwsza")
    second = save_pending_dm(conn, learner_slug="ania", text="druga")
    assert len(_rows(conn, "ania")) == 1
    assert take_pending_dm(conn, "ania") == second


def test_learners_have_separate_pending_dms(conn):
    """Taking Ania's waiting DM leaves Piotr's untaken."""
    save_pending_dm(conn, learner_slug="ania", text="dla Ani")
    piotr = save_pending_dm(conn, learner_slug="piotr", text="dla Piotra")
    assert take_pending_dm(conn, "ania") is not None
    assert take_pending_dm(conn, "piotr") == piotr


def test_save_pending_dm_rejects_blank_text(conn):
    """A blank message is not something ask-on-return can answer."""
    with pytest.raises(ValueError, match="non-empty"):
        save_pending_dm(conn, learner_slug="ania", text="   \n ")
    assert take_pending_dm(conn, "ania") is None


def test_save_pending_dm_rejects_blank_learner_slug(conn):
    """A waiting DM must belong to a learner."""
    with pytest.raises(ValueError, match="non-empty"):
        save_pending_dm(conn, learner_slug="  ", text="hej")
    assert conn.execute("SELECT COUNT(*) FROM config").fetchone()[0] == 0
