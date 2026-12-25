"""The bot's last-seen instant, stored as one upserted row in the runtime ``config`` table.

The value is an ISO8601 UTC timestamp, the same format every ``*_at`` column uses. No
schema change: the ``config`` table already holds runtime state that must outlive a restart.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from babciobot.db.schema import utc_now_iso

LAST_SEEN_KEY = "last_seen"

_UPSERT_SQL = (
    "INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
    "updated_at = excluded.updated_at"
)


def _as_utc(moment: datetime) -> datetime:
    """Return ``moment`` as an aware UTC datetime, refusing a naive value."""
    if moment.tzinfo is None:
        raise ValueError("last-seen instant must be timezone-aware.")
    return moment.astimezone(UTC)


def record_last_seen(conn: sqlite3.Connection, now: datetime) -> None:
    """Insert or update the ``last_seen`` row with ``now``.

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        now: The instant to store; must be timezone-aware and is normalised to UTC.

    Raises:
        ValueError: if ``now`` is a naive datetime.
    """
    value = _as_utc(now).isoformat()
    with conn:
        conn.execute(_UPSERT_SQL, (LAST_SEEN_KEY, value, utc_now_iso()))


def read_last_seen(conn: sqlite3.Connection) -> datetime | None:
    """Return the stored last-seen instant as an aware UTC datetime, or None if unset."""
    row = conn.execute(
        "SELECT value FROM config WHERE key = ?", (LAST_SEEN_KEY,)
    ).fetchone()
    if row is None:
        return None
    parsed = datetime.fromisoformat(row["value"].replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
