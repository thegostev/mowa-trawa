"""Tests for the materials repository: training material and coaching talk CRUD.

The database is a real temp SQLite file created by ``init_db`` so the foreign keys and
partial unique index are exercised, not mocked. No network, no Telegram, no LLM.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from babciobot.db import connect, init_db, utc_now_iso
from babciobot.materials import Material, MaterialsRepository, MaterialStatus, Talk


def _new_learner(conn: sqlite3.Connection, slug: str = "ania") -> int:
    now = utc_now_iso()
    cur = conn.execute(
        "INSERT INTO learners (slug, display_name, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (slug, slug.title(), now, now),
    )
    return int(cur.lastrowid)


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


@pytest.fixture
def repo(conn):
    return MaterialsRepository(conn)


@pytest.fixture
def learner_id(conn):
    with conn:
        return _new_learner(conn)


# --- training material -------------------------------------------------------------


def test_create_returns_a_stored_material(repo):
    material = repo.create(
        mode="flashcards",
        group_slug="ania-piotr",
        content_json='{"cards": []}',
        answer_key_json=None,
        now_iso=utc_now_iso(),
    )
    assert isinstance(material, Material)
    assert material.id > 0
    assert material.mode == "flashcards"
    assert material.content_json == '{"cards": []}'
    assert material.answer_key_json is None
    assert material.status is MaterialStatus.CREATED
    assert material.group_message_id is None
    assert material.posted_at is None
    assert material.created_at


def test_create_stores_the_group_key(repo):
    """Every material belongs to one group; the slug is the stable key (LAG-1201)."""
    material = repo.create(
        mode="flashcards",
        group_slug="ania-piotr",
        content_json="{}",
        now_iso=utc_now_iso(),
    )
    assert material.group_slug == "ania-piotr"
    assert repo.get(material.id).group_slug == "ania-piotr"


def test_create_rejects_an_empty_group_key(repo):
    """A material with no group could never be routed; refuse it at the edge."""
    with pytest.raises(ValueError, match="group_slug"):
        repo.create(
            mode="flashcards",
            group_slug="  ",
            content_json="{}",
            now_iso=utc_now_iso(),
        )


def test_get_returns_none_for_unknown_id(repo):
    assert repo.get(999) is None


def test_get_round_trips_the_material(repo):
    created = repo.create(
        mode="picture",
        group_slug="ania-piotr",
        content_json='{"scene": "rynek"}',
        answer_key_json='{"answer": "rynek"}',
        now_iso="2026-12-10T08:00:00+00:00",
    )
    assert repo.get(created.id) == created


def test_mark_posted_stamps_the_group_message_and_time(repo):
    material = repo.create(
        mode="flashcards", group_slug="ania-piotr", content_json="{}", answer_key_json=None, now_iso=utc_now_iso()
    )
    posted_at = "2026-12-10T08:05:00+00:00"
    assert repo.mark_posted(material.id, group_message_id=4242, now_iso=posted_at) is True

    stored = repo.get(material.id)
    assert stored is not None
    assert stored.status is MaterialStatus.POSTED
    assert stored.group_message_id == 4242
    assert stored.posted_at == posted_at


def test_mark_posted_is_not_repeatable(repo):
    material = repo.create(
        mode="flashcards", group_slug="ania-piotr", content_json="{}", answer_key_json=None, now_iso=utc_now_iso()
    )
    assert repo.mark_posted(material.id, group_message_id=1, now_iso=utc_now_iso()) is True
    assert repo.mark_posted(material.id, group_message_id=2, now_iso=utc_now_iso()) is False
    stored = repo.get(material.id)
    assert stored is not None and stored.group_message_id == 1


def test_set_message_ids_adds_the_list_to_content_json(repo):
    """A multi-message material keeps every message id beside its text (LAG-1214)."""
    material = repo.create(
        mode="flashcards",
        group_slug="ania-piotr",
        content_json='{"text": "x"}',
        answer_key_json=None,
        now_iso=utc_now_iso(),
    )

    repo.set_message_ids(material.id, message_ids=(101, 102, 103))

    stored = repo.get(material.id)
    assert stored is not None
    assert json.loads(stored.content_json) == {"text": "x", "message_ids": [101, 102, 103]}


def test_set_message_ids_rejects_an_unknown_material(repo):
    """Writing ids for a row that does not exist is a caller bug, not a silent no-op."""
    with pytest.raises(KeyError):
        repo.set_message_ids(999, message_ids=(1,))


def test_latest_posted_skips_created_and_failed_materials(repo):
    created = repo.create(
        mode="flashcards",
        group_slug="ania-piotr",
        content_json="{}",
        answer_key_json=None,
        now_iso="2026-12-10T08:00:00+00:00",
    )
    posted = repo.create(
        mode="picture",
        group_slug="ania-piotr",
        content_json="{}",
        answer_key_json=None,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    repo.mark_posted(posted.id, group_message_id=1, now_iso="2026-12-10T09:05:00+00:00")
    repo.mark_failed(created.id)

    assert repo.latest_posted() == repo.get(posted.id)
    assert repo.latest_posted().posted_at == "2026-12-10T09:05:00+00:00"


def test_latest_posted_returns_none_when_nothing_was_posted(repo):
    repo.create(
        mode="flashcards", group_slug="ania-piotr", content_json="{}", answer_key_json=None, now_iso=utc_now_iso()
    )
    assert repo.latest_posted() is None


def test_count_posted_since_counts_only_posted_materials_in_the_window(repo):
    old = repo.create(
        mode="flashcards",
        group_slug="ania-piotr",
        content_json="{}",
        answer_key_json=None,
        now_iso="2026-12-01T08:00:00+00:00",
    )
    repo.mark_posted(old.id, group_message_id=1, now_iso="2026-12-01T08:05:00+00:00")
    recent = repo.create(
        mode="picture",
        group_slug="ania-piotr",
        content_json="{}",
        answer_key_json=None,
        now_iso="2026-12-09T08:00:00+00:00",
    )
    repo.mark_posted(recent.id, group_message_id=2, now_iso="2026-12-09T08:05:00+00:00")
    never_posted = repo.create(
        mode="picture",
        group_slug="ania-piotr",
        content_json="{}",
        answer_key_json=None,
        now_iso="2026-12-09T09:00:00+00:00",
    )
    repo.mark_failed(never_posted.id)

    assert repo.count_posted_since("2026-12-03T00:00:00+00:00") == 1
    assert repo.count_posted_since("2026-11-01T00:00:00+00:00") == 2


def test_mark_failed_keeps_the_material_out_of_the_posted_state(repo):
    material = repo.create(
        mode="flashcards", group_slug="ania-piotr", content_json="{}", answer_key_json=None, now_iso=utc_now_iso()
    )
    assert repo.mark_failed(material.id) is True
    stored = repo.get(material.id)
    assert stored is not None and stored.status is MaterialStatus.FAILED
    assert repo.mark_failed(material.id) is False


# --- coaching talk -----------------------------------------------------------------


def _material(repo: MaterialsRepository) -> Material:
    return repo.create(
        mode="flashcards", group_slug="ania-piotr", content_json="{}", answer_key_json=None, now_iso=utc_now_iso()
    )


def test_open_talk_creates_an_active_talk(repo, learner_id):
    material = _material(repo)
    talk = repo.open_talk(learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T09:00:00+00:00")
    assert isinstance(talk, Talk)
    assert talk.id > 0
    assert talk.learner_id == learner_id
    assert talk.material_id == material.id
    assert talk.started_at == "2026-12-10T09:00:00+00:00"
    assert talk.last_active_at == talk.started_at
    assert talk.closed_at is None
    assert not talk.is_closed


def test_open_talk_reuses_the_active_talk_for_the_same_material(repo, learner_id):
    material = _material(repo)
    first = repo.open_talk(learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T09:00:00+00:00")
    second = repo.open_talk(learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T09:30:00+00:00")
    assert second.id == first.id
    assert second.started_at == first.started_at
    assert second.last_active_at == "2026-12-10T09:30:00+00:00"


def test_open_talk_for_a_different_material_is_a_different_talk(repo, learner_id):
    first = repo.open_talk(learner_id=learner_id, material_id=_material(repo).id, now_iso=utc_now_iso())
    second = repo.open_talk(learner_id=learner_id, material_id=_material(repo).id, now_iso=utc_now_iso())
    assert first.id != second.id


def test_open_talk_requires_an_existing_learner_and_material(repo, learner_id):
    material = _material(repo)
    with pytest.raises(sqlite3.IntegrityError):
        repo.open_talk(learner_id=999, material_id=material.id, now_iso=utc_now_iso())
    with pytest.raises(sqlite3.IntegrityError):
        repo.open_talk(learner_id=learner_id, material_id=999, now_iso=utc_now_iso())


def test_get_talk_returns_none_for_unknown_id(repo):
    assert repo.get_talk(999) is None


def test_find_talk_returns_the_newest_talk_for_the_pair(repo, learner_id):
    material = _material(repo)
    talk = repo.open_talk(learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T09:00:00+00:00")
    repo.close_talk(talk.id, now_iso="2026-12-10T10:00:00+00:00")
    reopened = repo.open_talk(learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T11:00:00+00:00")

    found = repo.find_talk(learner_id=learner_id, material_id=material.id)
    assert found == reopened
    assert reopened.id == talk.id


def test_find_talk_returns_none_when_the_learner_never_opened_it(repo, learner_id):
    assert repo.find_talk(learner_id=learner_id, material_id=_material(repo).id) is None


def test_open_talk_for_returns_the_latest_open_talk(repo, learner_id):
    repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    latest = repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:30:00+00:00",
    )

    found = repo.open_talk_for(learner_id)
    assert found is not None and found.id == latest.id


def test_open_talk_for_ignores_closed_talks(repo, learner_id):
    talk = repo.open_talk(
        learner_id=learner_id, material_id=_material(repo).id, now_iso=utc_now_iso()
    )
    repo.close_talk(talk.id, now_iso=utc_now_iso())

    assert repo.open_talk_for(learner_id) is None


def test_touch_talk_bumps_last_active(repo, learner_id):
    talk = repo.open_talk(learner_id=learner_id, material_id=_material(repo).id, now_iso="2026-12-10T09:00:00+00:00")
    assert repo.touch_talk(talk.id, now_iso="2026-12-10T09:45:00+00:00") is True
    stored = repo.get_talk(talk.id)
    assert stored is not None and stored.last_active_at == "2026-12-10T09:45:00+00:00"


def test_touch_talk_ignores_unknown_or_closed_talks(repo, learner_id):
    assert repo.touch_talk(999, now_iso=utc_now_iso()) is False

    talk = repo.open_talk(learner_id=learner_id, material_id=_material(repo).id, now_iso=utc_now_iso())
    repo.close_talk(talk.id, now_iso=utc_now_iso())
    assert repo.touch_talk(talk.id, now_iso=utc_now_iso()) is False


def test_close_talk_then_open_again_reopens_the_same_talk(repo, learner_id):
    """The Work button on an old material brings its full history back (ADR 0003)."""
    material = _material(repo)
    first = repo.open_talk(learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T09:00:00+00:00")
    assert repo.close_talk(first.id, now_iso="2026-12-10T10:00:00+00:00") is True
    assert repo.close_talk(first.id, now_iso="2026-12-10T10:05:00+00:00") is False

    reopened = repo.open_talk(learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T11:00:00+00:00")
    assert reopened.id == first.id
    assert reopened.closed_at is None
    assert reopened.started_at == first.started_at
    assert reopened.last_active_at == "2026-12-10T11:00:00+00:00"


def test_open_talk_closes_the_learners_other_open_talk(repo, learner_id):
    """At most one open talk per learner: another material's button closes the current one."""
    first_material = _material(repo)
    second_material = _material(repo)
    first = repo.open_talk(learner_id=learner_id, material_id=first_material.id, now_iso="2026-12-10T09:00:00+00:00")
    second = repo.open_talk(learner_id=learner_id, material_id=second_material.id, now_iso="2026-12-10T09:30:00+00:00")

    assert second.id != first.id
    still_open = repo.get_talk(first.id)
    assert still_open is not None and still_open.closed_at == "2026-12-10T09:30:00+00:00"
    assert second.closed_at is None


