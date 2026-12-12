"""The bot's dead-man ping: a repeating task, gated on polling liveness (LAG-1216).

The outside check service expects a ping on ``bot`` every five minutes (grace ten) and
alerts when one does not arrive. This module is the sending half inside the long-running
process.

Two rules decide whether a ping goes out:

* **Polling must have worked recently.** :class:`PollLiveness` records every successful
  ``getUpdates`` call (:class:`LivenessBot`), and only pings while the last success is
  within :data:`PING_FRESH_WINDOW_SECONDS`. A bot that cannot fetch updates is not alive
  even when the process still runs, and staying quiet makes the check alert instead of
  lying about health. This is the 2026-12-11 lesson: the bot crash-looped on a bad token
  for ten minutes and a naive timer would have pinged through the whole loop.
* **The ping runs in a task started by ``post_init``**, so every path that runs this
  application gets it — no caller can forget the wiring. The task lives on the same event
  loop as everything else, so a frozen loop stops the pings with it, which is exactly what
  the outside check is there to catch.

With no URL set, nothing is pinged and the task ends at once: no URL, no ping, never an
error.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from telegram import Bot
from telegram.ext import Application

from babciobot.config import Config
from babciobot.healthcheck import BOT_CHECK, Healthcheck, env_var_for

log = logging.getLogger(__name__)

#: Seconds between pings. The check's period is 5 min with a 10 min grace, so the 2.5 min
#: cadence leaves room for one missed request without a false alarm.
DEFAULT_INTERVAL_SECONDS = 150.0

#: A ping is only sent when the last successful ``getUpdates`` call is within this many
#: seconds. The long poll holds up to ``poll_timeout_seconds`` (30) and the interval is 1 s,
#: so a working poll cycle is marked far more often than this; a window wider than the ping
#: interval never suppresses a healthy ping.
PING_FRESH_WINDOW_SECONDS = 300.0


class PollLiveness:
    """Records when polling last succeeded, on a plain monotonic clock.

    Only the event loop touches it — :class:`LivenessBot` marks inside its ``get_updates``
    and the ping loop reads — so there is no locking; a thread-offloaded ping never reads
    it either.
    """

    def __init__(self) -> None:
        """Start with no recorded success: a not-yet-polled bot is not fresh."""
        self._last_success: float | None = None

    def mark_success(self) -> None:
        """Record a successful ``getUpdates`` call as of the current monotonic time."""
        self._last_success = time.monotonic()

    def is_fresh(self, window: float) -> bool:
        """Return True when a successful poll happened within ``window`` seconds.

        Args:
            window: How long since the last success polling still counts as working.
        """
        if self._last_success is None:
            return False
        return time.monotonic() - self._last_success <= window


class LivenessBot(Bot):
    """A plain bot that records every successful ``getUpdates`` for the ping gate.

    The Application is built with this instance (``ApplicationBuilder.bot(instance)``),
    so the Updater's polling loop — which calls ``bot.get_updates`` — hits this override
    and marks liveness exactly when Telegram accepted a polling request. No update arriving
    is not a failure: a fetch that returns an empty tuple still marks.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Build the bot; all constructor arguments go to :class:`telegram.Bot`."""
        super().__init__(*args, **kwargs)
        self._poll_liveness = PollLiveness()

    @property
    def poll_liveness(self) -> PollLiveness:
        """The tracker the dead-man ping loop gates on."""
        return self._poll_liveness

    async def get_updates(self, *args: Any, **kwargs: Any) -> tuple[Any, ...]:  # noqa: ANN401
        """Fetch updates, then record the success; failures propagate unmarked."""
        updates = await super().get_updates(*args, **kwargs)
        self._poll_liveness.mark_success()
        return updates


async def ping_once(healthcheck: Healthcheck) -> bool:
    """Send one ping off the event loop; never raises (``Healthcheck.ping`` swallows)."""
    return await asyncio.to_thread(healthcheck.ping)


async def start_ping_loop(
    application: Application[Any, Any, Any, Any, Any, Any],
    config: Config,
    *,
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
    sender: Callable[..., int] | None = None,
) -> asyncio.Task[None]:
    """Ping ``bot`` every ``interval_seconds`` while polling works; return the task.

    Returns immediately: the waiting and the pinging both run inside the task, so startup
    never blocks on a ping. A check with no URL (or ``[healthchecks] enabled = false``)
    ends the task at once with one INFO line.

    Args:
        application: The running application; its bot supplies the liveness record.
        config: Loaded config; ``[healthchecks]`` and the ``.env`` path.
        interval_seconds: Seconds between pings.
        sender: The transport (tests pass a fake); defaults to the real HTTP ping.
    """
    healthcheck = Healthcheck(config, BOT_CHECK, sender=sender)
    if not healthcheck.configured():
        log.info(
            "dead-man ping off: no %s in %s (or [healthchecks] enabled = false)",
            env_var_for(BOT_CHECK),
            config.secrets.env_path,
        )
        return asyncio.create_task(asyncio.sleep(0), name="babciobot-healthcheck-off")

    bot = application.bot
    liveness = bot.poll_liveness if isinstance(bot, LivenessBot) else None
    if liveness is None:
        log.warning(
            "dead-man ping: the application bot does not record polling liveness; "
            "pinging regardless of poll success"
        )

    async def loop() -> None:
        while True:
            if liveness is None or liveness.is_fresh(PING_FRESH_WINDOW_SECONDS):
                await ping_once(healthcheck)
            await asyncio.sleep(interval_seconds)

    return asyncio.create_task(loop(), name="babciobot-healthcheck-bot")


__all__ = [
    "DEFAULT_INTERVAL_SECONDS",
    "PING_FRESH_WINDOW_SECONDS",
    "LivenessBot",
    "PollLiveness",
    "ping_once",
    "start_ping_loop",
]
