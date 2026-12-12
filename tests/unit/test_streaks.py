"""Tests for the daily streak: the stored fact, the math, and the heartbeat's line.

The table is the idempotency (one row per learner per finished day), the math is pure
(``current_streak`` over finished days), and the heartbeat reads both without writing.
Days are UTC days; the day in progress never breaks a streak.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from babciobot.db.learners import ensure_learner, learners
from babciobot.db.schema import connect, init_db
from babciobot.modes.heartbeat.stats import read_snapshot
from babciobot.streaks import (
    compute_streak,
    current_streak,
    finished_days,
    mark_finished_day,
    record_finished_item,
)

TODAY = datetime(2026, 12, 10, 21, 30, tzinfo=UTC).date()


def _d(offset: int) -> datetime:  # noqa: RET501 - reads as a date below
    """Return the UTC day ``offset`` days before TODAY, as a date."""
    return TODAY - timedelta(days=offset)


# ----------------------------------------------------------------------- pure streak math


def test_streak_counts_a_run_ending_today() -> None:
    """Consecutive days up to today count; an older gap does not."""
    assert current_streak([_d(3), _d(1), _d(0)], today=TODAY) == 2


def test_streak_survives_a_day_in_progress() -> None:
    """No item yet today keeps yesterday's run: the day is not over."""
    assert current_streak([_d(2), _d(1)], today=TODAY) == 2


def test_streak_breaks_when_yesterday_also_missed() -> None:
    """Two silent days reset the run to zero."""
    assert current_streak([_d(5), _d(4)], today=TODAY) == 0


def test_streak_is_order_and_duplicate_insensitive() -> None:
    """The rows arrive sorted from the database; the math must not depend on it."""
    assert current_streak([_d(0), _d(0), _d(1)], today=TODAY) == 2


# ------------------------------------------------------------------ the stored fact


def _seed_learner(conn: sqlite3.Connection, slug: str) -> int:
    """Create one learner row and return its id."""
    return ensure_learner(conn, slug=slug, display_name=slug.title()).id


def test_mark_finished_day_writes_once_per_day(tmp_path) -> None:
    """The first item of a day writes the row; the second is a no-op."""
    db = tmp_path / "db.sqlite"
    init_db(db)
    with connect(db) as conn:
        learner_id = _seed_learner(conn, "ania")
        assert mark_finished_day(conn, learner_id=learner_id, day=_d(0)) is True
        assert mark_finished_day(conn, learner_id=learner_id, day=_d(0)) is False
        assert mark_finished_day(conn, learner_id=learner_id, day=_d(1)) is True
        rows = conn.execute(
            "SELECT day, created_at FROM streak_days WHERE learner_id = ? ORDER BY day",
            (learner_id,),
        ).fetchall()
    assert [row["day"] for row in rows] == [str(_d(1)), str(_d(0))]  # ISO days, oldest first
    assert rows[0]["created_at"].startswith("2")  # an ISO8601 instant, as every *_at


def test_mark_finished_day_is_per_learner(tmp_path) -> None:
    """Two learners on the same day are two rows: streaks never share a day."""
    db = tmp_path / "db.sqlite"
    init_db(db)
    with connect(db) as conn:
        ania = _seed_learner(conn, "ania")
        piotr = _seed_learner(conn, "piotr")
        assert mark_finished_day(conn, learner_id=ania, day=_d(0)) is True
        assert mark_finished_day(conn, learner_id=piotr, day=_d(0)) is True
        assert finished_days(conn, ania) == (_d(0),)
        assert finished_days(conn, piotr) == (_d(0),)


def test_the_table_rejects_a_timestamp_shaped_day(tmp_path) -> None:
    """The CHECK keeps a `2026-12-10T...` value out: strings are compared, never parsed."""
    db = tmp_path / "db.sqlite"
    init_db(db)
    with connect(db) as conn:
        learner_id = _seed_learner(conn, "ania")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO streak_days (learner_id, day, created_at) VALUES (?, ?, ?)",
                (learner_id, "2026-12-10T13:00:00+00:00", "2026-12-10T13:00:00+00:00"),
            )


def test_record_finished_item_uses_the_utc_day(tmp_path) -> None:
    """An aware or naive instant lands on its UTC calendar day, even across midnight."""
    db = tmp_path / "db.sqlite"
    init_db(db)
    with connect(db) as conn:
        learner_id = _seed_learner(conn, "ania")
        assert record_finished_item(
            conn, learner_id=learner_id, moment=datetime(2026, 12, 10, 23, 59, tzinfo=UTC)
        ) is True
        assert record_finished_item(
            conn,
            learner_id=learner_id,
            moment=datetime(2026, 12, 11, 1, 0, tzinfo=UTC),
        ) is True
        assert finished_days(conn, learner_id) == (_d(0), _d(-1))  # 12-10 and 12-11, oldest first
        # A naive instant is treated as UTC, not shifted.
        assert record_finished_item(
            conn, learner_id=learner_id, moment=datetime(2026, 12, 10, 12, 0)
        ) is False  # that day is already stored


def test_compute_streak_from_the_database(tmp_path) -> None:
    """The DB-backed streak: three consecutive days, counted back from today."""
    db = tmp_path / "db.sqlite"
    init_db(db)
    with connect(db) as conn:
        learner_id = _seed_learner(conn, "ania")
        for offset in (0, 1, 2):
            mark_finished_day(conn, learner_id=learner_id, day=_d(offset))
        assert compute_streak(conn, learner_id, today=TODAY) == 3
        # A whole missed day between yesterday and today: the streak ends at 1.
        conn.execute(
            "DELETE FROM streak_days WHERE learner_id = ? AND day = ?",
            (learner_id, _d(0).isoformat()),
        )
        assert compute_streak(conn, learner_id, today=TODAY) == 2
        # A learner with no days shows 0, and never an error.
        other = _seed_learner(conn, "piotr")
        assert compute_streak(conn, other, today=TODAY) == 0


# ------------------------------------------------------- the heartbeat reads, never writes


def test_read_snapshot_shows_each_configured_learner(tmp_path, tmp_config) -> None:
    """A learner with days gets her run; one without a row or with a gap shows 0."""
    db = tmp_config.storage.db_path
    init_db(db)
    now = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    with connect(db) as conn:
        ania = _seed_learner(conn, "ania")  # piotr stays unknown to the bot
        for offset in (0, 1):
            mark_finished_day(conn, learner_id=ania, day=_d(offset))
        counts_before = len(learners(conn))
    snapshot = read_snapshot(tmp_config, now)

    assert [(s.display_name, s.days) for s in snapshot.streaks] == [("Ania", 2), ("Piotr", 0)]
    with connect(db) as conn:
        assert len(learners(conn)) == counts_before  # a report creates no learner rows


def test_read_snapshot_streaks_survive_a_day_in_progress(tmp_path, tmp_config) -> None:
    """Yesterday finished, today not yet: the report keeps the earned number."""
    db = tmp_config.storage.db_path
    init_db(db)
    with connect(db) as conn:
        piotr = _seed_learner(conn, "piotr")
        for offset in (1, 2):
            mark_finished_day(conn, learner_id=piotr, day=_d(offset))
    snapshot = read_snapshot(tmp_config, datetime(2026, 12, 10, 9, 0, tzinfo=UTC))

    assert [s.days for s in snapshot.streaks] == [0, 2]  # ania first (sorted slugs)
