"""Tests for opening a coaching talk from one Work button tap (LAG-1169).

The tap arrives as ``/start m<material_id>`` in the learner's DM. Opening must ensure the
learner row, reuse the newest talk for that learner/material pair with its history, and
leave the learner with at most one open talk (ADR 0003).
"""

from __future__ import annotations

import pytest

from babciobot.db import connect, init_db, utc_now_iso
from babciobot.materials import MaterialsRepository
from babciobot.materials.opening import open_free_talk, open_material_talk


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


def _material(conn) -> int:
    """Store one posted-looking material and return its id."""
    material = MaterialsRepository(conn).create(
        mode="flashcards",
        group_slug="ania-piotr",
        content_json="{}",
        answer_key_json=None,
        now_iso=utc_now_iso(),
    )
    return material.id


def _open(conn, material_id: int, *, when: str = "2026-12-10T09:00:00+00:00"):
    """Tap the Work button on one material as Ania."""
    return open_material_talk(
        conn,
        learner_slug="ania",
        learner_display_name="Ania",
        material_id=material_id,
        now_iso=when,
    )


def test_a_tap_opens_a_talk_and_creates_the_learner_row(conn):
    material_id = _material(conn)

    opened = _open(conn, material_id)

    assert opened is not None
    assert opened.material.id == material_id
    assert opened.talk.material_id == material_id
    assert opened.talk.closed_at is None
    learner = conn.execute("SELECT slug FROM learners").fetchone()
    assert learner["slug"] == "ania"


def test_the_same_button_twice_reopens_the_same_talk(conn):
    material_id = _material(conn)
    first = _open(conn, material_id)

    second = _open(conn, material_id, when="2026-12-10T09:30:00+00:00")

    assert second is not None and first is not None
    assert second.talk.id == first.talk.id
    assert second.talk.started_at == first.talk.started_at
    assert second.talk.last_active_at == "2026-12-10T09:30:00+00:00"


def test_another_materials_button_closes_the_current_talk(conn):
    first = _open(conn, _material(conn))
    second = _open(conn, _material(conn), when="2026-12-10T10:00:00+00:00")

    assert first is not None and second is not None
    assert second.talk.id != first.talk.id
    assert conn.execute(
        "SELECT closed_at FROM talks WHERE id = ?", (first.talk.id,)
    ).fetchone()["closed_at"] == "2026-12-10T10:00:00+00:00"


def test_an_old_material_reopens_with_its_history(conn):
    old_material = _material(conn)
    opened = _open(conn, old_material)
    assert opened is not None
    repo = MaterialsRepository(conn)
    repo.close_talk(opened.talk.id, now_iso="2026-12-10T09:10:00+00:00")
    current = _open(conn, _material(conn), when="2026-12-10T10:00:00+00:00")
    assert current is not None

    reopened = _open(conn, old_material, when="2026-12-10T11:00:00+00:00")

    assert reopened is not None
    assert reopened.talk.id == opened.talk.id
    assert reopened.talk.closed_at is None
    assert repo.get_talk(current.talk.id).closed_at == "2026-12-10T11:00:00+00:00"


def test_an_unknown_material_opens_nothing(conn):
    assert _open(conn, 999) is None
    assert conn.execute("SELECT COUNT(*) FROM learners").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM talks").fetchone()[0] == 0


def _free(conn, *, when: str = "2026-12-10T09:00:00+00:00"):
    """Open the free chat as Ania (``/start f``)."""
    return open_free_talk(
        conn,
        learner_slug="ania",
        learner_display_name="Ania",
        now_iso=when,
    )


def test_free_start_opens_a_talk_without_material_and_creates_the_learner_row(conn):
    opened = _free(conn)

    assert opened.talk.material_id is None
    assert opened.talk.closed_at is None
    assert opened.learner.slug == "ania"
    assert conn.execute("SELECT slug FROM learners").fetchone()["slug"] == "ania"


def test_free_start_again_reopens_the_same_free_talk(conn):
    first = _free(conn)

    second = _free(conn, when="2026-12-10T09:30:00+00:00")

    assert second.talk.id == first.talk.id
    assert second.talk.started_at == first.talk.started_at
    assert second.talk.last_active_at == "2026-12-10T09:30:00+00:00"


def test_free_start_closes_the_open_material_talk(conn):
    material_opened = _open(conn, _material(conn))

    opened = _free(conn, when="2026-12-10T10:00:00+00:00")

    assert opened.talk.material_id is None
    assert conn.execute(
        "SELECT closed_at FROM talks WHERE id = ?", (material_opened.talk.id,)
    ).fetchone()["closed_at"] == "2026-12-10T10:00:00+00:00"
