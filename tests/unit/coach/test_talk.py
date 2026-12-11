"""Tests for babciobot.coach.talk — the lazy idle close (ADR 0003).

Nothing runs at the mark; the bot only decides, on the learner's next message, that the
talk has gone quiet and closes it then.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from babciobot.coach.talk import is_idle
from babciobot.materials import Talk


def _talk(last_active: str) -> Talk:
    """A talk whose last activity is the given ISO8601 UTC timestamp."""
    return Talk(
        id=1,
        learner_id=1,
        material_id=1,
        started_at="2026-12-10T08:00:00+00:00",
        last_active_at=last_active,
        closed_at=None,
    )


NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)


def test_a_talk_active_within_the_window_is_not_idle():
    assert not is_idle(_talk("2026-12-10T09:30:00+00:00"), now=NOW, idle_minutes=60)


def test_a_talk_unused_for_exactly_the_window_is_idle():
    assert is_idle(_talk("2026-12-10T09:00:00+00:00"), now=NOW, idle_minutes=60)


def test_a_talk_unused_longer_than_the_window_is_idle():
    assert is_idle(_talk("2026-12-09T21:00:00+00:00"), now=NOW, idle_minutes=60)


def test_an_iso_offset_is_compared_correctly():
    """The stored timestamp carries a +00:00 offset; comparing it to a naive time would
    raise, so parse it as an aware datetime."""
    assert is_idle(_talk("2026-12-10T08:30:00+00:00"), now=NOW, idle_minutes=60)


@pytest.mark.parametrize("minutes", [0, -5])
def test_a_non_positive_window_is_rejected(minutes):
    with pytest.raises(ValueError, match="positive"):
        is_idle(_talk("2026-12-10T09:59:00+00:00"), now=NOW, idle_minutes=minutes)
