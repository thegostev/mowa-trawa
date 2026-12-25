"""A learner's waiting DM, held in the runtime ``config`` table for ask-on-return.

When a plain DM arrives with no open talk, the bot asks which path the learner meant and
keeps her message here. A button tap takes it back and answers it in the chosen talk
(ADR 0003). One row per learner, keyed by the stable slug; taking it deletes the row in
the same statement, so a waiting DM is answered exactly once even across a restart.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from babciobot.db.schema import utc_now_iso

PENDING_DM_KEY_PREFIX = "pending_dm:"

_UPSERT_SQL = (
    "INSERT INTO config (key, value, updated_at) VALUES (?, ?, ?) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
    "updated_at = excluded.updated_at"
)
_TAKE_SQL = "DELETE FROM config WHERE key = ? RETURNING value, updated_at"


@dataclass(frozen=True)
class PendingDm:
    """One learner's waiting DM, saved until she picks a talk for it."""

    learner_slug: str
    text: str
    saved_at: str


def _key_for(learner_slug: str) -> str:
    """Return the config key holding this learner's waiting DM, refusing a blank slug."""
    slug = learner_slug.strip()
    if not slug:
        raise ValueError("A pending DM needs a non-empty learner slug.")
    return f"{PENDING_DM_KEY_PREFIX}{slug}"


def save_pending_dm(
    conn: sqlite3.Connection,
    *,
    learner_slug: str,
    text: str,
    now_iso: str | None = None,
) -> PendingDm:
    """Insert or overwrite the learner's waiting DM and return it.

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        learner_slug: The stable learner key from ``config.toml`` (``"ania"``).
        text: The learner's message; must not be blank.
        now_iso: Clock seam for ``saved_at``; defaults to the current UTC instant.

    Raises:
        ValueError: if ``learner_slug`` or ``text`` is blank.
    """
    key = _key_for(learner_slug)
    if not text.strip():
        raise ValueError("A pending DM needs a non-empty text.")
    saved_at = now_iso or utc_now_iso()
    with conn:
        conn.execute(_UPSERT_SQL, (key, text, saved_at))
    return PendingDm(learner_slug=learner_slug.strip(), text=text, saved_at=saved_at)


def take_pending_dm(conn: sqlite3.Connection, learner_slug: str) -> PendingDm | None:
    """Remove and return the learner's waiting DM, or None when nothing is waiting.

    The delete and the read are one statement, so a second tap (or a restarted bot)
    cannot answer the same message twice.
    """
    key = _key_for(learner_slug)
    with conn:
        row = conn.execute(_TAKE_SQL, (key,)).fetchone()
    if row is None:
        return None
    return PendingDm(
        learner_slug=learner_slug.strip(),
        text=row["value"],
        saved_at=row["updated_at"],
    )
