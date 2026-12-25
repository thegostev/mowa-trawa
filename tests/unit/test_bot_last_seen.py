"""Offline tests for the bot's last-seen writer task (LAG-1457).

The task must write the current UTC instant to the runtime ``config`` table right away and
every few minutes after, run the write on a worker thread so the event loop never blocks,
keep going after a failed write, and start for every application run in ``post_init``
whether or not a healthcheck URL is configured.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from babciobot.bot.app import (
    LAST_SEEN_TASK_KEY,
    PING_TASK_KEY,
    build_application,
    init_database,
)
from babciobot.bot.last_seen import (
    DEFAULT_INTERVAL_SECONDS,
    start_last_seen_loop,
    write_last_seen,
)
from babciobot.db import connect, init_db
from babciobot.db.last_seen import read_last_seen


def read_row(db_path: Path) -> datetime | None:
    """Read the stored last-seen instant from a fresh connection."""
    conn = connect(db_path)
    try:
        return read_last_seen(conn)
    finally:
        conn.close()


async def wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    """Poll ``predicate`` on the event loop until it is true or ``timeout`` passes."""
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"condition not met within {timeout}s")
        await asyncio.sleep(0.01)


class SteppingClock:
    """A UTC clock that advances one second on each call, so writes are distinguishable."""

    def __init__(self, start: datetime) -> None:
        """Start one second before the first instant the clock will return."""
        self._moment = start

    def __call__(self) -> datetime:
        """Return the next ticking UTC instant."""
        self._moment += timedelta(seconds=1)
        return self._moment


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """An initialised bot database in a temp directory."""
    return init_db(tmp_path / "data" / "test.db")


def test_the_default_interval_is_a_few_minutes(db_path: Path) -> None:
    """The fixed cadence is five minutes: frequent enough to spot a dead bot, not chatty."""
    assert DEFAULT_INTERVAL_SECONDS == 300.0


def test_write_last_seen_stores_the_instant_in_the_config_table(db_path: Path) -> None:
    """The synchronous helper records a timezone-aware instant through the db layer."""
    moment = datetime(2026, 12, 24, 9, 30, 15, tzinfo=UTC)

    write_last_seen(db_path, moment)

    assert read_row(db_path) == moment


@pytest.mark.asyncio
async def test_the_loop_writes_at_once_and_repeats_on_the_interval(db_path: Path) -> None:
    """One write per tick, starting immediately and advancing on the clock."""
    clock = SteppingClock(datetime(2026, 12, 24, 9, 0, tzinfo=UTC))
    task = await start_last_seen_loop(db_path, interval_seconds=0.01, clock=clock)
    try:
        await wait_until(lambda: read_row(db_path) is not None)
        first = read_row(db_path)
        await wait_until(lambda: read_row(db_path) != first)
        second = read_row(db_path)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert first is not None and second is not None
    assert second - first == timedelta(seconds=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("healthcheck_url", [None, "https://hc-ping.com/abc"])
async def test_build_application_starts_last_seen_in_post_init(
    tmp_config, monkeypatch, healthcheck_url: str | None
) -> None:
    """Every application run starts the writer in ``post_init``, URL or no URL."""
    if healthcheck_url is None:
        monkeypatch.delenv("HEALTHCHECK_URL_BOT", raising=False)
    else:
        monkeypatch.setenv("HEALTHCHECK_URL_BOT", healthcheck_url)
    init_database(tmp_config)
    app = build_application(
        tmp_config,
        "123456:fake-token-for-tests",
        ping_sender=lambda endpoint, timeout: 200,
    )
    assert LAST_SEEN_TASK_KEY not in app.bot_data  # starts when the application runs

    await app.post_init(app)

    task = app.bot_data[LAST_SEEN_TASK_KEY]
    ping_task = app.bot_data[PING_TASK_KEY]
    assert isinstance(task, asyncio.Task)
    try:
        await wait_until(lambda: read_row(tmp_config.storage.db_path) is not None)
    finally:
        task.cancel()
        ping_task.cancel()
        await asyncio.gather(task, ping_task, return_exceptions=True)
    assert read_row(tmp_config.storage.db_path) is not None
