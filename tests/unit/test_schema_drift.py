"""Schema drift guard: a fresh database must equal a migrated one.

The schema lives in two places: ``schema.py`` (the DDL ``init_db`` runs on an empty file)
and ``migrations.py`` (the frozen steps that bring an old file up to date). If someone edits
a table in ``schema.py`` and forgets the migration step, a fresh install and the live bot's
upgraded file silently diverge, and the bug shows up days later on the live data only.

This test replays every step from the frozen v3 snapshot (``fixtures/schema_v3.sql``) and
compares the result with a fresh ``init_db``: columns, indexes and foreign keys, table by
table. Column order is ignored, because ``ALTER TABLE ADD COLUMN`` always appends.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from babciobot.db import SCHEMA_VERSION, connect, init_db, schema_version

V3_SNAPSHOT = Path(__file__).parent / "fixtures" / "schema_v3.sql"
V3 = 3


def _shape(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return an order-free description of every user table, its indexes and foreign keys."""
    tables = [
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    shape: dict[str, Any] = {}
    for table in sorted(tables):
        columns = {
            (row["name"], row["type"].upper(), row["notnull"], row["dflt_value"], row["pk"])
            for row in conn.execute(f"PRAGMA table_info({table})")
        }
        foreign_keys = {
            (row["from"], row["table"], row["to"], row["on_delete"], row["on_update"])
            for row in conn.execute(f"PRAGMA foreign_key_list({table})")
        }
        indexes = {
            (row["name"], " ".join((row["sql"] or "").split()).replace("IF NOT EXISTS ", ""))
            for row in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ?",
                (table,),
            )
        }
        shape[table] = {"columns": columns, "foreign_keys": foreign_keys, "indexes": indexes}
    return shape


def _make_v3_from_snapshot(path: Path) -> None:
    """Create a database from the frozen v3 DDL and stamp it v3."""
    with connect(path) as conn:
        conn.executescript(V3_SNAPSHOT.read_text(encoding="utf-8"))
        conn.execute(f"PRAGMA user_version = {V3};")
        conn.commit()


def test_fresh_database_matches_migrated_database(tmp_path: Path) -> None:
    """init_db on an empty file and init_db on the v3 snapshot give the same schema."""
    fresh = tmp_path / "fresh.db"
    migrated = tmp_path / "migrated.db"
    init_db(fresh)
    _make_v3_from_snapshot(migrated)
    init_db(migrated)

    with connect(fresh) as fresh_conn, connect(migrated) as migrated_conn:
        assert schema_version(fresh_conn) == schema_version(migrated_conn) == SCHEMA_VERSION
        fresh_shape = _shape(fresh_conn)
        migrated_shape = _shape(migrated_conn)

    assert fresh_shape.keys() == migrated_shape.keys(), "table sets differ"
    for table, expected in fresh_shape.items():
        assert migrated_shape[table] == expected, (
            f"table {table!r}: schema.py and migrations.py disagree - add a migration step "
            "for the change instead of editing only schema.py"
        )


def test_v3_snapshot_is_really_v3(tmp_path: Path) -> None:
    """The snapshot must stay older than the code, or the migration test proves nothing."""
    db = tmp_path / "v3.db"
    _make_v3_from_snapshot(db)
    with connect(db) as conn:
        shape = _shape(conn)
    assert "error_reports" not in shape
    assert "group_slug" not in {column[0] for column in shape["materials"]["columns"]}
