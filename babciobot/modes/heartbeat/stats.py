"""Liveness numbers for the weekly heartbeat, and the short group line they become.

The heartbeat proves the machinery still works by reporting real rows, not a canned
"alive" string: how many materials the group saw in the last seven days, when it saw the
last one, each learner's daily streak, and when the long-running bot was last seen.
Everything is read-only and every timestamp is rendered in UTC, named in the text, so a
human comparing it with the log is never guessing a timezone.

The last-seen stamp (LAG-1458) comes from the runtime ``config`` table, written by the
bot's own loop. Older than ``[modes.heartbeat] stale_minutes`` the report says so plainly
instead of claiming the bot is alive; with no stamp at all it says that instead.

Streaks (LAG-1209) come from ``streak_days`` through :mod:`babciobot.streaks`: one number
per learner in ``config.toml``, computed at the report's instant. A learner who has not
started yet shows ``0`` instead of vanishing from the report.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

from babciobot.config import Config, ConfigError
from babciobot.db.last_seen import read_last_seen
from babciobot.db.learners import learners
from babciobot.db.schema import connect
from babciobot.materials import MaterialsRepository
from babciobot.streaks import compute_streak

WINDOW = timedelta(days=7)

#: ``[modes.heartbeat] stale_minutes`` default. The bot stamps every ~5 minutes, so half an
#: hour of silence is unambiguous and leaves room for a missed tick.
DEFAULT_STALE_MINUTES = 30


@dataclass(frozen=True)
class LearnerStreak:
    """One learner's streak as the report shows it: how config addresses them, and days."""

    display_name: str
    days: int


@dataclass(frozen=True)
class HeartbeatSnapshot:
    """The numbers one heartbeat report renders.

    ``now`` is the injected clock's instant, so tests freeze both the count window and
    the "ago" suffix. ``streaks`` is one entry per learner in ``config.toml``, sorted by
    learner key, so every weekly report lists the same people in the same order.
    ``last_seen_at`` is the bot's own stamp (``None`` when it never wrote one), and
    ``stale_after`` is how old that stamp may be before the report calls it stale.
    """

    now: datetime
    posted_last_7_days: int
    last_posted_at: datetime | None
    streaks: tuple[LearnerStreak, ...] = ()
    last_seen_at: datetime | None = None
    stale_after: timedelta = timedelta(minutes=DEFAULT_STALE_MINUTES)


def read_snapshot(config: Config, now: datetime) -> HeartbeatSnapshot:
    """Read the heartbeat numbers from the shared SQLite file.

    Opens its own short-lived read connection because the heartbeat is a one-shot mode
    run, not the long-running bot. ``init_db`` has already created the file by the time
    the runner calls this. Streaks are read, never written here: a learner whose row does
    not exist yet simply shows ``0``.

    Args:
        config: Loaded config; its ``storage.db_path`` is the shared database, its
            ``learners`` decide who gets a streak line, and ``[modes.heartbeat]`` carries
            the stale threshold.
        now: Current instant, used for the seven-day window and the streak day.

    Returns:
        The count of materials posted since ``now - 7 days``, the latest posted one, each
        configured learner's streak, and the bot's last-seen instant.
    """
    since_iso = (now - WINDOW).isoformat()
    conn = connect(config.storage.db_path)
    try:
        repo = MaterialsRepository(conn)
        count = repo.count_posted_since(since_iso)
        latest = repo.latest_posted()
        streaks = _streaks(config, conn, now)
        last_seen_at = read_last_seen(conn)
    finally:
        conn.close()
    last_posted_at = _parse_utc(latest.posted_at) if latest and latest.posted_at else None
    return HeartbeatSnapshot(
        now=now,
        posted_last_7_days=count,
        last_posted_at=last_posted_at,
        streaks=streaks,
        last_seen_at=last_seen_at,
        stale_after=_stale_after(config),
    )


def _stale_after(config: Config) -> timedelta:
    """Return ``[modes.heartbeat] stale_minutes`` as a timedelta.

    Raises:
        ConfigError: if the value is not a non-negative whole number.
    """
    raw = config.mode_config("heartbeat").settings.get(
        "stale_minutes", DEFAULT_STALE_MINUTES
    )
    try:
        minutes = int(cast("int | str", raw))
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"Bad [modes.heartbeat] stale_minutes: {raw!r} is not a number."
        ) from exc
    if minutes < 0:
        raise ConfigError("[modes.heartbeat] stale_minutes must not be negative.")
    return timedelta(minutes=minutes)


def _streaks(
    config: Config, conn: sqlite3.Connection, now: datetime
) -> tuple[LearnerStreak, ...]:
    """Return one streak per configured learner, from the stored finished days.

    Learners are read from ``learners``; a learner the bot has never seen yet has no row
    and no streak, and shows ``0`` rather than creating one from a report.
    """
    today = now.astimezone(UTC).date()
    known = {record.slug: record.id for record in learners(conn)}
    found: list[LearnerStreak] = []
    for key in sorted(config.learners):
        learner = config.learners[key]
        learner_id = known.get(learner.key)
        days = compute_streak(conn, learner_id, today=today) if learner_id is not None else 0
        found.append(LearnerStreak(display_name=learner.display_name, days=days))
    return tuple(found)


def render_report(snapshot: HeartbeatSnapshot) -> str:
    """Render the snapshot as the short Polish/Ukrainian-friendly group message."""
    now = snapshot.now.astimezone(UTC)
    lines = [
        f"Heartbeat {_stamp(now)}.",
        _last_seen_line(snapshot, now),
        f"Materials posted in the last 7 days: {snapshot.posted_last_7_days}.",
        _last_line(snapshot, now),
        *_streak_lines(snapshot.streaks),
    ]
    return "\n".join(lines)


def _last_seen_line(snapshot: HeartbeatSnapshot, now: datetime) -> str:
    """Return the "bot last seen" line: alive when fresh, a warning when stale or absent."""
    if snapshot.last_seen_at is None:
        return (
            "Bot last seen: never recorded — "
            "cannot confirm the bot is running."
        )
    seen = snapshot.last_seen_at.astimezone(UTC)
    age = now - seen
    stamp = f"{_stamp(seen)} ({_format_age(age)} ago)"
    if age > snapshot.stale_after:
        minutes = max(int(snapshot.stale_after.total_seconds() // 60), 0)
        return (
            f"Bot last seen: {stamp} — STALE: the bot has not been seen since "
            f"{_stamp(seen)}, older than {minutes}m; the bot may be down."
        )
    return f"Bot last seen: {stamp} — Żyję / Я живий (bot alive)."


def _streak_lines(streaks: tuple[LearnerStreak, ...]) -> list[str]:
    """Return the streak block: one line per learner, or one line saying there is nobody."""
    if not streaks:
        return ["Streaks: no learners configured."]
    return [
        "Streaks:",
        *(
            f"- {streak.display_name}: {streak.days} {_day_word(streak.days)} in a row."
            for streak in streaks
        ),
    ]


def _day_word(days: int) -> str:
    """Return ``day`` for one and ``days`` otherwise; ``0 days`` reads better than ``0 day``."""
    return "day" if days == 1 else "days"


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
