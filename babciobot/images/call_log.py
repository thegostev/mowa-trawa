"""SQLite implementation of the image-call log — rows land in ``llm_calls`` (LAG-1176).

Image calls sit in the same table as LLM calls (job ``image``) so cost and latency stay
auditable in one place. The DDL is imported from :mod:`babciobot.db.schema`; this module
never redefines it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from babciobot.db.schema import CREATE_LLM_CALLS_SQL, connect, utc_now_iso

PREVIEW_LEN = 200


class SqliteImageCallLog:
    """Append-only ``llm_calls`` writer for image attempts."""

    def __init__(self, db_path: Path) -> None:
        """Open the database (creating the table if this log runs first)."""
        self._conn = connect(Path(db_path).expanduser())
        self._conn.execute(CREATE_LLM_CALLS_SQL)
        self._conn.commit()

    def log(
        self,
        *,
        job: str,
        model: str,
        attempt: int,
        status: str,
        latency_ms: int | None,
        error: str | None = None,
        response_preview: str | None = None,
    ) -> int:
        """Insert one attempt row and return its id."""
        if response_preview is not None:
            response_preview = response_preview[:PREVIEW_LEN]
        cur = self._conn.execute(
            """
            INSERT INTO llm_calls
                (created_at, job, model, attempt, status,
                 prompt_tokens, completion_tokens, total_tokens,
                 latency_ms, error, response_preview)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                utc_now_iso(), job, model, attempt, status,
                None, None, None,
                latency_ms, error, response_preview,
            ),
        )
        self._conn.commit()
        rowid = cur.lastrowid
        if rowid is None:
            raise sqlite3.IntegrityError("llm_calls insert returned no rowid")
        return rowid

    def recent(self, limit: int = 10) -> list[sqlite3.Row]:
        """Return the most recent rows (newest first)."""
        return self._conn.execute(
            "SELECT * FROM llm_calls ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()

    def close(self) -> None:
        """Close the underlying connection."""
        self._conn.close()
