"""Offline checks for the per-mode launchd calendar jobs (LAG-1431).

Nothing here installs or starts a job: plists are rendered from temp config files,
parsed with ``plistlib`` and, on macOS, checked read-only with ``plutil -lint``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from babciobot.config import ModeSchedule, ScheduleKind
from scripts.render_mode_plists import calendar_interval, label_for

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_PATH = (
    REPO_ROOT / "packaging" / "launchd" / "com.babciobot.mode.plist.template"
)


def test_template_has_placeholders_and_no_keep_alive():
    text = TEMPLATE_PATH.read_text(encoding="utf-8")
    for placeholder in (
        "__LABEL__",
        "__REPO_ROOT__",
        "__MODE__",
        "__GROUP__",
        "__HOUR__",
        "__MINUTE__",
        "__WEEKDAY_LINE__",
        "__LOG_DIR__",
    ):
        assert placeholder in text
    assert "KeepAlive" not in text
    assert "RunAtLoad" not in text


def test_label_without_group_is_the_legacy_bare_form():
    assert label_for("flashcards") == "com.babciobot.flashcards"


def test_label_includes_the_group_slug_when_given():
    assert label_for("flashcards", "ania-piotr") == "com.babciobot.flashcards.ania-piotr"


def test_daily_calendar_interval_is_hour_and_minute():
    schedule = ModeSchedule(kind=ScheduleKind.DAILY, weekday=None, hour=7, minute=30)
    assert calendar_interval(schedule) == {"Hour": 7, "Minute": 30}


@pytest.mark.parametrize(
    ("weekday", "launchd_weekday"),
    [("mon", 1), ("tue", 2), ("wed", 3), ("thu", 4), ("fri", 5), ("sat", 6), ("sun", 0)],
)
def test_weekly_calendar_interval_adds_the_launchd_weekday(weekday, launchd_weekday):
    schedule = ModeSchedule(
        kind=ScheduleKind.WEEKLY, weekday=weekday, hour=19, minute=0
    )
    assert calendar_interval(schedule) == {
        "Hour": 19,
        "Minute": 0,
        "Weekday": launchd_weekday,
    }
