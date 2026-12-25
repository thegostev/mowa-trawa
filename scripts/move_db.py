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

import sys
from dataclasses import dataclass
from pathlib import Path

# Run as `python scripts/move_db.py` without installing.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from babciobot.config import is_synced_path


class MoveError(RuntimeError):
    """The database was not moved, or the copy failed verification."""


@dataclass(frozen=True)
class MovePlan:
    """What a move will copy and remove, before any file is touched."""

    source: Path
    dest: Path
    remove: tuple[Path, ...]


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
