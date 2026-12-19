"""Offline tests for the bot's dead-man ping loop: liveness gating and quiet start-up.

The loop must ping only while polling demonstrably works, start off when no URL is set,
and never crash the bot. ``time.monotonic`` is faked so staleness is deterministic; the
transport and ``getUpdates`` are faked so nothing hits the network.
"""

from __future__ import annotations

import asyncio
import logging
import os
from types import SimpleNamespace

import pytest

from babciobot.bot.healthcheck import (
    PING_FRESH_WINDOW_SECONDS,
    LivenessBot,
    PollLiveness,
    start_ping_loop,
)


class FakeClock:
    """A controllable ``time.monotonic`` stand-in, patched into the ping module."""

    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def monotonic(self) -> float:
        """Return the faked monotonic instant."""
        return self.now


class CountingSender:
    """A transport that counts the ping endpoints it was given."""

    def __init__(self) -> None:
        self.endpoints: list[str] = []

    def __call__(self, endpoint: str, timeout: float) -> int:
        """Record one request."""
        self.endpoints.append(endpoint)
        return 200


@pytest.fixture
def fake_time(monkeypatch):
    """Patch ``time.monotonic`` inside the ping module with a controlled clock."""
    clock = FakeClock()
    monkeypatch.setattr("babciobot.bot.healthcheck.time", clock)
    return clock


@pytest.fixture(autouse=True)
def _no_ping_env(monkeypatch):
    """Keep HEALTHCHECK_URL_* variables out of the process env unless a test sets one."""
    for name in list(os.environ):
        if name.startswith("HEALTHCHECK_URL_"):
            monkeypatch.delenv(name, raising=False)


def _application(liveness_bot: LivenessBot) -> SimpleNamespace:
    """A stand-in for the Application: the ping loop only reads its bot."""
    return SimpleNamespace(bot=liveness_bot)


# ------------------------------------------------------------------- the liveness record


def test_a_fresh_poll_marks_liveness(fake_time) -> None:
    """A mark taken right after a success is inside any sane window."""
    liveness = PollLiveness()
    assert liveness.is_fresh(PING_FRESH_WINDOW_SECONDS) is False  # nothing polled yet
    liveness.mark_success()
    assert liveness.is_fresh(PING_FRESH_WINDOW_SECONDS) is True


def test_liveness_goes_stale_when_polling_stops(fake_time) -> None:
    """Past the window without a new mark, polling no longer counts as working."""
    liveness = PollLiveness()
    liveness.mark_success()
    fake_time.now += PING_FRESH_WINDOW_SECONDS + 1
    assert liveness.is_fresh(PING_FRESH_WINDOW_SECONDS) is False


@pytest.mark.asyncio
async def test_liveness_bot_records_a_successful_get_updates(fake_time, monkeypatch) -> None:
    """The bot wrapper marks liveness exactly when ``getUpdates`` returns."""
    async def fake_get_updates(*args: object, **kwargs: object) -> tuple[object, ...]:
        """Stand in for the real network call."""
        return (object(),)

    monkeypatch.setattr("telegram.Bot.get_updates", fake_get_updates)
    bot = LivenessBot(token="123456:TEST")
    assert bot.poll_liveness.is_fresh(PING_FRESH_WINDOW_SECONDS) is False
    await bot.get_updates(offset=None)
    assert bot.poll_liveness.is_fresh(PING_FRESH_WINDOW_SECONDS) is True


@pytest.mark.asyncio
async def test_liveness_bot_does_not_mark_a_failed_get_updates(fake_time, monkeypatch) -> None:
    """A raised ``getUpdates`` failure leaves the last success stale."""

    async def failing_get_updates(*args: object, **kwargs: object) -> tuple[object, ...]:
        """Imitate an unreachable Telegram API."""
        raise OSError("telegram unreachable")

    monkeypatch.setattr("telegram.Bot.get_updates", failing_get_updates)
    bot = LivenessBot(token="123456:TEST")
    with pytest.raises(OSError):
        await bot.get_updates(offset=None)
    assert bot.poll_liveness.is_fresh(PING_FRESH_WINDOW_SECONDS) is False


# ------------------------------------------------------------------------ the ping loop


