"""The daily streak: days in a row on which a learner finished at least one item.

The glossary rule (CONTEXT.md) is "days in a row with at least one finished item", and the
issue's decision (LAG-1209) is what an item is: a learner's own turn in a coaching talk
about a training material - a drill, or any talk turn on that material. Questions and
chatter on a material count too; the coach's replies, group messages and commands outside
a talk never do. The rule's only home in code is the call site in ``bot/coaching.py``:
every learner turn there sits in an open material talk, so recording it is enough.

Days are UTC days, matching every other timestamp convention in the database. A streak is
not broken by the day in progress: it may end today or yesterday, so a learner who has not
drilled *yet* today keeps the number they earned yesterday, and only a whole missed day
resets it to zero.

The stored fact is one row in ``streak_days`` per learner per finished day
(:func:`mark_finished_day`). The streak itself is computed from those rows
(:func:`compute_streak`) rather than kept as a counter, so a repeated or replayed turn can
never inflate it, and a correction is one deleted row rather than a recount.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

from babciobot.db.schema import utc_now_iso

#: How many days back the streak is read. A run of 4000 days is not a real case, and the
#: bound keeps the read small however long the bot lives.
MAX_STREAK_DAYS = 4000


def current_streak(days: Iterable[date], *, today: date) -> int:
    """Count the run of consecutive finished days that ends today or yesterday.

    Args:
        days: Every day the learner finished something; duplicates and any order are fine.
        today: The day the streak is counted on, in UTC.

    Returns:
        The length of the run: 0 when neither today nor yesterday counts, 1 for a single
        finished day, and so on. A day in progress never shortens the run it is part of.
    """
    finished = set(days)
    cursor = today if today in finished else today - timedelta(days=1)
    streak = 0
    while cursor in finished:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def mark_finished_day(
    conn: sqlite3.Connection,
    *,
    learner_id: int,
    day: date,
    now_iso: str | None = None,
) -> bool:
    """Store one finished day for one learner, once.

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        learner_id: ``learners.id`` of the learner who finished the item.
        day: The UTC day to store, usually the day of the finished item.
        now_iso: Clock seam; defaults to the current UTC instant.

    Returns:
        True if this call wrote the row, False when the day was already stored - the
        common case for the second item of the day.

    Raises:
        sqlite3.IntegrityError: if the learner does not exist.
    """
    with conn:
        cur = conn.execute(
            "INSERT INTO streak_days (learner_id, day, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(learner_id, day) DO NOTHING",
            (learner_id, day.isoformat(), now_iso or utc_now_iso()),
        )
    return cur.rowcount == 1


def record_finished_item(
    conn: sqlite3.Connection,
    *,
    learner_id: int,
    moment: datetime,
) -> bool:
    """Mark the UTC day of ``moment`` as finished for the learner.

    Returns:
        True if this call wrote the row, False when that day was already stored.

    Raises:
        sqlite3.IntegrityError: if the learner does not exist.
    """
    when = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return mark_finished_day(
        conn, learner_id=learner_id, day=when.astimezone(UTC).date()
    )


def finished_days(conn: sqlite3.Connection, learner_id: int) -> tuple[date, ...]:
    """Return every finished day of one learner, oldest first."""
    rows = conn.execute(
        "SELECT day FROM streak_days WHERE learner_id = ? ORDER BY day",
        (learner_id,),
    ).fetchall()
    return tuple(date.fromisoformat(row["day"]) for row in rows)


def compute_streak(
    conn: sqlite3.Connection,
    learner_id: int,
    *,
    today: date,
) -> int:
    """Return the learner's current streak, computed from the stored days."""
    days = finished_days(conn, learner_id)
    return current_streak(days[-MAX_STREAK_DAYS:], today=today)


__all__ = [
    "MAX_STREAK_DAYS",
    "compute_streak",
    "current_streak",
    "finished_days",
    "mark_finished_day",
    "record_finished_item",
]
