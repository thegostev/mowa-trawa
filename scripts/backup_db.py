#!/usr/bin/env python3
"""Back up the live SQLite database, keep the newest copies, optionally copy one off-machine.

Run daily by the ``com.babciobot.backup`` launchd job (LAG-1221) and before every deploy.
Uses SQLite's online backup API, so a WAL-mode database that the bot is writing is copied
consistently; a plain ``cp`` of the ``.db`` file is not safe. Every copy is checked with
``PRAGMA integrity_check`` before it counts.

Exit codes: 0 = backup written (or dry run), 1 = backup failed.

Usage:
    .venv/bin/python scripts/backup_db.py --config config.toml
    .venv/bin/python scripts/backup_db.py --db ~/Projects/babciobot/data/babciobot.db --dry-run
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

# Run as `python scripts/backup_db.py` without installing: put repo root on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DEFAULT_DEST_DIR = Path("~/Projects/babciobot/backups")
DEFAULT_KEEP = 14
NAME_PREFIX = "babciobot-"
NAME_SUFFIX = ".db"
NAME_GLOB = f"{NAME_PREFIX}*{NAME_SUFFIX}"


class BackupError(RuntimeError):
    """A backup could not be written or did not pass its integrity check."""


def _log(message: str) -> None:
    """Print one timestamped line (scripts use print, not logging)."""
    print(f"{datetime.now(UTC).isoformat(timespec='seconds')} backup-db {message}", flush=True)


def backup_file_name(now: datetime) -> str:
    """Return the backup file name for ``now``: UTC, so names sort by time."""
    return f"{NAME_PREFIX}{now.astimezone(UTC):%Y%m%dT%H%M%SZ}{NAME_SUFFIX}"


def _integrity_ok(path: Path) -> bool:
    """Return True when ``PRAGMA integrity_check`` on ``path`` says ok."""
    conn = sqlite3.connect(path)
    try:
        return bool(conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    finally:
        conn.close()


def make_backup(db_path: Path, dest_dir: Path, now: datetime) -> Path:
    """Copy ``db_path`` into ``dest_dir`` with the online backup API and verify the copy.

    Raises:
        BackupError: if the source is missing, the target exists, or the copy is bad.
    """
    source = db_path.expanduser()
    if not source.is_file():
        raise BackupError(f"database not found: {source}")
    dest_dir = dest_dir.expanduser()
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / backup_file_name(now)
    if target.exists():
        raise BackupError(f"backup already exists: {target}")
    partial = target.with_suffix(".partial")
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(partial)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode = DELETE;")
        finally:
            dst.close()
    except sqlite3.Error as exc:
        partial.unlink(missing_ok=True)
        raise BackupError(f"backup of {source} failed: {exc}") from exc
    finally:
        src.close()
    if not _integrity_ok(partial):
        partial.unlink(missing_ok=True)
        raise BackupError(f"integrity check failed for the copy of {source}")
    partial.rename(target)
    target.chmod(0o600)
    return target


def prune(dest_dir: Path, keep: int, *, dry_run: bool = False) -> list[Path]:
    """Delete all but the newest ``keep`` backup files in ``dest_dir``; return what goes.

    Only files named like a backup are touched; anything else in the folder stays.
    """
    if keep < 1:
        raise ValueError("keep must be at least 1")
    backups = sorted(dest_dir.expanduser().glob(NAME_GLOB))
    old = backups[:-keep]
    if not dry_run:
        for path in old:
            path.unlink()
    return old


def copy_offsite(backup: Path, offsite_dir: Path, keep: int) -> Path:
    """Copy one backup into ``offsite_dir`` (another disk or a cloud folder) and prune there."""
    offsite_dir = offsite_dir.expanduser()
    offsite_dir.mkdir(parents=True, exist_ok=True)
    target = offsite_dir / backup.name
    shutil.copy2(backup, target)
    target.chmod(0o600)
    prune(offsite_dir, keep)
    return target


def _resolve_db(args: argparse.Namespace) -> Path:
    """Return the database path from ``--db`` or from ``[storage] db_path`` in the config."""
    if args.db:
        return Path(args.db).expanduser()
    from babciobot.config import load_config

    return load_config(args.config, load_secrets=False).storage.db_path


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Parse the command line; exactly one of --config / --db is required."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, help="config.toml; the DB is [storage] db_path.")
    source.add_argument("--db", type=Path, help="Database file to back up (skips the config).")
    parser.add_argument("--dest-dir", type=Path, default=DEFAULT_DEST_DIR)
    parser.add_argument("--keep", type=int, default=DEFAULT_KEEP, help="Newest copies to keep.")
    parser.add_argument("--offsite-dir", type=Path, help="Also copy the new backup here.")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan, write nothing.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run one backup; return the process exit code."""
    args = _parse_args(argv)
    now = datetime.now(UTC)
    try:
        db_path = _resolve_db(args)
        if args.dry_run:
            target = args.dest_dir.expanduser() / backup_file_name(now)
            _log(f"[dry-run] would back up {db_path} to {target}, keep {args.keep}")
            if args.offsite_dir:
                _log(f"[dry-run] would copy it to {args.offsite_dir.expanduser()}")
            return 0
        target = make_backup(db_path, args.dest_dir, now)
        _log(f"wrote {target} ({target.stat().st_size} bytes, integrity ok)")
        for old in prune(args.dest_dir, args.keep):
            _log(f"pruned {old}")
        if args.offsite_dir:
            _log(f"copied to {copy_offsite(target, args.offsite_dir, args.keep)}")
    except Exception as exc:  # noqa: BLE001 - any failure must give exit 1 and one log line
        _log(f"FAILED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
