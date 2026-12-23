"""The ``messages`` log — every Telegram-boundary message, read back as talk turns.

The table is append-only and generic: group posts and announcements sit here too, with no
``talk_id``. A coaching talk reads only its own rows, oldest first, and maps ``direction``
to an LLM role (``in`` is the learner, ``out`` is the coach).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from babciobot.db.schema import utc_now_iso

_ROLE_BY_DIRECTION = {"in": "user", "out": "assistant"}

_COLUMNS = "id, created_at, direction, text"


@dataclass(frozen=True)
class Turn:
    """One message of a coaching talk, in the shape an LLM request needs."""

    role: str
    text: str


def record_message(
    conn: sqlite3.Connection,
    *,
    chat_id: int,
    direction: str,
    text: str | None,
    talk_id: int | None = None,
    learner_id: int | None = None,
    telegram_message_id: int | None = None,
    kind: str = "text",
    now_iso: str | None = None,
) -> int:
    """Append one row and return its id.

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        chat_id: The Telegram chat the message crossed.
        direction: ``"in"`` (from the learner) or ``"out"`` (from the bot).
        text: The message body, or None for a non-text message.
        talk_id: The coaching talk it belongs to, or None outside a talk.
        learner_id: ``learners.id`` when known.
        telegram_message_id: Telegram's id for the message, when the caller has it.
        kind: Content kind (``"text"`` today; voice notes arrive later).
        now_iso: Clock seam; defaults to the current UTC instant.

    Raises:
        ValueError: if ``direction`` is neither ``"in"`` nor ``"out"``.
    """
    if direction not in _ROLE_BY_DIRECTION:
        raise ValueError(f"direction must be 'in' or 'out', not {direction!r}.")
    with conn:
        cur = conn.execute(
            "INSERT INTO messages "
            "(created_at, learner_id, talk_id, chat_id, telegram_message_id, direction, "
            "kind, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                now_iso or utc_now_iso(),
                learner_id,
                talk_id,
                chat_id,
                telegram_message_id,
                direction,
                kind,
                text,
            ),
        )
    return int(cur.lastrowid or 0)


def recent_turns(
    conn: sqlite3.Connection, talk_id: int, *, limit: int = 20
) -> tuple[Turn, ...]:
    """Return a talk's newest messages as LLM turns, oldest first.

    Empty rows (a message with no text) are skipped so the model never sees a blank turn.
    """
    rows = conn.execute(
        "SELECT direction, text FROM messages "
        "WHERE talk_id = ? AND text IS NOT NULL AND text != '' "
        "ORDER BY id DESC LIMIT ?",
        (talk_id, limit),
    ).fetchall()
    return tuple(
        Turn(role=_ROLE_BY_DIRECTION[row["direction"]], text=row["text"])
        for row in reversed(rows)
    )


def talk_id_for_message(
    conn: sqlite3.Connection, chat_id: int, telegram_message_id: int
) -> int | None:
    """Return the talk a stored message belongs to, or None.

    Matches on ``(chat_id, telegram_message_id)``, so the same Telegram id in another
    chat never resolves here. None means the id is unknown or the row has no talk (a
    group post or announcement).
    """
    row = conn.execute(
        "SELECT talk_id FROM messages WHERE chat_id = ? AND telegram_message_id = ?",
        (chat_id, telegram_message_id),
    ).fetchone()
    if row is None or row["talk_id"] is None:
        return None
    return int(row["talk_id"])


def set_telegram_message_id(
    conn: sqlite3.Connection, message_row_id: int, telegram_message_id: int
) -> None:
    """Fill in Telegram's id on an already-stored outgoing message row.

    Outgoing rows are stored before the Telegram send (to have the row id), so the id
    arrives afterwards. Incoming rows carry the id at insert time and are refused here.

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        message_row_id: ``messages.id`` of the stored outgoing row.
        telegram_message_id: Telegram's id for the message that was sent.

    Raises:
        KeyError: if no message row has that id.
        ValueError: if the row is an incoming message, not an outgoing one.
        sqlite3.IntegrityError: if this chat already has a row with that Telegram id.
    """
    row = conn.execute(
        "SELECT direction FROM messages WHERE id = ?", (message_row_id,)
    ).fetchone()
    if row is None:
        raise KeyError(
            f"Cannot set telegram_message_id on unknown messages.id={message_row_id}."
        )
    if row["direction"] != "out":
        raise ValueError(
            f"messages.id={message_row_id} is an incoming row; only an outgoing row "
            "gets its telegram_message_id filled in."
        )
    with conn:
        conn.execute(
            "UPDATE messages SET telegram_message_id = ? WHERE id = ?",
            (telegram_message_id, message_row_id),
        )
