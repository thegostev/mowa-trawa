"""Offline checks for the launchd plist (LAG-261).

Never bootstraps or starts anything: the plist is rendered into a temp path, parsed with
``plistlib``, and — on macOS — passed to the read-only ``plutil -lint``.
"""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.render_launchd_plist import LABEL, TEMPLATE_PATH, main, render

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_LOG_FILES = ("logs/launchd.out.log", "logs/launchd.err.log")


def _rendered_plist() -> dict[str, object]:
    """Render the template for this checkout and return it parsed as a dict."""
    return plistlib.loads(render(REPO_ROOT).encode("utf-8"))


def test_template_exists():
    assert TEMPLATE_PATH.is_file()
    assert TEMPLATE_PATH.name == f"{LABEL}.plist.template"


def test_label_and_program_arguments_are_absolute():
    plist = _rendered_plist()
    assert plist["Label"] == LABEL
    args = plist["ProgramArguments"]
    assert args == [
        "/usr/bin/caffeinate",
        "-i",
        f"{REPO_ROOT}/.venv/bin/python",
        f"{REPO_ROOT}/scripts/run_bot.py",
        "--config",
        f"{REPO_ROOT}/config.toml",
    ]
    assert plist["WorkingDirectory"] == str(REPO_ROOT)
    # The entry point the arguments name really is in the repo.
    assert (REPO_ROOT / "scripts" / "run_bot.py").is_file()


def test_starts_at_load_and_restarts_only_after_a_crash():
    plist = _rendered_plist()
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert plist["ThrottleInterval"] == 30


def test_logs_go_to_files_under_logs():
    plist = _rendered_plist()
    for key, relative in zip(
        ("StandardOutPath", "StandardErrorPath"), EXPECTED_LOG_FILES, strict=True
    ):
        assert plist[key] == f"{REPO_ROOT}/{relative}"


def test_process_is_exempt_from_app_nap():
    """LAG-1223: a Background job on framework Python froze while the screen was locked (LAG-694)."""
    plist = _rendered_plist()
    assert plist["ProcessType"] == "Interactive"
    assert plist["ProgramArguments"][:2] == ["/usr/bin/caffeinate", "-i"]


def test_environment_carries_no_secrets():
    plist = _rendered_plist()
    env = plist["EnvironmentVariables"]
    assert set(env) == {"PATH", "LANG", "PYTHONUNBUFFERED"}
    assert "/usr/bin" in env["PATH"]
    assert all(not key.upper().endswith(("TOKEN", "KEY")) for key in env)


@pytest.mark.skipif(sys.platform != "darwin", reason="plutil ships with macOS")
def test_plutil_lint_accepts_the_rendered_plist(tmp_path: Path):
    plutil = shutil.which("plutil")
    if plutil is None:
        pytest.skip("plutil not available")
    target = tmp_path / f"{LABEL}.plist"
    target.write_text(render(REPO_ROOT), encoding="utf-8")

    result = subprocess.run(
        [plutil, "-lint", str(target)], capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_output_and_dry_run_behave(tmp_path: Path):
    target = tmp_path / "agents" / f"{LABEL}.plist"
    assert main(["--output", str(target), "--dry-run"]) == 0
    assert not target.exists()

    assert main(["--output", str(target)]) == 0
    assert plistlib.loads(target.read_bytes())["Label"] == LABEL
