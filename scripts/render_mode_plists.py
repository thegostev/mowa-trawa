#!/usr/bin/env python3
"""Render one launchd calendar plist per scheduled, enabled mode (LAG-1431).

Reads config.toml, walks every group, and turns each enabled mode's ``schedule`` into a
``StartCalendarInterval`` job (Hour/Minute, plus launchd Weekday for weekly schedules).
Labels are ``com.babciobot.<mode>.<group>`` for explicit ``[groups.<slug>]`` groups and
``com.babciobot.<mode>`` for the legacy implicit ``main`` group. Disabled modes and modes
without a schedule are skipped. Print-only by default; ``--output-dir`` writes one
``<label>.plist`` per job and ``--dry-run`` prints what it would write.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from babciobot.config import WEEKDAYS, ModeSchedule, ScheduleKind

TEMPLATE_PATH = REPO_ROOT / "packaging" / "launchd" / "com.babciobot.mode.plist.template"
LABEL_PREFIX = "com.babciobot"


def label_for(mode: str, group: str | None = None) -> str:
    """Return the launchd label for one mode, with the group slug when given."""
    return f"{LABEL_PREFIX}.{mode}" if group is None else f"{LABEL_PREFIX}.{mode}.{group}"


def calendar_interval(schedule: ModeSchedule) -> dict[str, int]:
    """Turn a ModeSchedule into launchd StartCalendarInterval keys.

    launchd numbers weekdays 1-6 (Monday-Saturday) and 0 (or 7) for Sunday.
    """
    interval = {"Hour": schedule.hour, "Minute": schedule.minute}
    if schedule.kind is ScheduleKind.WEEKLY:
        if schedule.weekday not in WEEKDAYS:
            raise ValueError(f"weekly schedule has unknown weekday {schedule.weekday!r}")
        interval["Weekday"] = (WEEKDAYS.index(schedule.weekday) + 1) % 7
    return interval
