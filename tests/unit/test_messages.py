"""Tests for babciobot.db.messages — the append-only log turns are read back from.

Turns are stored as Telegram-boundary rows (``direction`` in/out) and read back as
user/assistant messages in the order the coach needs them: oldest first.
"""

from __future__ import annotations

import pytest

from babciobot.db import connect, init_db, utc_now_iso
from babciobot.db.messages import recent_turns, record_message
from babciobot.materials import MaterialsRepository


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


def _talk(conn) -> tuple[int, int]:
    """Create one learner, material and open talk; return ``(talk_id, learner_id)``."""
    repo = MaterialsRepository(conn)
    with conn:
        cur = conn.execute(
            "INSERT INTO learners (slug, display_name, created_at, updated_at) "
            "VALUES ('ania', 'Ania', ?, ?)",
            (utc_now_iso(), utc_now_iso()),
        )
    learner_id = int(cur.lastrowid)
    material = repo.create(
        mode="flashcards",
        group_slug="ania-piotr",
        content_json="{}",
        answer_key_json=None,
        now_iso=utc_now_iso(),
    )
    talk = repo.open_talk(
        learner_id=learner_id, material_id=material.id, now_iso=utc_now_iso()
    )
    return talk.id, learner_id


def test_record_message_stores_one_row(conn):
    talk_id, learner_id = _talk(conn)

    row_id = record_message(
        conn,
        chat_id=111111,
        direction="in",
        text="Я idę do sklepu",
        talk_id=talk_id,
        learner_id=learner_id,
        now_iso="2026-12-10T09:00:00+00:00",
    )

    row = conn.execute("SELECT * FROM messages WHERE id = ?", (row_id,)).fetchone()
    assert row["direction"] == "in"
    assert row["text"] == "Я idę do sklepu"
    assert row["talk_id"] == talk_id
    assert row["learner_id"] == learner_id
    assert row["created_at"] == "2026-12-10T09:00:00+00:00"


def test_recent_turns_maps_directions_and_keeps_oldest_first(conn):
    talk_id, learner_id = _talk(conn)
    for direction, text in (("in", "pierwsza"), ("out", "odpowiedź"), ("in", "druga")):
        record_message(
            conn,
            chat_id=111111,
            direction=direction,
            text=text,
            talk_id=talk_id,
            learner_id=learner_id,
        )

    turns = recent_turns(conn, talk_id)

    assert [(turn.role, turn.text) for turn in turns] == [
        ("user", "pierwsza"),
        ("assistant", "odpowiedź"),
        ("user", "druga"),
    ]


def test_recent_turns_returns_only_the_newest_limit(conn):
    talk_id, learner_id = _talk(conn)
    for text in ("one", "two", "three", "four"):
        record_message(
            conn,
            chat_id=111111,
            direction="in",
            text=text,
            talk_id=talk_id,
            learner_id=learner_id,
        )

    turns = recent_turns(conn, talk_id, limit=2)

    assert [turn.text for turn in turns] == ["three", "four"]


def test_recent_turns_skips_empty_text(conn):
    talk_id, learner_id = _talk(conn)
    record_message(
        conn,
        chat_id=111111,
        direction="in",
        text=None,
        talk_id=talk_id,
        learner_id=learner_id,
    )
    assert recent_turns(conn, talk_id) == ()


def test_recent_turns_for_an_unknown_talk_is_empty(conn):
    assert recent_turns(conn, 999) == ()
