"""Offline tests for moving the live SQLite database out of the vault (LAG-1454).

Every test builds its own tiny database under ``tmp_path``; nothing touches the live DB.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from scripts import move_db as move_db_module
from scripts.move_db import MoveError, main, move_database, plan_move, verify_database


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


def _open_wal_with_pending_rows(path: Path, tables: dict[str, int]) -> sqlite3.Connection:
    """Create a WAL database and keep a connection open so rows sit only in ``-wal``."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA wal_autocheckpoint = 0;")
    for table, rows in tables.items():
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, v TEXT)")
        conn.executemany(
            f"INSERT INTO {table} (v) VALUES (?)",
            [(f"{table}-{i}",) for i in range(rows)],
        )
    conn.commit()
    return conn


def _all_rows(path: Path) -> dict[str, list[str]]:
    """Reopen ``path`` and return every row's ``v`` value per table."""
    conn = sqlite3.connect(path)
    try:
        names = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {
            name: [str(row[0]) for row in conn.execute(f"SELECT v FROM {name} ORDER BY id")]
            for name in names
        }
    finally:
        conn.close()


def test_moves_db_and_verifies_every_row_including_wal(tmp_path: Path) -> None:
    src = tmp_path / "vault" / "babciobot.db"
    src.parent.mkdir()
    live = _open_wal_with_pending_rows(src, {"learners": 2, "messages": 4})
    try:
        assert src.with_name(src.name + "-wal").exists()
        assert src.with_name(src.name + "-shm").exists()
        dest = tmp_path / "outside" / "babciobot.db"
        result = move_database(src, dest)
    finally:
        live.close()

    assert result.row_counts == {"learners": 2, "messages": 4}
    assert result.dest == dest
    assert dest.is_file()
    for suffix in ("", "-wal", "-shm"):
        assert not src.with_name(src.name + suffix).exists()

    # Reopening the new file after the move reads every row: a restart keeps all rows.
    assert _all_rows(dest) == {
        "learners": ["learners-0", "learners-1"],
        "messages": ["messages-0", "messages-1", "messages-2", "messages-3"],
    }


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


def test_dry_run_prints_plan_and_changes_nothing(tmp_path: Path, capsys) -> None:
    src = _make_db(tmp_path / "live.db", {"t": 2})
    dest = tmp_path / "outside" / "new.db"
    before = src.read_bytes()
    code = main(["--source", str(src), "--dest", str(dest), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0
    assert "[dry-run]" in out
    assert str(src) in out
    assert str(dest) in out
    assert src.read_bytes() == before
    assert not dest.exists()
    assert not dest.parent.exists()


def test_main_moves_database_and_exits_zero(tmp_path: Path, capsys) -> None:
    src = _make_db(tmp_path / "live.db", {"t": 2})
    dest = tmp_path / "outside" / "new.db"
    assert main(["--source", str(src), "--dest", str(dest)]) == 0
    assert dest.is_file()
    assert not src.exists()
    out = capsys.readouterr().out
    assert "moved" in out
    assert "2 rows verified" in out
    assert _all_rows(dest) == {"t": ["t-0", "t-1"]}


def test_main_refuses_synced_dest_with_exit_one(tmp_path: Path, capsys) -> None:
    src = _make_db(tmp_path / "live.db", {"t": 1})
    dest = Path("/Users/a/Documents/Obsidian/Vault/babciobot.db")
    assert main(["--source", str(src), "--dest", str(dest)]) == 1
    assert src.is_file()
    assert "FAILED" in capsys.readouterr().out
