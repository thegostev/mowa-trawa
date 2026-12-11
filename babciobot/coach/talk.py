"""When does an open coaching talk count as idle (ADR 0003)?

Nothing runs at the mark: the bot asks this question on the learner's next message and
closes the talk then. The timestamps stored on ``talks`` are ISO8601 UTC strings, so they
are parsed here rather than compared as text.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from babciobot.materials.models import Talk


def is_idle(talk: Talk, *, now: datetime, idle_minutes: int) -> bool:
    """Return True when the talk has gone quiet for at least ``idle_minutes``.

    Args:
        talk: The open talk being considered.
        now: The current instant, timezone-aware.
        idle_minutes: The configured ``[coach] talk_idle_minutes``.

    Raises:
        ValueError: if ``idle_minutes`` is not positive.
    """
    if idle_minutes <= 0:
        raise ValueError("talk_idle_minutes must be a positive number of minutes.")
    last_active = datetime.fromisoformat(talk.last_active_at)
    return now - last_active >= timedelta(minutes=idle_minutes)
