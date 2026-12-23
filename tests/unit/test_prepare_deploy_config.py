"""Tests for scripts/prepare_deploy_config.py (LAG-1215 deploy clone config)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from scripts.prepare_deploy_config import main, set_db_path, set_logs_dir, synced_paths

EXAMPLE = Path(__file__).resolve().parents[2] / "config.example.toml"

BASE = """[storage]
db_path = "~/Projects/babciobot/data/babciobot.db"

[logs]
# rotating file
dir = "logs"
level = "INFO"

[modes.flashcards]
enabled = true
"""


def test_replaces_only_the_logs_dir_line():
    out = set_logs_dir(BASE, "~/Library/Logs/babciobot")
    data = tomllib.loads(out)
    assert data["logs"]["dir"] == "~/Library/Logs/babciobot"
    assert data["logs"]["level"] == "INFO"
    assert data["modes"]["flashcards"]["enabled"] is True
    assert out.replace('dir = "~/Library/Logs/babciobot"', 'dir = "logs"') == BASE


def test_adds_dir_when_logs_table_has_none():
    text = BASE.replace('dir = "logs"\n', "")
    data = tomllib.loads(set_logs_dir(text, "/tmp/x"))
    assert data["logs"] == {"dir": "/tmp/x", "level": "INFO"}


def test_adds_logs_table_when_missing():
    text = '[storage]\ndb_path = "/tmp/a.db"\n'
    assert tomllib.loads(set_logs_dir(text, "/tmp/x"))["logs"] == {"dir": "/tmp/x"}


def test_does_not_touch_a_dir_key_in_another_table():
    text = '[speech]\ndir = "keep"\n\n[logs]\nlevel = "INFO"\n'
    data = tomllib.loads(set_logs_dir(text, "/tmp/x"))
    assert data["speech"]["dir"] == "keep"
    assert data["logs"]["dir"] == "/tmp/x"


def test_replaces_only_the_db_path_line():
    out = set_db_path(BASE, "/tmp/outside/babciobot.db")
    data = tomllib.loads(out)
    assert data["storage"]["db_path"] == "/tmp/outside/babciobot.db"
    assert data["logs"] == {"dir": "logs", "level": "INFO"}
    assert data["modes"]["flashcards"]["enabled"] is True


def test_set_db_path_adds_storage_table_when_missing():
    text = '[logs]\ndir = "logs"\n'
    assert tomllib.loads(set_db_path(text, "/tmp/a.db"))["storage"] == {"db_path": "/tmp/a.db"}


def test_set_db_path_inserts_key_when_storage_has_none():
    text = '[storage]\n# comment\n[logs]\ndir = "logs"\n'
    data = tomllib.loads(set_db_path(text, "/tmp/a.db"))
    assert data["storage"]["db_path"] == "/tmp/a.db"
    assert data["logs"]["dir"] == "logs"


def test_synced_paths_flags_the_vault():
    paths = {
        "db": Path("/Users/a/Documents/Obsidian/Vault/data/b.db"),
        "logs": Path("/Users/a/Library/Logs/babciobot"),
    }
    assert synced_paths(paths) == ["db"]


def _write_source(tmp_path: Path, db_path: str) -> Path:
    """A full config (the committed example) with the DB and .env paths swapped."""
    text = EXAMPLE.read_text(encoding="utf-8")
    text = re.sub(r"^db_path\s*=.*$", f'db_path = "{db_path}"', text, count=1, flags=re.M)
    text = re.sub(r"^env_path\s*=.*$", f'env_path = "{tmp_path}/.env"', text, count=1, flags=re.M)
    source = tmp_path / "source.toml"
    source.write_text(text, encoding="utf-8")
    return source


def test_writes_target_with_moved_logs(tmp_path: Path):
    source = _write_source(tmp_path, f"{tmp_path}/data/b.db")
    target = tmp_path / "clone" / "config.toml"
    assert main(["--source", str(source), "--target", str(target), "--log-dir", str(tmp_path / "L")]) == 0
    assert tomllib.loads(target.read_text(encoding="utf-8"))["logs"]["dir"] == str(tmp_path / "L")


def test_dry_run_writes_nothing(tmp_path: Path):
    source = _write_source(tmp_path, f"{tmp_path}/data/b.db")
    target = tmp_path / "clone" / "config.toml"
    assert main(["--source", str(source), "--target", str(target), "--dry-run"]) == 0
    assert not target.exists()


def test_rewrites_a_vault_database_to_the_outside_default(tmp_path: Path):
    """A live config pointing inside the vault is rewritten for the deploy clone (LAG-1453)."""
    source = _write_source(tmp_path, "/Users/a/Documents/Obsidian/V/data/b.db")
    target = tmp_path / "clone" / "config.toml"
    assert main(["--source", str(source), "--target", str(target), "--log-dir", str(tmp_path)]) == 0
    data = tomllib.loads(target.read_text(encoding="utf-8"))
    assert data["storage"]["db_path"] == "~/Projects/babciobot/babciobot.db"
    assert data["logs"]["dir"] == str(tmp_path)


def test_db_path_flag_overrides_the_source(tmp_path: Path):
    source = _write_source(tmp_path, "/Users/a/Documents/Obsidian/V/data/b.db")
    target = tmp_path / "clone" / "config.toml"
    outside = f"{tmp_path}/outside/babciobot.db"
    code = main(
        [
            "--source", str(source), "--target", str(target),
            "--log-dir", str(tmp_path), "--db-path", outside,
        ]
    )
    assert code == 0
    assert tomllib.loads(target.read_text(encoding="utf-8"))["storage"]["db_path"] == outside


def test_refuses_a_db_path_inside_the_vault(tmp_path: Path):
    source = _write_source(tmp_path, f"{tmp_path}/data/b.db")
    target = tmp_path / "clone" / "config.toml"
    code = main(
        [
            "--source", str(source), "--target", str(target),
            "--log-dir", str(tmp_path),
            "--db-path", "/Users/a/Documents/Obsidian/V/data/b.db",
        ]
    )
    assert code == 1
    assert not target.exists()
