"""Tests that the storage docs name the DB location, the move and the restore path (LAG-1455)."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
STORAGE_DOC = REPO_ROOT / "docs" / "storage-db.md"
LAUNCHD_DOC = REPO_ROOT / "docs" / "launchd-service.md"
OLD_DB_PATH = "~/Projects/babciobot/data/babciobot.db"
NEW_DB_PATH = "~/Projects/babciobot/babciobot.db"
REQUIRED_DOC_PHRASES = (
    "~/Projects/babciobot/babciobot.db",
    "data/babciobot.db",
    "SQLite",
    "WAL",
    "synced",
    "launchctl bootout",
    "scripts/move_db.py",
    "--dry-run",
    "[storage]",
    "db_path",
    "bin/install-deploy-clone",
    "launchctl bootstrap",
    "/status",
)


def test_storage_doc_explains_location_and_ordered_move_steps() -> None:
    """The storage page gives the new DB path, the reason and the ordered human steps."""
    assert STORAGE_DOC.is_file(), "docs/storage-db.md is missing"
    text = STORAGE_DOC.read_text(encoding="utf-8")
    for phrase in REQUIRED_DOC_PHRASES:
        assert phrase in text, phrase


def test_storage_doc_orders_stop_before_move_before_restart() -> None:
    """The one-time move stops the bot, moves the DB, then restarts it."""
    text = STORAGE_DOC.read_text(encoding="utf-8")
    stop = text.index("launchctl bootout")
    move = text.index("scripts/move_db.py")
    restart = text.index("launchctl bootstrap")
    assert stop < move < restart


def test_launchd_restore_uses_the_new_db_path() -> None:
    """The launchd restore section points at the DB outside the vault, not the old path."""
    text = LAUNCHD_DOC.read_text(encoding="utf-8")
    assert OLD_DB_PATH not in text
    restore = text[text.index("Restore:") :]
    assert NEW_DB_PATH in restore
