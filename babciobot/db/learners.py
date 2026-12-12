"""The ``learners`` rows talks hang off — created from config on first use.

Identity only: the stable slug from ``config.toml`` is the join key, and the display name
is copied here so it can follow the human renaming a learner without a DB edit. The bot
needs the row before it can open a coaching talk, because ``talks.learner_id`` is a NOT
NULL foreign key (LAG-1169).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from babciobot.db.schema import utc_now_iso

_COLUMNS = "id, slug, display_name"


@dataclass(frozen=True)
class LearnerRecord:
    """One ``learners`` row: the database identity a talk points at."""

    id: int
    slug: str
    display_name: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> LearnerRecord:
        """Build a record from a ``SELECT`` over ``learners``."""
        return cls(
            id=int(row["id"]),
            slug=row["slug"],
            display_name=row["display_name"],
        )


def get_learner(conn: sqlite3.Connection, slug: str) -> LearnerRecord | None:
    """Return the learner with this config slug, or None before the row exists."""
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM learners WHERE slug = ?", (slug,)
    ).fetchone()
    return LearnerRecord.from_row(row) if row is not None else None


def learners(conn: sqlite3.Connection) -> tuple[LearnerRecord, ...]:
    """Return every learner row, ordered by slug so a report reads the same every week."""
    rows = conn.execute(f"SELECT {_COLUMNS} FROM learners ORDER BY slug").fetchall()
    return tuple(LearnerRecord.from_row(row) for row in rows)


def ensure_learner(
    conn: sqlite3.Connection,
    *,
    slug: str,
    display_name: str,
    now_iso: str | None = None,
) -> LearnerRecord:
    """Return the learner's row, inserting it on first sight and syncing the name.

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        slug: The stable learner key from ``config.toml`` (``"ania"``).
        display_name: How config currently addresses the learner.
        now_iso: Clock seam; defaults to the current UTC instant.

    Raises:
        ValueError: if ``slug`` is blank.
    """
    key = slug.strip()
    if not key:
        raise ValueError("A learner needs a non-empty slug.")
    when = now_iso or utc_now_iso()
    with conn:
        conn.execute(
            "INSERT INTO learners (slug, display_name, created_at, updated_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(slug) DO UPDATE SET "
            "display_name = excluded.display_name, updated_at = excluded.updated_at",
            (key, display_name.strip(), when, when),
        )
    stored = get_learner(conn, key)
    assert stored is not None  # the upsert above just wrote it
    return stored
