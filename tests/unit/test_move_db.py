"""Offline tests for moving the live SQLite database out of the vault (LAG-1454).

Every test builds its own tiny database under ``tmp_path``; nothing touches the live DB.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from scripts import move_db as move_db_module
from scripts.move_db import MoveError, move_database, plan_move, verify_database


def _make_db(path: Path, tables: dict[str, int]) -> Path:
    """Create a WAL-mode database with ``rows`` rows in each named table, then close it."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL;")
    for table, rows in tables.items():
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, v TEXT)")
        conn.executemany(
            f"INSERT INTO {table} (v) VALUES (?)",
            [(f"{table}-{i}",) for i in range(rows)],
        )
    conn.commit()
    conn.close()
    return path


@pytest.mark.parametrize(
    "dest",
    [
        "/Users/a/Documents/Obsidian/Vault/babciobot.db",
        "/Users/a/Library/Mobile Documents/iCloud~md~obsidian/Documents/babciobot.db",
        "/Users/a/Library/Mobile Documents/com~apple~CloudDocs/babciobot.db",
    ],
)
def test_refuses_destination_inside_synced_folder(tmp_path: Path, dest: str) -> None:
    src = _make_db(tmp_path / "live.db", {"t": 1})
    with pytest.raises(MoveError, match="synced"):
        plan_move(src, Path(dest))
    assert src.is_file()
    assert not Path(dest).exists()


def test_refuses_to_overwrite_existing_destination(tmp_path: Path) -> None:
    src = _make_db(tmp_path / "live.db", {"t": 1})
    dest = tmp_path / "new.db"
    dest.write_bytes(b"keep me")
    with pytest.raises(MoveError, match="overwrite"):
        plan_move(src, dest)
    assert dest.read_bytes() == b"keep me"
    assert src.is_file()


def test_missing_source_raises(tmp_path: Path) -> None:
    with pytest.raises(MoveError, match="not found"):
        plan_move(tmp_path / "gone.db", tmp_path / "new.db")


def test_verify_rejects_wrong_row_counts(tmp_path: Path) -> None:
    db = _make_db(tmp_path / "copy.db", {"t": 2})
    with pytest.raises(MoveError, match="row counts"):
        verify_database(db, {"t": 3})


def test_verify_rejects_unreadable_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a sqlite database")
    with pytest.raises(MoveError, match="cannot read|integrity"):
        verify_database(bad, {})


def test_failed_verification_keeps_source_and_removes_copy(tmp_path: Path, monkeypatch) -> None:
    src = _make_db(tmp_path / "live.db", {"t": 2})
    dest = tmp_path / "new.db"

    def boom(path: Path, expected: dict[str, int]) -> None:
        raise MoveError("integrity check failed")

    monkeypatch.setattr(move_db_module, "verify_database", boom)
    with pytest.raises(MoveError, match="integrity"):
        move_database(src, dest)
    assert src.is_file()
    assert not dest.exists()
    assert not dest.with_name(dest.name + ".partial").exists()
