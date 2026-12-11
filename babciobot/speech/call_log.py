"""SQLite writer for the pronunciation hint, in the shared ``llm_calls`` table.

The speech layer may import only ``core`` (AGENTS.md), so it cannot reuse the image
call log; the schema DDL is still the one from :mod:`babciobot.db.schema`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from babciobot.db.schema import CREATE_LLM_CALLS_SQL, connect, utc_now_iso

PREVIEW_LEN = 200


class SqliteSpeechCallLog:
    """Append-only ``llm_calls`` writer for the pronunciation job."""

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
        preview = (
            response_preview[:PREVIEW_LEN] if response_preview is not None else None
        )
        cur = self._conn.execute(
            """
            INSERT INTO llm_calls
                (created_at, job, model, attempt, status,
                 prompt_tokens, completion_tokens, total_tokens,
                 latency_ms, error, response_preview)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                utc_now_iso(),
                job,
                model,
                attempt,
                status,
                None,
                None,
                None,
                latency_ms,
                error,
                preview,
            ),
        )
        self._conn.commit()
        rowid = cur.lastrowid
        if rowid is None:
            raise sqlite3.IntegrityError("llm_calls insert returned no rowid")
        return rowid

    def close(self) -> None:
        """Close the underlying connection."""
        self._conn.close()
