"""The bot's last-seen writer: a repeating task that stamps the runtime ``config`` table.

An outside reader (status checks, the heartbeat, a future watchdog) can tell a live bot
from a dead one by how fresh the stored instant is. The task starts in ``post_init`` for
every application run, independent of any healthcheck URL, writes immediately and then on
a fixed interval.

Every write hops to a worker thread through :func:`asyncio.to_thread`, so a slow or locked
SQLite file never stalls long-polling. A failed write is logged and the next tick tries
again; one bad write must not kill the task.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from babciobot.db import SchemaError, connect
from babciobot.db.last_seen import record_last_seen

log = logging.getLogger(__name__)

#: Seconds between last-seen writes. Five minutes is frequent enough to spot a dead bot
#: without churning the SQLite file.
DEFAULT_INTERVAL_SECONDS = 300.0


def utc_now() -> datetime:
    """Return the current instant as an aware UTC datetime."""
    return datetime.now(tz=UTC)


def write_last_seen(db_path: str | Path, now: datetime | None = None) -> None:
    """Open the database, record the last-seen instant, and close the connection.

    Args:
        db_path: Path to the bot's SQLite file (the schema must already exist).
        now: Timezone-aware instant to store; defaults to the current UTC time.
    """
    conn = connect(db_path)
    try:
        record_last_seen(conn, utc_now() if now is None else now)
    finally:
        conn.close()


async def write_once(
    db_path: str | Path, *, clock: Callable[[], datetime] = utc_now
) -> None:
    """Write one last-seen instant on a worker thread so the event loop stays free."""
    await asyncio.to_thread(write_last_seen, db_path, clock())


async def start_last_seen_loop(
    db_path: str | Path,
    *,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    clock: Callable[[], datetime] = utc_now,
) -> asyncio.Task[None]:
    """Write last-seen now and every ``interval_seconds``; return the running task.

    Returns immediately: the first write and the waiting both happen inside the task, so
    startup never blocks on SQLite. A failed write is logged and the loop keeps ticking.

    Args:
        db_path: Path to the bot's SQLite file.
        interval_seconds: Seconds between writes.
        clock: Source of the instant to store (tests pass a controlled clock).
    """

    async def loop() -> None:
        """Write last-seen, wait one interval, repeat until cancelled."""
        while True:
            try:
                await write_once(db_path, clock=clock)
            except (sqlite3.Error, OSError, SchemaError):
                log.exception(
                    "last-seen write failed; retrying in %ss", interval_seconds
                )
            await asyncio.sleep(interval_seconds)

    return asyncio.create_task(loop(), name="babciobot-last-seen")


__all__ = [
    "DEFAULT_INTERVAL_SECONDS",
    "start_last_seen_loop",
    "utc_now",
    "write_last_seen",
    "write_once",
]
