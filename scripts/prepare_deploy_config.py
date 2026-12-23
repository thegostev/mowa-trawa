#!/usr/bin/env python3
"""Copy the live config.toml into the deploy clone with paths moved out (LAG-1215, LAG-1453).

The deploy clone runs the bot outside the synced vault. Its config is the vault clone's
``config.toml`` with two changes: ``[logs] dir`` points at ``~/Library/Logs/babciobot``
and ``[storage] db_path`` at ``--db-path`` (default ``~/Projects/babciobot/babciobot.db``
next to ``.env``). So the bot and every mode run started from the clone share the DB
outside the vault. A ``--db-path`` inside a synced folder is refused. After writing, the
config is loaded and checked: nothing the live bot writes (database, logs) or reads
secrets from (``.env``) may sit inside a synced notes folder.

Examples:
    .venv/bin/python scripts/prepare_deploy_config.py --source ~/vault/mowa-trawa/config.toml \
        --target ~/Services/mowa-trawa/config.toml --log-dir ~/Library/Logs/babciobot --dry-run
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
import tomllib
from datetime import datetime
from pathlib import Path

# Run as `python scripts/prepare_deploy_config.py` without installing.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from babciobot.config import DEFAULT_DB_PATH, ConfigError, load_config

#: Path parts that mark a synced notes folder. The live bot must keep its files out of them.
SYNCED_MARKERS = ("/Documents/Obsidian/", "iCloud~md~obsidian", "/Mobile Documents/")

_NEXT_HEADER = re.compile(r"^\[", re.MULTILINE)


def _say(message: str) -> None:
    """Print one timestamped line."""
    print(f"{datetime.now():%H:%M:%S} prepare_deploy_config: {message}")


def _set_key(text: str, table: str, key: str, value: str) -> str:
    """Return ``text`` with ``[table] key = "value"`` set, adding the table if missing."""
    line = f'{key} = "{value}"'
    header = re.compile(rf"^\[{re.escape(table)}\]\s*$", re.MULTILINE)
    key_line = re.compile(rf"^{re.escape(key)}\s*=.*$", re.MULTILINE)
    match = header.search(text)
    if match is None:
        return text.rstrip("\n") + f"\n\n[{table}]\n{line}\n"
    body_start = match.end()
    following = _NEXT_HEADER.search(text, body_start + 1)
    body_end = following.start() if following else len(text)
    body = text[body_start:body_end]
    body = key_line.sub(line, body, count=1) if key_line.search(body) else f"\n{line}" + body
    return text[:body_start] + body + text[body_end:]


def set_logs_dir(text: str, log_dir: str) -> str:
    """Return ``text`` with ``[logs] dir`` set to ``log_dir``, adding the table if missing."""
    return _set_key(text, "logs", "dir", log_dir)


def set_db_path(text: str, db_path: str) -> str:
    """Return ``text`` with ``[storage] db_path`` set to ``db_path``, adding the table if missing."""
    return _set_key(text, "storage", "db_path", db_path)


def synced_paths(paths: dict[str, Path]) -> list[str]:
    """Return the names of the paths that sit inside a synced notes folder."""
    return [name for name, path in paths.items() if any(m in str(path) for m in SYNCED_MARKERS)]


def main(argv: list[str] | None = None) -> int:
    """Write and verify the deploy clone's config. Returns a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, required=True, help="The live config.toml to copy.")
    parser.add_argument("--target", type=Path, required=True, help="config.toml in the deploy clone.")
    parser.add_argument("--log-dir", default="~/Library/Logs/babciobot", help="New [logs] dir.")
    parser.add_argument(
        "--db-path",
        default=str(DEFAULT_DB_PATH),
        help="New [storage] db_path, outside the vault (default: the deployed DB path).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Check and print; write nothing.")
    args = parser.parse_args(argv)

    source = args.source.expanduser()
    target = args.target.expanduser()
    bad_args = {
        "--db-path": Path(args.db_path).expanduser(),
        "--log-dir": Path(args.log_dir).expanduser(),
    }
    bad = synced_paths(bad_args)
    if bad:
        _say(f"refusing: {', '.join(bad)} inside a synced folder; pass a path outside the vault")
        return 1

    text = set_logs_dir(source.read_text(encoding="utf-8"), args.log_dir)
    text = set_db_path(text, args.db_path)
    tomllib.loads(text)  # refuse to write a file that no longer parses

    if args.dry_run:
        check_path = Path(tempfile.mkdtemp(prefix="mowa-deploy-")) / "config.toml"
    else:
        check_path = target
        check_path.parent.mkdir(parents=True, exist_ok=True)
    check_path.write_text(text, encoding="utf-8")
    try:
        config = load_config(check_path, load_secrets=False)
    except ConfigError as exc:
        _say(f"config does not load: {exc}")
        return 2
    finally:
        if args.dry_run:
            check_path.unlink(missing_ok=True)

    paths = {
        "[storage] db_path": Path(config.storage.db_path).expanduser(),
        "[logs] dir": config.logs.dir,
        "[secrets] env_path": Path(config.secrets.env_path).expanduser(),
    }
    for name, path in paths.items():
        _say(f"{name} = {path}")
    bad = synced_paths(paths)
    if bad:
        _say(f"refusing: {', '.join(bad)} inside a synced folder; fix config.toml first")
        if not args.dry_run:
            target.unlink(missing_ok=True)
        return 1
    _say(f"{'[dry-run] would write' if args.dry_run else 'wrote'} {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