def test_reopening_an_old_material_closes_the_current_talk(repo, learner_id):
    """Tapping an old material's Work button moves the one open talk, history included."""
    old_material = _material(repo)
    new_material = _material(repo)
    old = repo.open_talk(learner_id=learner_id, material_id=old_material.id, now_iso="2026-12-10T09:00:00+00:00")
    repo.close_talk(old.id, now_iso="2026-12-10T09:10:00+00:00")
    current = repo.open_talk(learner_id=learner_id, material_id=new_material.id, now_iso="2026-12-10T10:00:00+00:00")

    reopened = repo.open_talk(learner_id=learner_id, material_id=old_material.id, now_iso="2026-12-10T11:00:00+00:00")

    assert reopened.id == old.id and reopened.closed_at is None
    assert repo.get_talk(current.id).closed_at == "2026-12-10T11:00:00+00:00"


def test_reopen_talk_clears_closed_at_and_bumps_last_active(repo, learner_id):
    """Reopening by id brings a closed talk back with a fresh activity time."""
    talk = repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    repo.close_talk(talk.id, now_iso="2026-12-10T10:00:00+00:00")

    assert (
        repo.reopen_talk(
            talk.id, learner_id=learner_id, now_iso="2026-12-10T11:00:00+00:00"
        )
        is True
    )

    reopened = repo.get_talk(talk.id)
    assert reopened is not None
    assert reopened.closed_at is None
    assert reopened.started_at == talk.started_at
    assert reopened.last_active_at == "2026-12-10T11:00:00+00:00"


