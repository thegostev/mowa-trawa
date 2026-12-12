"""Offline tests for the daily SQLite backup (LAG-1221).

Every test builds its own tiny WAL database under ``tmp_path``; nothing touches the live DB.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts.backup_db import (
    BackupError,
    backup_file_name,
    copy_offsite,
    main,
    make_backup,
    prune,
)

NOW = datetime(2026, 12, 12, 4, 10, 0, tzinfo=UTC)


def _make_db(path: Path, rows: int = 3) -> Path:
    """Create a small WAL-mode database with ``rows`` rows that are still in the WAL."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t (v) VALUES (?)", [(f"row{i}",) for i in range(rows)])
    conn.commit()
    conn.close()
    return path


def _count(path: Path) -> int:
    """Return the row count of table ``t`` in the database at ``path``."""
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("SELECT count(*) FROM t").fetchone()[0])
    finally:
        conn.close()


def test_backup_file_name_is_utc_and_sortable():
    assert backup_file_name(NOW) == "babciobot-20261212T041000Z.db"


def test_make_backup_copies_all_rows_including_wal(tmp_path):
    db = _make_db(tmp_path / "live.db", rows=5)
    out = make_backup(db, tmp_path / "backups", NOW)
    assert out == tmp_path / "backups" / "babciobot-20261212T041000Z.db"
    assert _count(out) == 5
    # The copy stands alone: no WAL or journal files next to it.
    assert sorted(p.name for p in out.parent.iterdir()) == [out.name]


def test_make_backup_missing_db_raises(tmp_path):
    with pytest.raises(BackupError, match="not found"):
        make_backup(tmp_path / "nope.db", tmp_path / "backups", NOW)


def test_make_backup_refuses_to_overwrite(tmp_path):
    db = _make_db(tmp_path / "live.db")
    make_backup(db, tmp_path / "backups", NOW)
    with pytest.raises(BackupError, match="exists"):
        make_backup(db, tmp_path / "backups", NOW)


def test_prune_keeps_newest_and_ignores_other_files(tmp_path):
    for day in range(1, 6):
        (tmp_path / f"babciobot-202612{day:02d}T041000Z.db").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("keep me")
    removed = prune(tmp_path, keep=2)
    assert [p.name for p in removed] == [
        "babciobot-20261201T041000Z.db",
        "babciobot-20261202T041000Z.db",
        "babciobot-20261203T041000Z.db",
    ]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "babciobot-20261204T041000Z.db",
        "babciobot-20261205T041000Z.db",
        "notes.txt",
    ]


def test_prune_dry_run_removes_nothing(tmp_path):
    for day in range(1, 4):
        (tmp_path / f"babciobot-202612{day:02d}T041000Z.db").write_bytes(b"x")
    removed = prune(tmp_path, keep=1, dry_run=True)
    assert len(removed) == 2
    assert len(list(tmp_path.iterdir())) == 3


def test_prune_rejects_keep_below_one(tmp_path):
    with pytest.raises(ValueError):
        prune(tmp_path, keep=0)


def test_copy_offsite_copies_and_prunes(tmp_path):
    db = _make_db(tmp_path / "live.db")
    backup = make_backup(db, tmp_path / "backups", NOW)
    offsite = tmp_path / "offsite"
    out = copy_offsite(backup, offsite, keep=14)
    assert out == offsite / backup.name
    assert _count(out) == _count(backup)


def test_main_dry_run_writes_nothing(tmp_path, capsys):
    db = _make_db(tmp_path / "live.db")
    dest = tmp_path / "backups"
    code = main(["--db", str(db), "--dest-dir", str(dest), "--dry-run"])
    assert code == 0
    assert not dest.exists()
    assert "[dry-run]" in capsys.readouterr().out


def test_main_real_run_and_missing_db_exit_codes(tmp_path):
    db = _make_db(tmp_path / "live.db")
    dest = tmp_path / "backups"
    assert main(["--db", str(db), "--dest-dir", str(dest), "--keep", "3"]) == 0
    assert len(list(dest.glob("babciobot-*.db"))) == 1
    assert main(["--db", str(tmp_path / "gone.db"), "--dest-dir", str(dest)]) == 1


def test_main_needs_db_or_config(tmp_path):
    with pytest.raises(SystemExit):
        main(["--dest-dir", str(tmp_path)])
