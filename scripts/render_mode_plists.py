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

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from babciobot.config import (
    WEEKDAYS,
    Config,
    GroupConfig,
    ModeSchedule,
    ScheduleKind,
)

TEMPLATE_PATH = REPO_ROOT / "packaging" / "launchd" / "com.babciobot.mode.plist.template"
LABEL_PREFIX = "com.babciobot"
_PLACEHOLDER_LEFT = re.compile(r"__[A-Z_]+__")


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


def _schedule_comment(schedule: ModeSchedule) -> str:
    """Return a one-line plist comment naming the local run time."""
    hhmm = f"{schedule.hour:02d}:{schedule.minute:02d}"
    if schedule.kind is ScheduleKind.WEEKLY:
        return f"Weekly on {schedule.weekday} at {hhmm} local time."
    return f"Daily at {hhmm} local time."


def render_plist(
    *,
    label: str,
    mode: str,
    group: str,
    schedule: ModeSchedule,
    repo_root: Path = REPO_ROOT,
    log_dir: Path | None = None,
) -> str:
    """Render one mode-run launchd plist from the committed template.

    Raises:
        FileNotFoundError: if the template is missing.
        ValueError: if any ``__PLACEHOLDER__`` is left unreplaced.
    """
    root = repo_root.expanduser().resolve()
    logs = (log_dir.expanduser() if log_dir else root / "logs").resolve()
    interval = calendar_interval(schedule)
    weekday_line = ""
    if "Weekday" in interval:
        weekday_line = (
            f"\n        <key>Weekday</key>\n        <integer>{interval['Weekday']}</integer>"
        )
    text = TEMPLATE_PATH.read_text(encoding="utf-8")
    replacements = {
        "__LABEL__": escape(label),
        "__REPO_ROOT__": escape(str(root)),
        "__LOG_DIR__": escape(str(logs)),
        "__MODE__": escape(mode),
        "__GROUP__": escape(group),
        "__HOUR__": str(interval["Hour"]),
        "__MINUTE__": str(interval["Minute"]),
        "__WEEKDAY_LINE__": weekday_line,
        "__SCHEDULE_COMMENT__": escape(_schedule_comment(schedule)),
    }
    for token, value in replacements.items():
        text = text.replace(token, value)
    leftover = _PLACEHOLDER_LEFT.search(text)
    if leftover:
        raise ValueError(f"unrendered {leftover.group(0)} left in {TEMPLATE_PATH}")
    return text


@dataclass(frozen=True)
class ScheduledJob:
    """One rendered launchd job: its label, mode, group slug and plist text."""

    label: str
    mode: str
    group: str
    plist: str


def _groups_for(config: Config) -> list[tuple[str | None, GroupConfig]]:
    """Return ``(label_group, group)`` pairs: explicit groups, or the legacy one."""
    if config.groups:
        return [(slug, config.groups[slug]) for slug in sorted(config.groups)]
    return [(None, config.resolve_group(None))]


def render_jobs(
    config: Config,
    *,
    repo_root: Path = REPO_ROOT,
    log_dir: Path | None = None,
) -> list[ScheduledJob]:
    """Render one job per enabled, scheduled mode in every group, in stable order."""
    jobs: list[ScheduledJob] = []
    for label_group, group in _groups_for(config):
        effective = config.for_group(group)
        for mode_name in sorted(effective.modes):
            mode_cfg = effective.modes[mode_name]
            if not mode_cfg.enabled or mode_cfg.schedule is None:
                continue
            label = label_for(mode_name, label_group)
            plist = render_plist(
                label=label,
                mode=mode_name,
                group=group.slug,
                schedule=mode_cfg.schedule,
                repo_root=repo_root,
                log_dir=log_dir,
            )
            jobs.append(
                ScheduledJob(label=label, mode=mode_name, group=group.slug, plist=plist)
            )
    return jobs
