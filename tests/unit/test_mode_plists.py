"""Offline checks for the per-mode launchd calendar jobs (LAG-1431).

Nothing here installs or starts a job: plists are rendered from temp config files,
parsed with ``plistlib`` and, on macOS, checked read-only with ``plutil -lint``.
"""

from __future__ import annotations

from pathlib import Path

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
