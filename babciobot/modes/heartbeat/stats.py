"""Liveness numbers for the weekly heartbeat, and the short group line they become.

The heartbeat proves the machinery still works by reporting real rows, not a canned
"alive" string: how many materials the group saw in the last seven days, and when it saw
the last one. Everything is read-only and every timestamp is rendered in UTC, named in
the text, so a human comparing it with the log is never guessing a timezone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from babciobot.config import Config
from babciobot.db.schema import connect
from babciobot.materials import MaterialsRepository

WINDOW = timedelta(days=7)


@dataclass(frozen=True)
class HeartbeatSnapshot:
    """The numbers one heartbeat report renders.

    ``now`` is the injected clock's instant, so tests freeze both the count window and
    the "ago" suffix.
    """

    now: datetime
    posted_last_7_days: int
    last_posted_at: datetime | None


def read_snapshot(config: Config, now: datetime) -> HeartbeatSnapshot:
    """Read the heartbeat numbers from the shared SQLite file.

    Opens its own short-lived read connection because the heartbeat is a one-shot mode
    run, not the long-running bot. ``init_db`` has already created the file by the time
    the runner calls this.

    Args:
        config: Loaded config; its ``storage.db_path`` is the shared database.
        now: Current instant, used for the seven-day window.

    Returns:
        The count of materials posted since ``now - 7 days`` and the latest posted one.
    """
    since_iso = (now - WINDOW).isoformat()
    conn = connect(config.storage.db_path)
    try:
        repo = MaterialsRepository(conn)
        count = repo.count_posted_since(since_iso)
        latest = repo.latest_posted()
    finally:
        conn.close()
    last_posted_at = _parse_utc(latest.posted_at) if latest and latest.posted_at else None
    return HeartbeatSnapshot(now=now, posted_last_7_days=count, last_posted_at=last_posted_at)


def render_report(snapshot: HeartbeatSnapshot) -> str:
    """Render the snapshot as the short Polish/Ukrainian-friendly group message."""
    now = snapshot.now.astimezone(UTC)
    lines = [
        f"Heartbeat {_stamp(now)} — Żyję / Я живий (bot alive).",
        f"Materials posted in the last 7 days: {snapshot.posted_last_7_days}.",
        _last_line(snapshot, now),
    ]
    return "\n".join(lines)


def _last_line(snapshot: HeartbeatSnapshot, now: datetime) -> str:
    """Return the "last material" line, with its age relative to the report time."""
    if snapshot.last_posted_at is None:
        return "Last material posted: none yet."
    last = snapshot.last_posted_at.astimezone(UTC)
    return f"Last material posted: {_stamp(last)} ({_format_age(now - last)} ago)."


def _stamp(moment: datetime) -> str:
    """Format an instant as ``YYYY-MM-DD HH:MM UTC``; the zone is always named."""
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _format_age(delta: timedelta) -> str:
    """Format an age as ``2d 3h``, ``15h`` or ``5m``, never with an empty unit."""
    total_minutes = max(int(delta.total_seconds() // 60), 0)
    days, rest = divmod(total_minutes, 24 * 60)
    hours, minutes = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h"
    return f"{minutes}m"


def _parse_utc(value: str) -> datetime:
    """Parse a stored ISO8601 timestamp and normalise it to an aware UTC datetime."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
