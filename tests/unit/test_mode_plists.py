"""Offline checks for the per-mode launchd calendar jobs (LAG-1431).

Nothing here installs or starts a job: plists are rendered from temp config files,
parsed with ``plistlib`` and, on macOS, checked read-only with ``plutil -lint``.
"""

from __future__ import annotations

import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from babciobot.config import ModeSchedule, ScheduleKind, load_config
from scripts.render_mode_plists import (
    calendar_interval,
    label_for,
    main,
    render_jobs,
    render_plist,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MINIMAL_LLM = (
    "[llm]\nbase_url='x'\ntimeout_seconds=1\nmax_retries=0\nretry_backoff_seconds=0.0\n"
)


def _write_config(tmp_path: Path, body: str) -> Path:
    """Write a valid config with the given tables into tmp_path and return its path."""
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL_LLM + body, encoding="utf-8")
    return path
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


def _daily(hour: int = 7, minute: int = 30) -> ModeSchedule:
    return ModeSchedule(kind=ScheduleKind.DAILY, weekday=None, hour=hour, minute=minute)


def _weekly(weekday: str = "sun", hour: int = 19, minute: int = 0) -> ModeSchedule:
    return ModeSchedule(kind=ScheduleKind.WEEKLY, weekday=weekday, hour=hour, minute=minute)


def test_render_daily_plist_runs_run_mode_for_the_group():
    label = "com.babciobot.flashcards.ania-piotr"
    text = render_plist(
        label=label,
        mode="flashcards",
        group="ania-piotr",
        schedule=_daily(),
        repo_root=REPO_ROOT,
    )
    plist = plistlib.loads(text.encode("utf-8"))

    assert plist["Label"] == label
    assert plist["ProgramArguments"] == [
        f"{REPO_ROOT}/bin/run-mode",
        "flashcards",
        "--group",
        "ania-piotr",
    ]
    assert plist["WorkingDirectory"] == str(REPO_ROOT)
    assert plist["StartCalendarInterval"] == {"Hour": 7, "Minute": 30}
    assert plist["StandardOutPath"] == f"{REPO_ROOT}/logs/{label}.out.log"
    assert plist["StandardErrorPath"] == f"{REPO_ROOT}/logs/{label}.err.log"
    assert "KeepAlive" not in plist
    assert "RunAtLoad" not in plist
    assert not re.search(r"__[A-Z_]+__", text)


def test_render_weekly_plist_adds_weekday(tmp_path):
    text = render_plist(
        label="com.babciobot.heartbeat.ania-piotr",
        mode="heartbeat",
        group="ania-piotr",
        schedule=_weekly(),
        repo_root=REPO_ROOT,
        log_dir=tmp_path,
    )
    plist = plistlib.loads(text.encode("utf-8"))

    assert plist["StartCalendarInterval"] == {"Hour": 19, "Minute": 0, "Weekday": 0}
    assert plist["StandardOutPath"] == f"{tmp_path}/{plist['Label']}.out.log"


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("plutil"), reason="macOS only")
def test_plutil_lint_accepts_the_rendered_plist(tmp_path):
    target = tmp_path / "mode.plist"
    target.write_text(
        render_plist(
            label="com.babciobot.flashcards.ania-piotr",
            mode="flashcards",
            group="ania-piotr",
            schedule=_daily(),
            repo_root=REPO_ROOT,
        ),
        encoding="utf-8",
    )
    subprocess.run(["plutil", "-lint", str(target)], check=True, capture_output=True)


def test_jobs_skip_disabled_and_unscheduled_modes(tmp_path):
    config = load_config(
        _write_config(
            tmp_path,
            "[groups.ania-piotr]\n"
            "[modes.flashcards]\nenabled = true\nschedule = 'daily 07:30'\n"
            "[modes.heartbeat]\nenabled = true\nschedule = 'weekly sun 19:00'\n"
            "[modes.picture]\nenabled = false\nschedule = 'daily 12:00'\n"
            "[modes.template]\nenabled = true\n",
        ),
        load_secrets=False,
    )

    jobs = render_jobs(config, repo_root=REPO_ROOT)

    assert [job.label for job in jobs] == [
        "com.babciobot.flashcards.ania-piotr",
        "com.babciobot.heartbeat.ania-piotr",
    ]
    assert [job.mode for job in jobs] == ["flashcards", "heartbeat"]
    assert all(job.group == "ania-piotr" for job in jobs)
    flashcard_plist = plistlib.loads(jobs[0].plist.encode("utf-8"))
    heartbeat_plist = plistlib.loads(jobs[1].plist.encode("utf-8"))
    assert flashcard_plist["ProgramArguments"] == [
        f"{REPO_ROOT}/bin/run-mode",
        "flashcards",
        "--group",
        "ania-piotr",
    ]
    assert flashcard_plist["StartCalendarInterval"] == {"Hour": 7, "Minute": 30}
    assert heartbeat_plist["StartCalendarInterval"] == {
        "Hour": 19,
        "Minute": 0,
        "Weekday": 0,
    }


def test_group_override_moves_the_schedule_and_group_disable_skips(tmp_path):
    config = load_config(
        _write_config(
            tmp_path,
            "[groups.ania-piotr]\n"
            "[groups.ania-piotr.modes.flashcards]\nschedule = 'weekly fri 19:45'\n"
            "[groups.piotr]\n"
            "[groups.piotr.modes.flashcards]\nenabled = false\n"
            "[modes.flashcards]\nschedule = 'daily 07:30'\n",
        ),
        load_secrets=False,
    )

    jobs = render_jobs(config, repo_root=REPO_ROOT)

    assert [job.label for job in jobs] == ["com.babciobot.flashcards.ania-piotr"]
    plist = plistlib.loads(jobs[0].plist.encode("utf-8"))
    assert plist["StartCalendarInterval"] == {"Hour": 19, "Minute": 45, "Weekday": 5}
    assert jobs[0].group == "ania-piotr"