@pytest.mark.asyncio
async def test_the_loop_starts_off_without_a_url(
    fake_time, tmp_config, caplog
) -> None:
    """No URL configured: one INFO line, the task ends at once, nothing is sent."""
    sender = CountingSender()
    app = _application(LivenessBot(token="123456:TEST"))
    with caplog.at_level(logging.INFO):
        task = await start_ping_loop(app, tmp_config, interval_seconds=0.01, sender=sender)
    await task
    assert sender.endpoints == []
    assert "dead-man ping off" in caplog.text


@pytest.mark.asyncio
async def test_the_loop_pings_while_polling_is_fresh(
    fake_time, tmp_config, monkeypatch
) -> None:
    """A check with a URL pings on every tick while getUpdates keeps succeeding."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    bot = LivenessBot(token="123456:TEST")
    bot.poll_liveness.mark_success()
    sender = CountingSender()
    app = _application(bot)
    task = await start_ping_loop(app, tmp_config, interval_seconds=0.01, sender=sender)
    try:
        await asyncio.sleep(0.05)
        fake_time.now += 1  # still fresh; keep ticking
        await asyncio.sleep(0.05)
    finally:
        task.cancel()
    assert len(sender.endpoints) >= 1
    assert sender.endpoints[0] == "https://hc-ping.com/abc"


@pytest.mark.asyncio
async def test_the_loop_stays_silent_when_polling_never_worked(
    fake_time, tmp_config, monkeypatch
) -> None:
    """No successful getUpdates since start-up: no ping, so the outside check alerts."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    bot = LivenessBot(token="123456:TEST")  # never marked: polling has not worked
    sender = CountingSender()
    task = await start_ping_loop(
        _application(bot), tmp_config, interval_seconds=0.01, sender=sender
    )
    try:
        await asyncio.sleep(0.1)
        fake_time.now += 120
        await asyncio.sleep(0.1)
    finally:
        task.cancel()
    assert sender.endpoints == []


@pytest.mark.asyncio
async def test_the_loop_stops_pinging_when_polling_goes_stale(
    fake_time, tmp_config, monkeypatch
) -> None:
    """Polling working, then breaking: pings stop mid-flight, the check alerts."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    bot = LivenessBot(token="123456:TEST")
    bot.poll_liveness.mark_success()
    sender = CountingSender()
    # Each new poll check follows the completion of the previous worker-thread ping.
    # Advance the clock at that boundary, never while a ping is still in flight.
    checked_stale_twice = asyncio.Event()
    is_fresh = bot.poll_liveness.is_fresh
    checks = 0

    def advance_at_second_check(window: float) -> bool:
        """Expire the first poll and observe two more turns of the real loop."""
        nonlocal checks
        checks += 1
        if checks == 2:
            fake_time.now += PING_FRESH_WINDOW_SECONDS + 1
        if checks == 3:
            checked_stale_twice.set()
        return is_fresh(window)

    monkeypatch.setattr(bot.poll_liveness, "is_fresh", advance_at_second_check)
    task = await start_ping_loop(
        _application(bot), tmp_config, interval_seconds=0.01, sender=sender
    )
    try:
        await asyncio.wait_for(checked_stale_twice.wait(), timeout=2)
        assert len(sender.endpoints) == 1
    finally:
        task.cancel()


@pytest.mark.asyncio
async def test_a_ping_failure_never_kills_the_loop(
    fake_time, tmp_config, monkeypatch
) -> None:
    """An unreachable healthchecks.io is logged and ignored; the loop ticks on."""
    monkeypatch.setenv("HEALTHCHECK_URL_BOT", "https://hc-ping.com/abc")
    bot = LivenessBot(token="123456:TEST")
    bot.poll_liveness.mark_success()

    def broken_sender(endpoint: str, timeout: float) -> int:
        """The service is down."""
        raise OSError("service unreachable")

    task = await start_ping_loop(
        _application(bot), tmp_config, interval_seconds=0.01, sender=broken_sender
    )
    try:
        await asyncio.sleep(0.2)
    finally:
        task.cancel()
    # If the loop had crashed on the transport error instead of swallowing it, awaiting
    # the task would raise OSError here rather than CancelledError.
    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled()
