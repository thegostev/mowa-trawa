"""Tests that the scheduling docs describe launchd calendar jobs (LAG-1432)."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEDULING_DOC = REPO_ROOT / "docs" / "scheduling-modes.md"
ADR = REPO_ROOT / "docs" / "adr" / "0001-modes-run-from-an-outside-scheduler.md"
NO_SHORTCUTS_FILES = (
    SCHEDULING_DOC,
    ADR,
    REPO_ROOT / "docs" / "launchd-service.md",
    REPO_ROOT / "CONTEXT.md",
    REPO_ROOT / "babciobot" / "cli" / "run_mode.py",
    REPO_ROOT / "bin" / "run-mode",
    REPO_ROOT / "README.md",
    REPO_ROOT / "docs" / "prd" / "0001-telc-training-marketplace.md",
    REPO_ROOT / "config.example.toml",
    REPO_ROOT / "bin" / "install-deploy-clone",
)
REQUIRED_DOC_PHRASES = (
    "make schedule-plists",
    "make schedule-install-help",
    "scripts/render_mode_plists.py",
    "plutil -lint",
    "launchctl bootstrap",
    "launchctl bootout",
    "logs/run-mode.log",
    "FAILED",
    "schedule = \"daily",
)


def test_scheduling_doc_covers_launchd_render_install_verify_and_failure() -> None:
    """The scheduling page names the renderer, install steps, logs and failure path."""
    text = SCHEDULING_DOC.read_text(encoding="utf-8")
    assert "launchd" in text
    for phrase in REQUIRED_DOC_PHRASES:
        assert phrase in text, phrase


def test_adr_0001_records_the_launchd_amendment() -> None:
    """ADR 0001 keeps scheduling outside the bot and names launchd as the scheduler."""
    text = ADR.read_text(encoding="utf-8")
    assert "Status: accepted" in text
    assert "amend" in text.lower()
    assert "launchd" in text
    assert "config.toml" in text


def test_scheduler_docs_and_comments_no_longer_name_shortcuts() -> None:
    """The listed docs and comments describe launchd, never Apple Shortcuts."""
    for path in NO_SHORTCUTS_FILES:
        text = path.read_text(encoding="utf-8")
        assert "shortcut" not in text.lower(), path.relative_to(REPO_ROOT)
