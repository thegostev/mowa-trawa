"""Store the flagged set: learner reports that the bot's Polish was wrong.

One row per ``/zglos <reason>`` (PRD 0001 decision 8). The report is not tied to a
message; it keeps the learner's open talk and that talk's material when there is one, so a
later review can see what the learner was looking at. Learner errors never come here - this
table mirrors the golden set with bad examples.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from babciobot.db.schema import utc_now_iso


@dataclass(frozen=True)
class ErrorReport:
    """One stored report of wrong Polish."""

    id: int
    learner_slug: str
    learner_id: int | None
    talk_id: int | None
    material_id: int | None
    reason: str
    created_at: str


_OPEN_TALK_SQL = """
SELECT id, material_id
FROM talks
WHERE learner_id = ? AND closed_at IS NULL
ORDER BY last_active_at DESC, id DESC
LIMIT 1
"""


def record_error_report(
    conn: sqlite3.Connection,
    *,
    learner_slug: str,
    reason: str,
    now_iso: str | None = None,
) -> ErrorReport:
    """Insert one report and return it.

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        learner_slug: The stable learner key from ``config.toml`` (``"ania"``).
        reason: The learner's free-text reason; must not be empty.
        now_iso: Clock seam; defaults to the current UTC instant.

    Raises:
        ValueError: if ``reason`` is blank.
    """
    text = " ".join(reason.split())
    if not text:
        raise ValueError("An error report needs a non-empty reason.")

    created_at = now_iso or utc_now_iso()
    learner_row = conn.execute(
        "SELECT id FROM learners WHERE slug = ?", (learner_slug,)
    ).fetchone()
    learner_id = int(learner_row["id"]) if learner_row is not None else None

    talk_id: int | None = None
    material_id: int | None = None
    if learner_id is not None:
        talk_row = conn.execute(_OPEN_TALK_SQL, (learner_id,)).fetchone()
        if talk_row is not None:
            talk_id = int(talk_row["id"])
            raw_material_id = talk_row["material_id"]
            material_id = int(raw_material_id) if raw_material_id is not None else None

    with conn:
        cur = conn.execute(
            "INSERT INTO error_reports "
            "(learner_slug, learner_id, talk_id, material_id, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (learner_slug, learner_id, talk_id, material_id, text, created_at),
        )
    report_id = int(cur.lastrowid or 0)
    return ErrorReport(
        id=report_id,
        learner_slug=learner_slug,
        learner_id=learner_id,
        talk_id=talk_id,
        material_id=material_id,
        reason=text,
        created_at=created_at,
    )


def get_error_report(conn: sqlite3.Connection, report_id: int) -> ErrorReport | None:
    """Return one stored report by id, or None when there is no such row."""
    row = conn.execute(
        "SELECT id, learner_slug, learner_id, talk_id, material_id, reason, created_at "
        "FROM error_reports WHERE id = ?",
        (report_id,),
    ).fetchone()
    if row is None:
        return None
    return ErrorReport(
        id=int(row["id"]),
        learner_slug=row["learner_slug"],
        learner_id=row["learner_id"],
        talk_id=row["talk_id"],
        material_id=row["material_id"],
        reason=row["reason"],
        created_at=row["created_at"],
    )
