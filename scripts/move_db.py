#!/usr/bin/env python3
"""Move the live SQLite database out of the synced vault with every row verified.

Copies with SQLite's online backup API (rows in ``-wal`` included), checks
``PRAGMA integrity_check`` and per-table row counts, then deletes the old ``.db``,
``-wal`` and ``-shm``. A synced destination or an existing file is refused.
``--dry-run`` only prints the plan.

Usage:
    .venv/bin/python scripts/move_db.py --source data/babciobot.db [--dest PATH] [--dry-run]
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# Run as `python scripts/move_db.py` without installing.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from babciobot.config import DEFAULT_DB_PATH, is_synced_path


class MoveError(RuntimeError):
    """The database was not moved, or the copy failed verification."""


@dataclass(frozen=True)
class MovePlan:
    """What a move will copy and remove, before any file is touched."""

    source: Path
    dest: Path
    remove: tuple[Path, ...]


@dataclass(frozen=True)
class MoveResult:
    """The verified per-table counts of a finished move and the files removed."""

    source: Path
    dest: Path
    row_counts: dict[str, int]
    removed: tuple[Path, ...]


def _log(message: str) -> None:
    """Print one timestamped line (scripts use print, not logging)."""
    print(f"{datetime.now(UTC).isoformat(timespec='seconds')} move-db {message}", flush=True)


def _absolute(path: Path) -> Path:
    """Return ``path`` expanded, absolute and resolved."""
    return path.expanduser().resolve()


def _sidecars(db_path: Path) -> tuple[Path, Path]:
    """Return the ``-wal`` and ``-shm`` files that sit next to ``db_path``."""
    return (db_path.with_name(db_path.name + "-wal"), db_path.with_name(db_path.name + "-shm"))


def _is_synced(path: Path) -> bool:
    """Return True when ``path`` or its resolved target sits in a synced folder."""
    expanded = path.expanduser()
    return is_synced_path(expanded) or is_synced_path(expanded.resolve())


def plan_move(source: Path, dest: Path) -> MovePlan:
    """Validate a move and return its plan without touching any file."""
    source, dest = _absolute(source), _absolute(dest)
    if not source.is_file():
        raise MoveError(f"source database not found: {source}")
    if _is_synced(dest):
        raise MoveError(f"refusing destination inside a synced folder: {dest}")
    for path in (dest, *_sidecars(dest)):
        if path.exists():
            raise MoveError(f"refusing to overwrite existing file: {path}")
    remove = tuple(path for path in (source, *_sidecars(source)) if path.exists())
    return MovePlan(source=source, dest=dest, remove=remove)


def _quote(name: str) -> str:
    """Quote a table name for use in SQL."""
    return '"' + name.replace('"', '""') + '"'


def _table_names(conn: sqlite3.Connection) -> list[str]:
    """Return the user table names in a database, sorted."""
    sql = "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    return [str(row[0]) for row in conn.execute(sql).fetchall()]


def _row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Return ``table name -> row count`` for every user table on ``conn``."""
    return {
        name: int(conn.execute(f"SELECT count(*) FROM {_quote(name)}").fetchone()[0])
        for name in _table_names(conn)
    }


def verify_database(path: Path, expected: dict[str, int]) -> None:
    """Check integrity, per-table row counts and that every row can be read."""
    try:
        conn = sqlite3.connect(path)
    except sqlite3.Error as exc:
        raise MoveError(f"cannot read {path}: {exc}") from exc
    try:
        integrity = [str(row[0]) for row in conn.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            raise MoveError(f"integrity check failed for {path}: {integrity}")
        counts = _row_counts(conn)
        if counts != expected:
            raise MoveError(f"row counts differ for {path}: expected {expected}, got {counts}")
        for name in counts:
            for _row in conn.execute(f"SELECT * FROM {_quote(name)}"):
                pass
    except sqlite3.Error as exc:
        raise MoveError(f"cannot read {path}: {exc}") from exc
    finally:
        conn.close()


def _copy_database(source: Path, dest: Path) -> dict[str, int]:
    """Copy ``source`` to ``dest`` with the online backup API; return source row counts."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    if partial.exists():
        raise MoveError(f"refusing to overwrite existing file: {partial}")
    try:
        src = sqlite3.connect(source)
    except sqlite3.Error as exc:
        raise MoveError(f"cannot open source {source}: {exc}") from exc
    try:
        counts = _row_counts(src)
        try:
            dst = sqlite3.connect(partial)
        except sqlite3.Error as exc:
            raise MoveError(f"cannot create {partial}: {exc}") from exc
        try:
            src.backup(dst)
        finally:
            dst.close()
        if dest.exists():
            raise MoveError(f"refusing to overwrite existing file: {dest}")
        partial.rename(dest)
    except sqlite3.Error as exc:
        raise MoveError(f"copy of {source} failed: {exc}") from exc
    finally:
        src.close()
        partial.unlink(missing_ok=True)
    return counts


def move_database(source: Path, dest: Path) -> MoveResult:
    """Validate, copy, verify every row, then delete the old database files."""
    plan = plan_move(source, dest)
    counts = _copy_database(plan.source, plan.dest)
    try:
        verify_database(plan.dest, counts)
    except MoveError:
        plan.dest.unlink(missing_ok=True)
        raise
    removed: list[Path] = []
    for path in (plan.source, *_sidecars(plan.source)):
        if path.exists():
            path.unlink()
            removed.append(path)
    return MoveResult(plan.source, plan.dest, counts, tuple(removed))


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, required=True, help="Old SQLite file to move out of the vault.")
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"New path outside the vault (default: {DEFAULT_DB_PATH}).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print the plan, change nothing.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Move the database or print the plan; return the process exit code."""
    args = _parse_args(argv)
    try:
        plan = plan_move(args.source, args.dest)
        if args.dry_run:
            remove = ", ".join(str(path) for path in plan.remove)
            _log(f"[dry-run] would copy {plan.source} to {plan.dest} (online backup, verified)")
            _log(f"[dry-run] would delete {remove}")
            _log("[dry-run] wrote nothing")
            return 0
        result = move_database(plan.source, plan.dest)
        rows = sum(result.row_counts.values())
        removed = ", ".join(str(path) for path in result.removed)
        _log(
            f"moved {result.source} to {result.dest} "
            f"({len(result.row_counts)} tables, {rows} rows verified); deleted {removed}"
        )
    except Exception as exc:  # noqa: BLE001 - any failure must give exit 1 and one log line
        _log(f"FAILED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
