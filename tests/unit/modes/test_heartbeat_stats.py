"""Tests for rendering the heartbeat report: counts, UTC stamps, streaks, readable ages."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from babciobot.config import Config, ModeConfig
from babciobot.db import connect, init_db
from babciobot.db.last_seen import record_last_seen
from babciobot.modes.heartbeat.stats import (
    DEFAULT_STALE_MINUTES,
    HeartbeatSnapshot,
    LearnerStreak,
    read_snapshot,
    render_report,
)

FROZEN_NOW = datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)
FRESH = FROZEN_NOW - timedelta(minutes=5)


def _snapshot(
    *,
    posted: int = 3,
    last_posted_at: datetime | None = FROZEN_NOW - timedelta(hours=15),
    streaks: tuple[LearnerStreak, ...] = (),
    last_seen_at: datetime | None = FRESH,
    stale_after: timedelta = timedelta(minutes=DEFAULT_STALE_MINUTES),
) -> HeartbeatSnapshot:
    """Build the statistics a heartbeat report renders."""
    return HeartbeatSnapshot(
        now=FROZEN_NOW,
        posted_last_7_days=posted,
        last_posted_at=last_posted_at,
        streaks=streaks,
        last_seen_at=last_seen_at,
        stale_after=stale_after,
    )


def test_report_carries_counts_and_explicit_utc_time() -> None:
    """The report proves liveness with the 7-day count and the last post, in UTC."""
    text = render_report(_snapshot())
    assert "3" in text
    assert "2026-12-09 18:00 UTC" in text
    assert "15h ago" in text


def test_report_says_none_when_nothing_was_posted() -> None:
    """A fresh install still gets a useful liveness line."""
    text = render_report(_snapshot(posted=0, last_posted_at=None))
    assert "0" in text
    assert "none yet" in text


def test_report_age_uses_days_for_old_materials() -> None:
    """The age is readable for a heartbeat that was silent for over a day."""
    text = render_report(_snapshot(last_posted_at=FROZEN_NOW - timedelta(days=2, hours=3)))
    assert "2d 3h ago" in text


@pytest.mark.parametrize(
    ("delta", "expected"),
    [
        (timedelta(minutes=5), "5m ago"),
        (timedelta(hours=1), "1h ago"),
        (timedelta(days=1, hours=2), "1d 2h ago"),
    ],
)
def test_format_age_boundaries(delta: timedelta, expected: str) -> None:
    """The age helper reads naturally at minute, hour and day scale."""
    text = render_report(_snapshot(last_posted_at=FROZEN_NOW - delta))
    assert expected in text


# --- the streak block (LAG-1209) ----------------------------------------------------


def test_report_lists_each_learners_streak() -> None:
    """The group sees every learner's run, in config order with display names."""
    text = render_report(
        _snapshot(streaks=(LearnerStreak("Ania", 3), LearnerStreak("Piotr", 0)))
    )
    assert "Streaks:" in text
    assert "- Ania: 3 days in a row." in text
    assert "- Piotr: 0 days in a row." in text


def test_report_says_day_once_for_a_one_day_streak() -> None:
    """A one-day run reads as a day, not a days."""
    text = render_report(_snapshot(streaks=(LearnerStreak("Ania", 1),)))
    assert "- Ania: 1 day in a row." in text


def test_report_without_learners_says_so() -> None:
    """A config with no learners renders one line instead of an empty block."""
    text = render_report(_snapshot())
    assert "Streaks: no learners configured." in text
    assert "- " not in text


# --- reading the last-seen stamp and stale threshold (LAG-1458) ----------------------


def test_read_snapshot_reads_the_last_seen_stamp(tmp_config: Config) -> None:
    """The stored last-seen row becomes an aware UTC instant on the snapshot."""
    init_db(tmp_config.storage.db_path)
    seen = datetime(2026, 12, 10, 8, 55, tzinfo=UTC)
    conn = connect(tmp_config.storage.db_path)
    try:
        record_last_seen(conn, seen)
    finally:
        conn.close()

    assert read_snapshot(tmp_config, FROZEN_NOW).last_seen_at == seen


def test_read_snapshot_reports_no_last_seen_when_absent(tmp_config: Config) -> None:
    """A database the bot never stamped has no last-seen value."""
    init_db(tmp_config.storage.db_path)

    assert read_snapshot(tmp_config, FROZEN_NOW).last_seen_at is None


def test_read_snapshot_defaults_the_stale_threshold(tmp_config: Config) -> None:
    """With no ``stale_minutes`` knob the snapshot uses the sensible default."""
    init_db(tmp_config.storage.db_path)

    snapshot = read_snapshot(tmp_config, FROZEN_NOW)

    assert snapshot.stale_after == timedelta(minutes=DEFAULT_STALE_MINUTES)


def test_read_snapshot_takes_the_stale_threshold_from_config(tmp_config: Config) -> None:
    """``[modes.heartbeat] stale_minutes`` reaches the snapshot."""
    config = dataclasses.replace(
        tmp_config,
        modes={"heartbeat": ModeConfig(settings={"stale_minutes": 5})},
    )
    init_db(config.storage.db_path)

    assert read_snapshot(config, FROZEN_NOW).stale_after == timedelta(minutes=5)