def test_reopen_talk_closes_the_learners_other_open_talk(repo, learner_id):
    """Reopening by id keeps ADR 0003's one-open-talk invariant without open_talk."""
    old_material = _material(repo)
    new_material = _material(repo)
    old = repo.open_talk(
        learner_id=learner_id,
        material_id=old_material.id,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    repo.close_talk(old.id, now_iso="2026-12-10T09:10:00+00:00")
    current = repo.open_talk(
        learner_id=learner_id,
        material_id=new_material.id,
        now_iso="2026-12-10T10:00:00+00:00",
    )

    assert (
        repo.reopen_talk(
            old.id, learner_id=learner_id, now_iso="2026-12-10T11:00:00+00:00"
        )
        is True
    )

    reopened = repo.get_talk(old.id)
    assert reopened is not None and reopened.closed_at is None
    assert reopened.last_active_at == "2026-12-10T11:00:00+00:00"
    closed = repo.get_talk(current.id)
    assert closed is not None and closed.closed_at == "2026-12-10T11:00:00+00:00"


def test_reopen_talk_closes_the_learners_open_free_talk(repo, learner_id):
    """A free chat is also a talk: reopening a material talk closes it too."""
    talk = repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    repo.close_talk(talk.id, now_iso="2026-12-10T09:10:00+00:00")
    free = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T10:00:00+00:00")

    assert (
        repo.reopen_talk(
            talk.id, learner_id=learner_id, now_iso="2026-12-10T11:00:00+00:00"
        )
        is True
    )

    closed = repo.get_talk(free.id)
    assert closed is not None and closed.closed_at == "2026-12-10T11:00:00+00:00"


def test_reopen_talk_on_an_open_talk_just_bumps_last_active(repo, learner_id):
    talk = repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:00:00+00:00",
    )

    assert (
        repo.reopen_talk(
            talk.id, learner_id=learner_id, now_iso="2026-12-10T09:30:00+00:00"
        )
        is True
    )

    reopened = repo.get_talk(talk.id)
    assert reopened is not None and reopened.closed_at is None
    assert reopened.last_active_at == "2026-12-10T09:30:00+00:00"


