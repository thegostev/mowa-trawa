"""Tests for the exam-date countdown helper."""

from __future__ import annotations

from datetime import UTC, date, datetime

from babciobot.coach.exam import days_left

EXAM = date(2027, 1, 22)


def test_unset_exam_date_returns_none() -> None:
    assert days_left(datetime(2026, 12, 10, 12, 0, tzinfo=UTC), None) is None


def test_exam_today_is_zero_even_late_in_the_day() -> None:
    """The count is calendar days, so the time of day never moves it."""
    now = datetime(2027, 1, 22, 23, 59, tzinfo=UTC)
    assert days_left(now, EXAM) == 0


def test_exam_tomorrow_is_one_even_just_after_midnight() -> None:
    now = datetime(2027, 1, 21, 0, 1, tzinfo=UTC)
    assert days_left(now, EXAM) == 1


def test_past_exam_returns_a_negative_count() -> None:
    """A negative value lets the caller tell the exam has passed; it is not clamped."""
    now = datetime(2027, 1, 23, 8, 0, tzinfo=UTC)
    assert days_left(now, EXAM) == -1


def test_far_future_count() -> None:
    now = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)
    assert days_left(now, EXAM) == 43


def test_aware_instant_uses_its_own_date_component() -> None:
    now = datetime(2027, 1, 22, 0, 30, tzinfo=UTC)
    assert days_left(now, EXAM) == 0