def test_group_can_enable_a_globally_disabled_mode(tmp_path):
    config = load_config(
        _write_config(
            tmp_path,
            "[modes.picture]\nenabled = false\nschedule = 'daily 18:00'\n"
            "[groups.g]\n[groups.g.modes.picture]\nenabled = true\n",
        ),
        load_secrets=False,
    )

    jobs = render_jobs(config, repo_root=REPO_ROOT)

    assert [job.label for job in jobs] == ["com.babciobot.picture.g"]
    plist = plistlib.loads(jobs[0].plist.encode("utf-8"))
    assert plist["ProgramArguments"][-2:] == ["--group", "g"]


def test_legacy_config_uses_bare_label_and_main_group(tmp_path):
    config = load_config(
        _write_config(tmp_path, "[modes.flashcards]\nschedule = 'daily 07:30'\n"),
        load_secrets=False,
    )

    jobs = render_jobs(config, repo_root=REPO_ROOT)

    assert [job.label for job in jobs] == ["com.babciobot.flashcards"]
    plist = plistlib.loads(jobs[0].plist.encode("utf-8"))
    assert plist["ProgramArguments"] == [
        f"{REPO_ROOT}/bin/run-mode",
        "flashcards",
        "--group",
        "main",
    ]


def test_shipped_example_config_renders_its_scheduled_modes():
    config = load_config(REPO_ROOT / "config.example.toml", load_secrets=False)

    jobs = render_jobs(config, repo_root=REPO_ROOT)

    assert [job.label for job in jobs] == [
        "com.babciobot.flashcards.ania-piotr",
        "com.babciobot.heartbeat.ania-piotr",
    ]


def test_main_prints_every_enabled_scheduled_plist(tmp_path, capsys):
    config_path = _write_config(
        tmp_path,
        "[groups.g]\n"
        "[modes.flashcards]\nschedule = 'daily 07:30'\n"
        "[modes.picture]\nenabled = false\nschedule = 'daily 12:00'\n",
    )

    exit_code = main(["--config", str(config_path), "--repo-root", str(REPO_ROOT)])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "<string>com.babciobot.flashcards.g</string>" in out
    assert "com.babciobot.picture.g" not in out
    assert "<integer>7</integer>" in out


def test_main_missing_config_exits_2_with_message(tmp_path, capsys):
    assert main(["--config", str(tmp_path / "nope.toml")]) == 2
    assert "config error" in capsys.readouterr().err


def _two_mode_config(tmp_path: Path) -> Path:
    return _write_config(
        tmp_path,
        "[groups.g]\n"
        "[modes.flashcards]\nschedule = 'daily 07:30'\n"
        "[modes.heartbeat]\nschedule = 'weekly sun 19:00'\n",
    )


def test_main_output_dir_writes_one_plist_per_job(tmp_path, capsys):
    config_path = _two_mode_config(tmp_path)
    out_dir = tmp_path / "agents"

    code = main(
        [
            "--config",
            str(config_path),
            "--repo-root",
            str(REPO_ROOT),
            "--output-dir",
            str(out_dir),
        ]
    )

    assert code == 0
    assert sorted(path.name for path in out_dir.iterdir()) == [
        "com.babciobot.flashcards.g.plist",
        "com.babciobot.heartbeat.g.plist",
    ]
    plist = plistlib.loads((out_dir / "com.babciobot.flashcards.g.plist").read_bytes())
    assert plist["Label"] == "com.babciobot.flashcards.g"
    assert "com.babciobot.flashcards.g.plist" in capsys.readouterr().err


def test_main_dry_run_with_output_dir_writes_nothing(tmp_path, capsys):
    config_path = _two_mode_config(tmp_path)
    out_dir = tmp_path / "agents"

    code = main(
        [
            "--config",
            str(config_path),
            "--repo-root",
            str(REPO_ROOT),
            "--output-dir",
            str(out_dir),
            "--dry-run",
        ]
    )

    assert code == 0
    assert not out_dir.exists()
    captured = capsys.readouterr()
    assert "[dry-run] would write" in captured.err
    assert "com.babciobot.flashcards.g" in captured.out


def test_install_help_prints_commands_and_writes_nothing(tmp_path, capsys):
    config_path = _two_mode_config(tmp_path)
    out_dir = tmp_path / "agents"

    code = main(
        [
            "--config",
            str(config_path),
            "--output-dir",
            str(out_dir),
            "--install-help",
        ]
    )

    assert code == 0
    assert not out_dir.exists()
    out = capsys.readouterr().out
    for label in ("com.babciobot.flashcards.g", "com.babciobot.heartbeat.g"):
        target = f"~/Library/LaunchAgents/{label}.plist"
        assert f"plutil -lint {target}" in out
        assert f"launchctl bootstrap gui/$(id -u) {target}" in out


def test_install_help_says_nothing_to_install_without_jobs(tmp_path, capsys):
    config_path = _write_config(
        tmp_path, "[modes.flashcards]\nenabled = false\nschedule = 'daily 07:30'\n"
    )

    assert main(["--config", str(config_path), "--install-help"]) == 0
    assert "nothing to install" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("target", "expected_flag"),
    [("schedule-plists", "--config config.toml"), ("schedule-install-help", "--install-help")],
)
def test_makefile_exposes_the_print_only_schedule_targets(target, expected_flag):
    make = shutil.which("make")
    assert make is not None

    result = subprocess.run(
        [make, "-n", target], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stderr
    assert "scripts/render_mode_plists.py" in result.stdout
    assert expected_flag in result.stdout
