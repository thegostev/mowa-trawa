"""Offline checks for the daily-backup launchd plist (LAG-1221). Never installs anything."""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.render_backup_plist import LABEL, TEMPLATE_PATH, main, render

REPO_ROOT = Path(__file__).resolve().parents[2]


def _plist() -> dict[str, object]:
    """Render the template for this checkout and parse it."""
    return plistlib.loads(render(REPO_ROOT).encode("utf-8"))


def test_label_and_entry_point():
    plist = _plist()
    assert plist["Label"] == LABEL
    assert TEMPLATE_PATH.name == f"{LABEL}.plist.template"
    assert plist["ProgramArguments"] == [
        f"{REPO_ROOT}/.venv/bin/python",
        f"{REPO_ROOT}/scripts/backup_db.py",
        "--config",
        f"{REPO_ROOT}/config.toml",
    ]
    assert (REPO_ROOT / "scripts" / "backup_db.py").is_file()


def test_runs_daily_and_never_keeps_alive():
    plist = _plist()
    assert plist["StartCalendarInterval"] == {"Hour": 4, "Minute": 10}
    assert "KeepAlive" not in plist
    assert "RunAtLoad" not in plist


def test_main_prints_the_plist(capsys):
    assert main(["--repo-root", str(REPO_ROOT)]) == 0
    assert f"<string>{LABEL}</string>" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("plutil"), reason="macOS only")
def test_plutil_lint(tmp_path):
    target = tmp_path / f"{LABEL}.plist"
    target.write_text(render(REPO_ROOT), encoding="utf-8")
    subprocess.run(["plutil", "-lint", str(target)], check=True, capture_output=True)
