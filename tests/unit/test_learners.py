"""Tests for babciobot.db.learners — the learners row every coaching talk needs.

The live database starts with no learners rows, while ``talks.learner_id`` is a NOT NULL
foreign key, so the Work button has to ensure the row before it can open a talk.
"""

from __future__ import annotations

import pytest

from babciobot.db import connect, init_db
from babciobot.db.learners import ensure_learner, get_learner


@pytest.fixture
def conn(tmp_path):
    """An open connection to a freshly initialised database."""
    db = tmp_path / "bot.db"
    init_db(db)
    connection = connect(db)
    try:
        yield connection
    finally:
        connection.close()


def test_ensure_learner_inserts_the_row_once(conn):
    first = ensure_learner(
        conn, slug="ania", display_name="Ania", now_iso="2026-12-10T09:00:00+00:00"
    )
    second = ensure_learner(
        conn, slug="ania", display_name="Ania", now_iso="2026-12-10T09:05:00+00:00"
    )

    assert second.id == first.id
    assert second.slug == "ania"
    assert conn.execute("SELECT COUNT(*) FROM learners").fetchone()[0] == 1


def test_ensure_learner_follows_a_renamed_display_name(conn):
    """Display names live in config; the row must not keep a stale one."""
    ensure_learner(conn, slug="ania", display_name="Ania", now_iso="2026-12-10T09:00:00+00:00")
    renamed = ensure_learner(
        conn, slug="ania", display_name="Anna", now_iso="2026-12-10T09:05:00+00:00"
    )

    assert renamed.display_name == "Anna"
    assert get_learner(conn, "ania") == renamed


def test_get_learner_returns_none_for_an_unknown_slug(conn):
    assert get_learner(conn, "piotr") is None
