"""Tests for babciobot.db.last_seen — the bot's last-seen instant in the ``config`` table."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from babciobot.db import connect, init_db
from babciobot.db.last_seen import LAST_SEEN_KEY, read_last_seen, record_last_seen


@pytest.fixture
def conn(tmp_path: Path):
    """An open connection to a freshly initialised database."""
    connection = connect(init_db(tmp_path / "bot.db"))
    try:
        yield connection
    finally:
        connection.close()


def test_read_last_seen_is_none_when_absent(conn):
    """A fresh database has no last-seen instant yet."""
    assert read_last_seen(conn) is None


def test_record_last_seen_round_trips_the_instant(conn):
    """A recorded instant is read back as the same aware UTC datetime."""
    moment = datetime(2026, 12, 24, 9, 30, 15, tzinfo=UTC)

    record_last_seen(conn, moment)

    assert read_last_seen(conn) == moment


def test_record_last_seen_normalises_other_offsets_to_utc(conn):
    """An instant given with a non-UTC offset comes back in UTC."""
    moment = datetime(2026, 12, 24, 11, 30, tzinfo=timezone(timedelta(hours=2)))

    record_last_seen(conn, moment)

    stored = read_last_seen(conn)
    assert stored == moment
    assert stored is not None and stored.tzinfo is UTC


def test_record_last_seen_overwrites_the_single_row(conn):
    """Recording again replaces the value in place, keeping one config row."""
    first = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    second = first + timedelta(hours=1)

    record_last_seen(conn, first)
    record_last_seen(conn, second)

    assert read_last_seen(conn) == second
    rows = conn.execute(
        "SELECT key FROM config WHERE key = ?", (LAST_SEEN_KEY,)
    ).fetchall()
    assert len(rows) == 1


def test_record_last_seen_rejects_naive_datetime(conn):
    """A naive datetime has no instant to store, so it is refused."""
    with pytest.raises(ValueError, match="timezone-aware"):
        record_last_seen(conn, datetime(2026, 12, 24, 9, 0))

    assert read_last_seen(conn) is None
