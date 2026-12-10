"""Tests for the SQLite writer that records a post-migration group chat id."""

from __future__ import annotations

from pathlib import Path

from babciobot.db import connect, init_db
from babciobot.delivery import SqliteGroupChatIdStore


def test_sqlite_runtime_config_upserts_the_group_id(tmp_path: Path) -> None:
    """The runtime store writes the config-table key the bot reads after a migration."""
    conn = connect(init_db(tmp_path / "bot.db"))
    try:
        SqliteGroupChatIdStore(conn).set_group_chat_id(-100555)
        SqliteGroupChatIdStore(conn).set_group_chat_id(-100666)

        row = conn.execute("SELECT value FROM config WHERE key = 'group_chat_id'").fetchone()
        assert row["value"] == "-100666"
    finally:
        conn.close()
