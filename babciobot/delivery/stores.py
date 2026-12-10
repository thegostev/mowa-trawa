"""Concrete runtime-config writer for a group that Telegram migrated to a supergroup."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from babciobot.db.schema import utc_now_iso

GROUP_CHAT_ID_KEY = "group_chat_id"


class SqliteGroupChatIdStore:
    """Upsert ``group_chat_id`` in the runtime ``config`` table.

    The table is runtime state the bot writes itself (``CONTEXT.md``), not a knob: the
    human still has to update ``[chats] group`` in ``config.toml`` before the next run.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        now_iso: Callable[[], str] = utc_now_iso,
    ) -> None:
        """Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        now_iso: Clock seam for ``updated_at``.
        """
        self._conn = conn
        self._now_iso = now_iso

    def set_group_chat_id(self, chat_id: int) -> None:
        """Insert or update the ``group_chat_id`` row."""
        with self._conn:
            self._conn.execute(
                "INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at",
                (GROUP_CHAT_ID_KEY, str(chat_id), self._now_iso()),
            )
