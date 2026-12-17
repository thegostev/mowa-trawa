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

import argparse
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
    ConfigError,
    GroupConfig,
    ModeSchedule,
    ScheduleKind,
    load_config,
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


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command-line flags."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--config",
        type=Path,
        default=REPO_ROOT / "config.toml",
        help="Path to config.toml (default: <repo>/config.toml).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Checkout path to bake into the plists (default: this repo).",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="Directory for launchd stdout/stderr logs (default: <repo-root>/logs).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Write <label>.plist per job here instead of printing them.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="With --output-dir, print the targets and plists instead of writing.",
    )
    parser.add_argument(
        "--install-help",
        action="store_true",
        help="Print the human install commands for the rendered jobs; runs none.",
    )
    return parser.parse_args(argv)


def install_help(jobs: list[ScheduledJob], config_path: Path) -> str:
    """Return the human install commands for ``jobs``; never runs or writes anything."""
    if not jobs:
        return f"No enabled modes have a schedule in {config_path}; nothing to install.\n"
    lines = [
        "One-time install (human; runs none of these):",
        "  mkdir -p logs ~/Library/LaunchAgents",
        "  .venv/bin/python scripts/render_mode_plists.py "
        f"--config {config_path} --output-dir ~/Library/LaunchAgents",
    ]
    for job in jobs:
        target = f"~/Library/LaunchAgents/{job.label}.plist"
        lines.append(f"  plutil -lint {target}")
        lines.append(f"  launchctl bootstrap gui/$(id -u) {target}")
    lines.append("Reload after changing config.toml (repeat per label):")
    for job in jobs:
        lines.append(f"  launchctl bootout gui/$(id -u)/{job.label} 2>/dev/null || true")
        lines.append(
            f"  launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/{job.label}.plist"
        )
    return "\n".join(lines) + "\n"


def _emit(jobs: list[ScheduledJob], *, output_dir: Path | None, dry_run: bool) -> None:
    """Print every plist, or write ``<output_dir>/<label>.plist`` (dry-run prints)."""
    if output_dir is not None and not dry_run:
        target_dir = output_dir.expanduser().resolve()
        if jobs:
            target_dir.mkdir(parents=True, exist_ok=True)
        for job in jobs:
            target = target_dir / f"{job.label}.plist"
            target.write_text(job.plist, encoding="utf-8")
            print(f"wrote {target}", file=sys.stderr)
        return
    if output_dir is not None:
        target_dir = output_dir.expanduser().resolve()
        for job in jobs:
            print(
                f"[dry-run] would write {target_dir / f'{job.label}.plist'}",
                file=sys.stderr,
            )
    for index, job in enumerate(jobs):
        if index:
            print()
        sys.stdout.write(job.plist)


def main(argv: list[str] | None = None) -> int:
    """Print or write the rendered plists, or explain why config could not be read."""
    args = _parse_args(argv)
    try:
        config = load_config(args.config, load_secrets=False)
        jobs = render_jobs(config, repo_root=args.repo_root, log_dir=args.log_dir)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except (FileNotFoundError, ValueError) as exc:
        print(f"render error: {exc}", file=sys.stderr)
        return 2
    if args.install_help:
        sys.stdout.write(install_help(jobs, args.config))
        return 0
    _emit(jobs, output_dir=args.output_dir, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
