"""Frozen snapshots of the two coaching objects: training material and coaching talk.

These dataclasses are the domain vocabulary the rest of the bot passes around. They mirror
one row each and carry no behaviour beyond small helpers, so a repository can rebuild them
from SQLite and callers never touch a raw ``sqlite3.Row``.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from enum import Enum


class MaterialStatus(str, Enum):
    """Where a material is in its short delivery lifecycle.

    ``str`` mixin so instances compare equal to the text values stored in SQLite.
    """

    CREATED = "created"
    """Built by a mode, not yet confirmed as posted to the group."""

    POSTED = "posted"
    """Telegram accepted it; ``group_message_id`` and ``posted_at`` are stamped."""

    FAILED = "failed"
    """The send failed; the material is kept for diagnosis, never retried blindly."""


@dataclass(frozen=True)
class Material:
    """One training material produced by a mode run.

    ``group_slug`` is the ``[groups.<slug>]`` key the material belongs to, so every
    material knows which group's chat it was posted to (LAG-1201). ``content_json`` and
    ``answer_key_json`` are opaque JSON text: each mode owns its shape, and the core
    schema stays pedagogy-agnostic. ``answer_key_json`` is what the learner should have
    said, so the coach can compare.
    """

    id: int
    mode: str
    group_slug: str
    content_json: str
    answer_key_json: str | None
    group_message_id: int | None
    status: MaterialStatus
    created_at: str
    posted_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Material:
        """Build a material from a ``SELECT`` row over the ``materials`` table."""
        return cls(
            id=int(row["id"]),
            mode=row["mode"],
            group_slug=row["group_slug"],
            content_json=row["content_json"],
            answer_key_json=row["answer_key_json"],
            group_message_id=row["group_message_id"],
            status=MaterialStatus(row["status"]),
            created_at=row["created_at"],
            posted_at=row["posted_at"],
        )

    @property
    def is_posted(self) -> bool:
        """Whether Telegram accepted this material."""
        return self.status is MaterialStatus.POSTED


@dataclass(frozen=True)
class Talk:
    """One learner talking about one training material, or a free chat, in a private chat.

    ``material_id`` is None for a free chat (ADR 0003). A talk is the unit that owns turns
    (``messages.talk_id``). It has no state machine: ``closed_at`` is enough to tell an
    active conversation from one the learner finished.
    """

    id: int
    learner_id: int
    material_id: int | None
    started_at: str
    last_active_at: str
    closed_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Talk:
        """Build a talk from a ``SELECT`` row over the ``talks`` table."""
        raw_material_id = row["material_id"]
        return cls(
            id=int(row["id"]),
            learner_id=int(row["learner_id"]),
            material_id=int(raw_material_id) if raw_material_id is not None else None,
            started_at=row["started_at"],
            last_active_at=row["last_active_at"],
            closed_at=row["closed_at"],
        )

    @property
    def is_closed(self) -> bool:
        """Whether the learner has finished this talk."""
        return self.closed_at is not None