def test_reopen_talk_rejects_another_learners_talk(repo, conn, learner_id):
    """A talk belongs to one learner; reopening someone else's changes nothing."""
    with conn:
        other_id = _new_learner(conn, slug="piotr")
    talk = repo.open_talk(
        learner_id=other_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    repo.close_talk(talk.id, now_iso="2026-12-10T10:00:00+00:00")
    mine = repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T10:30:00+00:00",
    )

    assert (
        repo.reopen_talk(
            talk.id, learner_id=learner_id, now_iso="2026-12-10T11:00:00+00:00"
        )
        is False
    )

    untouched = repo.get_talk(talk.id)
    assert untouched is not None and untouched.closed_at == "2026-12-10T10:00:00+00:00"
    still_open = repo.get_talk(mine.id)
    assert still_open is not None and still_open.closed_at is None


def test_reopen_talk_returns_false_for_an_unknown_talk(repo, learner_id):
    current = repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:00:00+00:00",
    )

    assert (
        repo.reopen_talk(
            999, learner_id=learner_id, now_iso="2026-12-10T11:00:00+00:00"
        )
        is False
    )

    still_open = repo.get_talk(current.id)
    assert still_open is not None and still_open.closed_at is None


def test_deleting_the_material_removes_its_talk_by_fk(repo, conn, learner_id):
    """A talk whose material vanished is already gone, so reopen cannot resurrect it."""
    material = _material(repo)
    talk = repo.open_talk(
        learner_id=learner_id,
        material_id=material.id,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    with conn:
        conn.execute("DELETE FROM materials WHERE id = ?", (material.id,))

    assert repo.get_talk(talk.id) is None
    assert (
        repo.reopen_talk(
            talk.id, learner_id=learner_id, now_iso="2026-12-10T11:00:00+00:00"
        )
        is False
    )


def test_open_free_talk_creates_a_talk_without_material(repo, learner_id):
    talk = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T09:00:00+00:00")
    assert isinstance(talk, Talk)
    assert talk.id > 0
    assert talk.learner_id == learner_id
    assert talk.material_id is None
    assert talk.started_at == "2026-12-10T09:00:00+00:00"
    assert talk.last_active_at == talk.started_at
    assert talk.closed_at is None


def test_open_free_talk_reuses_the_active_free_talk(repo, learner_id):
    first = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T09:00:00+00:00")
    second = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T09:30:00+00:00")
    assert second.id == first.id
    assert second.started_at == first.started_at
    assert second.last_active_at == "2026-12-10T09:30:00+00:00"


def test_reopening_a_closed_free_talk_keeps_its_history(repo, learner_id):
    first = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T09:00:00+00:00")
    assert repo.close_talk(first.id, now_iso="2026-12-10T10:00:00+00:00") is True
    reopened = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T11:00:00+00:00")
    assert reopened.id == first.id
    assert reopened.closed_at is None
    assert reopened.last_active_at == "2026-12-10T11:00:00+00:00"


def test_open_free_talk_closes_the_learners_open_material_talk(repo, learner_id):
    material_talk = repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    free = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T09:30:00+00:00")
    assert free.closed_at is None
    closed = repo.get_talk(material_talk.id)
    assert closed is not None and closed.closed_at == "2026-12-10T09:30:00+00:00"


def test_opening_a_material_talk_closes_the_open_free_talk(repo, learner_id):
    free = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T09:00:00+00:00")
    material_talk = repo.open_talk(
        learner_id=learner_id,
        material_id=_material(repo).id,
        now_iso="2026-12-10T09:30:00+00:00",
    )
    assert material_talk.closed_at is None
    closed_free = repo.get_talk(free.id)
    assert closed_free is not None and closed_free.closed_at == "2026-12-10T09:30:00+00:00"


def test_open_free_talk_requires_an_existing_learner(repo):
    with pytest.raises(sqlite3.IntegrityError):
        repo.open_free_talk(learner_id=999, now_iso=utc_now_iso())


def test_find_free_talk_ignores_material_talks(repo, learner_id):
    repo.open_talk(
        learner_id=learner_id, material_id=_material(repo).id, now_iso=utc_now_iso()
    )
    assert repo.find_free_talk(learner_id) is None


def test_find_free_talk_returns_the_newest_free_talk(repo, learner_id):
    talk = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T09:00:00+00:00")
    repo.close_talk(talk.id, now_iso="2026-12-10T10:00:00+00:00")
    reopened = repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T11:00:00+00:00")
    assert repo.find_free_talk(learner_id) == reopened


def test_latest_material_talk_skips_free_talks(repo, learner_id):
    old_material = _material(repo)
    new_material = _material(repo)
    old = repo.open_talk(
        learner_id=learner_id,
        material_id=old_material.id,
        now_iso="2026-12-10T09:00:00+00:00",
    )
    repo.close_talk(old.id, now_iso="2026-12-10T09:10:00+00:00")
    latest = repo.open_talk(
        learner_id=learner_id,
        material_id=new_material.id,
        now_iso="2026-12-10T09:30:00+00:00",
    )
    repo.close_talk(latest.id, now_iso="2026-12-10T09:40:00+00:00")
    repo.open_free_talk(learner_id=learner_id, now_iso="2026-12-10T10:00:00+00:00")

    found = repo.latest_material_talk(learner_id)
    assert found is not None and found.id == latest.id


def test_latest_material_talk_uses_last_activity(repo, learner_id):
    material = _material(repo)
    first = repo.open_talk(
        learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T09:00:00+00:00"
    )
    repo.open_talk(
        learner_id=learner_id, material_id=_material(repo).id, now_iso="2026-12-10T09:30:00+00:00"
    )
    repo.open_talk(
        learner_id=learner_id, material_id=material.id, now_iso="2026-12-10T11:00:00+00:00"
    )
    repo.touch_talk(first.id, now_iso="2026-12-10T11:05:00+00:00")

    found = repo.latest_material_talk(learner_id)
    assert found is not None and found.id == first.id


def test_latest_material_talk_returns_none_without_a_material_talk(repo, learner_id):
    repo.open_free_talk(learner_id=learner_id, now_iso=utc_now_iso())
    assert repo.latest_material_talk(learner_id) is None


def test_elements_for_mode_in_group_filters_group_and_failed(repo):
    """Only this group's non-failed rows count; other groups and failed sends do not."""

    def store(group: str, item: str) -> int:
        return repo.create(
            mode="picture",
            group_slug=group,
            content_json=json.dumps({"text": "x", "elements": [item]}),
            now_iso=utc_now_iso(),
        ).id

    store("ania-piotr", "picture:a.jpg")
    store("other", "picture:b.jpg")
    repo.mark_failed(store("ania-piotr", "picture:c.jpg"))

    assert repo.elements_for_mode_in_group("picture", "ania-piotr") == ("picture:a.jpg",)
