"""SQLite access for training material and coaching talk — the only place that writes them.

Callers supply an open connection from :func:`babciobot.db.schema.connect`, so the bot
keeps one connection for its life and tests can hand in a temp-file database. Nothing here
knows about Telegram, LLMs or modes: it stores opaque JSON and timestamps.

The talk writes are idempotent in the ways the bot needs them to be. ``open_talk`` reuses
the newest talk for the same learner/material pair, closed or open, so a Work button tap
brings its history back, and it leaves the learner with at most one open talk (ADR 0003);
``open_free_talk`` does the same for a talk with no material (free chat). ``reopen_talk``
reopens a learner's talk by id, closing any other open talk of that learner.
``touch_talk`` only moves an open talk; ``close_talk`` only closes one that is still open.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence

from babciobot.materials.models import Material, MaterialStatus, Talk

_MATERIAL_COLUMNS = (
    "id, mode, group_slug, content_json, answer_key_json, group_message_id, status, "
    "created_at, posted_at"
)
_TALK_COLUMNS = "id, learner_id, material_id, started_at, last_active_at, closed_at"


class MaterialsRepository:
    """CRUD over ``materials`` and ``talks``, returning frozen snapshots."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        """
        self._conn = conn
        self._conn.row_factory = sqlite3.Row

    # --- materials ----------------------------------------------------------------

    def create(
        self,
        *,
        mode: str,
        group_slug: str,
        content_json: str,
        answer_key_json: str | None = None,
        now_iso: str,
    ) -> Material:
        """Store a freshly built material in ``created`` status and return it.

        Args:
            mode: Mode name, e.g. ``"flashcards"``.
            group_slug: ``[groups.<slug>]`` key this run posted for (LAG-1201).
            content_json: Opaque JSON the mode produced for delivery.
            answer_key_json: Opaque JSON the coach compares the drill against, or None.
            now_iso: ISO8601 UTC value for ``created_at``.

        Raises:
            ValueError: if ``group_slug`` is empty — a material with no group could never
                be routed.
        """
        slug = group_slug.strip()
        if not slug:
            raise ValueError("create needs a non-empty group_slug.")
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO materials "
                "(mode, group_slug, content_json, answer_key_json, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    mode,
                    slug,
                    content_json,
                    answer_key_json,
                    MaterialStatus.CREATED.value,
                    now_iso,
                ),
            )
        material_id = int(cur.lastrowid or 0)
        stored = self.get(material_id)
        assert stored is not None  # the insert above just wrote it
        return stored

    def get(self, material_id: int) -> Material | None:
        """Return one material by id, or None when there is no such row."""
        row = self._conn.execute(
            f"SELECT {_MATERIAL_COLUMNS} FROM materials WHERE id = ?", (material_id,)
        ).fetchone()
        return Material.from_row(row) if row is not None else None

    def latest_posted(self) -> Material | None:
        """Return the most recently posted material, or None when none was posted.

        Read-only: the heartbeat report uses this to say when the group last saw
        training material.
        """
        row = self._conn.execute(
            f"SELECT {_MATERIAL_COLUMNS} FROM materials WHERE status = ? "
            "ORDER BY posted_at DESC, id DESC LIMIT 1",
            (MaterialStatus.POSTED.value,),
        ).fetchone()
        return Material.from_row(row) if row is not None else None

    def latest_posted_for(self, mode: str, group_slug: str) -> Material | None:
        """Return the newest posted material for one mode and group, or None.

        Read-only: the runner uses it to skip a run that would duplicate a post the
        group just received (two triggers firing close together).
        """
        row = self._conn.execute(
            f"SELECT {_MATERIAL_COLUMNS} FROM materials WHERE status = ? "
            "AND mode = ? AND group_slug = ? "
            "ORDER BY posted_at DESC, id DESC LIMIT 1",
            (MaterialStatus.POSTED.value, mode, group_slug),
        ).fetchone()
        return Material.from_row(row) if row is not None else None

    def elements_for_mode(self, mode: str) -> tuple[str, ...]:
        """Return every item a mode has ever published, newest rows first.

        A mode that must not repeat an item (flashcards sentences) stores the items in
        ``content_json["elements"]`` and passes them back into its prompt. Rows whose JSON
        has no ``elements`` list are ignored, so older materials stay readable.
        """
        rows = self._conn.execute(
            "SELECT content_json FROM materials WHERE mode = ? ORDER BY id DESC",
            (mode,),
        ).fetchall()
        return _collect_elements(rows)

    def elements_for_mode_in_group(self, mode: str, group_slug: str) -> tuple[str, ...]:
        """Return every item a mode published to one group, skipping ``failed`` rows.

        A failed material never reached the group, so its items stay unused there. The
        picture folder source reads its used-list from here.
        """
        rows = self._conn.execute(
            "SELECT content_json FROM materials WHERE mode = ? AND group_slug = ? "
            "AND status != ? ORDER BY id DESC",
            (mode, group_slug, MaterialStatus.FAILED.value),
        ).fetchall()
        return _collect_elements(rows)

    def count_posted_since(self, since_iso: str) -> int:
        """Count materials posted at or after an ISO8601 UTC timestamp.

        Read-only: the heartbeat's "materials in the last 7 days" number. ``posted_at``
        is stored in the same ISO8601 UTC format, so a string comparison is a time
        comparison here.
        """
        row = self._conn.execute(
            "SELECT COUNT(*) FROM materials WHERE status = ? AND posted_at >= ?",
            (MaterialStatus.POSTED.value, since_iso),
        ).fetchone()
        return int(row[0])

    def mark_posted(self, material_id: int, *, group_message_id: int, now_iso: str) -> bool:
        """Move a ``created`` material to ``posted`` with its Telegram message id.

        Returns:
            True if this call moved the row; False if it was missing or already terminal.
        """
        with self._conn:
            cur = self._conn.execute(
                "UPDATE materials SET status = ?, group_message_id = ?, posted_at = ? "
                "WHERE id = ? AND status = ?",
                (
                    MaterialStatus.POSTED.value,
                    group_message_id,
                    now_iso,
                    material_id,
                    MaterialStatus.CREATED.value,
                ),
            )
        return cur.rowcount == 1

    def set_message_ids(
        self, material_id: int, *, message_ids: Sequence[int]
    ) -> None:
        """Store every Telegram message id of a multi-message material in ``content_json``.

        The first id is already in ``group_message_id`` (written by :meth:`mark_posted`);
        the full ``message_ids`` list lets a reply to any message of the material find it
        (LAG-1198).

        Raises:
            KeyError: if no material has that id.
            ValueError: if the stored ``content_json`` is not a JSON object.
        """
        material = self.get(material_id)
        if material is None:
            raise KeyError(f"Cannot store message ids for unknown material_id={material_id}.")
        payload = json.loads(material.content_json)
        if not isinstance(payload, dict):
            raise ValueError(
                f"material_id={material_id} content_json is not a JSON object; "
                "cannot add message_ids."
            )
        payload["message_ids"] = list(message_ids)
        with self._conn:
            self._conn.execute(
                "UPDATE materials SET content_json = ? WHERE id = ?",
                (json.dumps(payload, ensure_ascii=False), material_id),
            )

    def mark_failed(self, material_id: int) -> bool:
        """Move a ``created`` material to ``failed`` so it is never retried blindly.

        Returns:
            True if this call moved the row; False if it was missing or already terminal.
        """
        with self._conn:
            cur = self._conn.execute(
                "UPDATE materials SET status = ? WHERE id = ? AND status = ?",
                (MaterialStatus.FAILED.value, material_id, MaterialStatus.CREATED.value),
            )
        return cur.rowcount == 1

    # --- talks --------------------------------------------------------------------

    def open_talk(self, *, learner_id: int, material_id: int, now_iso: str) -> Talk:
        """Open or reopen the talk for this learner/material pair.

        At most one talk is open per learner (ADR 0003): the newest talk for the pair is
        reused — closed or open — so tapping the Work button on an old material brings
        its history back, and any other open talk is closed. Tapping it again on the same
        material only bumps ``last_active_at``.

        Args:
            learner_id: ``learners.id``.
            material_id: ``materials.id``.
            now_iso: ISO8601 UTC value for both timestamps of a new talk.

        Raises:
            sqlite3.IntegrityError: if the learner or material does not exist.
        """
        existing = self._find_open_talk(learner_id, material_id)
        if existing is None:
            existing = self.find_talk(learner_id=learner_id, material_id=material_id)

        if existing is not None:
            with self._conn:
                self._close_other_open_talks(
                    learner_id, keep_talk_id=existing.id, now_iso=now_iso
                )
                self._conn.execute(
                    "UPDATE talks SET closed_at = NULL, last_active_at = ? WHERE id = ?",
                    (now_iso, existing.id),
                )
            reopened = self.get_talk(existing.id)
            assert reopened is not None  # updated above
            return reopened

        with self._conn:
            self._close_other_open_talks(learner_id, keep_talk_id=None, now_iso=now_iso)
            cur = self._conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
                "VALUES (?, ?, ?, ?)",
                (learner_id, material_id, now_iso, now_iso),
            )
        talk_id = int(cur.lastrowid or 0)
        stored = self.get_talk(talk_id)
        assert stored is not None  # the insert above just wrote it
        return stored

    def open_free_talk(self, *, learner_id: int, now_iso: str) -> Talk:
        """Open or reopen the learner's free chat (a talk with no material).

        At most one talk is open per learner (ADR 0003): the newest free talk is reused,
        closed or open, so its history survives, and any other open talk is closed.
        Opening it again only bumps ``last_active_at``.

        Args:
            learner_id: ``learners.id``.
            now_iso: ISO8601 UTC value for both timestamps of a new talk.

        Raises:
            sqlite3.IntegrityError: if the learner does not exist.
        """
        existing = self.find_free_talk(learner_id)
        if existing is not None:
            with self._conn:
                self._close_other_open_talks(
                    learner_id, keep_talk_id=existing.id, now_iso=now_iso
                )
                self._conn.execute(
                    "UPDATE talks SET closed_at = NULL, last_active_at = ? WHERE id = ?",
                    (now_iso, existing.id),
                )
            reopened = self.get_talk(existing.id)
            assert reopened is not None  # updated above
            return reopened

        with self._conn:
            self._close_other_open_talks(learner_id, keep_talk_id=None, now_iso=now_iso)
            cur = self._conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
                "VALUES (?, NULL, ?, ?)",
                (learner_id, now_iso, now_iso),
            )
        talk_id = int(cur.lastrowid or 0)
        stored = self.get_talk(talk_id)
        assert stored is not None  # the insert above just wrote it
        return stored

    def reopen_talk(self, talk_id: int, *, learner_id: int, now_iso: str) -> bool:
        """Reopen a learner's talk by id and close every other open talk of theirs.

        The ADR 0003 invariant (at most one open talk per learner) holds without going
        through :meth:`open_talk` and its Work button path: ``closed_at`` is cleared,
        ``last_active_at`` is bumped, and any other open talk is closed at ``now_iso``.

        Args:
            talk_id: ``talks.id`` to reopen.
            learner_id: ``learners.id`` the talk must belong to.
            now_iso: ISO8601 UTC value for ``last_active_at`` and the other talk's
                ``closed_at``.

        Returns:
            True if the talk belongs to the learner and was reopened; False if it is
            missing or belongs to someone else (nothing changes).
        """
        with self._conn:
            cur = self._conn.execute(
                "UPDATE talks SET closed_at = NULL, last_active_at = ? "
                "WHERE id = ? AND learner_id = ?",
                (now_iso, talk_id, learner_id),
            )
            if cur.rowcount != 1:
                return False
            self._close_other_open_talks(learner_id, keep_talk_id=talk_id, now_iso=now_iso)
        return True

    def _close_other_open_talks(
        self, learner_id: int, *, keep_talk_id: int | None, now_iso: str
    ) -> None:
        """Close every open talk of a learner except ``keep_talk_id``, atomically with it."""
        self._conn.execute(
            "UPDATE talks SET closed_at = ?, last_active_at = ? "
            "WHERE learner_id = ? AND closed_at IS NULL "
            "AND (? IS NULL OR id != ?)",
            (now_iso, now_iso, learner_id, keep_talk_id, keep_talk_id),
        )

    def get_talk(self, talk_id: int) -> Talk | None:
        """Return one talk by id, or None when there is no such row."""
        row = self._conn.execute(
            f"SELECT {_TALK_COLUMNS} FROM talks WHERE id = ?", (talk_id,)
        ).fetchone()
        return Talk.from_row(row) if row is not None else None

    def find_talk(self, *, learner_id: int, material_id: int) -> Talk | None:
        """Return the newest talk for a learner/material pair, closed or open."""
        row = self._conn.execute(
            f"SELECT {_TALK_COLUMNS} FROM talks WHERE learner_id = ? AND material_id = ? "
            "ORDER BY started_at DESC, id DESC LIMIT 1",
            (learner_id, material_id),
        ).fetchone()
        return Talk.from_row(row) if row is not None else None

    def find_free_talk(self, learner_id: int) -> Talk | None:
        """Return the newest free talk (no material) for a learner, closed or open."""
        row = self._conn.execute(
            f"SELECT {_TALK_COLUMNS} FROM talks "
            "WHERE learner_id = ? AND material_id IS NULL "
            "ORDER BY started_at DESC, id DESC LIMIT 1",
            (learner_id,),
        ).fetchone()
        return Talk.from_row(row) if row is not None else None

    def latest_talk(self, learner_id: int) -> Talk | None:
        """Return a learner's most recently active talk, or None."""
        row = self._conn.execute(
            f"SELECT {_TALK_COLUMNS} FROM talks WHERE learner_id = ? "
            "ORDER BY last_active_at DESC, id DESC LIMIT 1",
            (learner_id,),
        ).fetchone()
        return Talk.from_row(row) if row is not None else None

    def latest_material_talk(self, learner_id: int) -> Talk | None:
        """Return a learner's most recently active talk about a material, or None."""
        row = self._conn.execute(
            f"SELECT {_TALK_COLUMNS} FROM talks "
            "WHERE learner_id = ? AND material_id IS NOT NULL "
            "ORDER BY last_active_at DESC, id DESC LIMIT 1",
            (learner_id,),
        ).fetchone()
        return Talk.from_row(row) if row is not None else None

    def open_talk_for(self, learner_id: int) -> Talk | None:
        """Return the learner's one open talk, or None.

        Plain DMs go to the open talk; a closed talk is never a routing target, so the
        caller can treat ``None`` as "no talk" and offer the Work button instead.
        """
        row = self._conn.execute(
            f"SELECT {_TALK_COLUMNS} FROM talks "
            "WHERE learner_id = ? AND closed_at IS NULL "
            "ORDER BY last_active_at DESC, id DESC LIMIT 1",
            (learner_id,),
        ).fetchone()
        return Talk.from_row(row) if row is not None else None

    def _find_open_talk(self, learner_id: int, material_id: int) -> Talk | None:
        """Return the open talk for a pair, if one exists."""
        row = self._conn.execute(
            f"SELECT {_TALK_COLUMNS} FROM talks "
            "WHERE learner_id = ? AND material_id = ? AND closed_at IS NULL",
            (learner_id, material_id),
        ).fetchone()
        return Talk.from_row(row) if row is not None else None

    def touch_talk(self, talk_id: int, *, now_iso: str) -> bool:
        """Bump ``last_active_at`` on an open talk.

        Returns:
            True if the talk was open, False if it was missing or already closed.
        """
        with self._conn:
            cur = self._conn.execute(
                "UPDATE talks SET last_active_at = ? WHERE id = ? AND closed_at IS NULL",
                (now_iso, talk_id),
            )
        return cur.rowcount == 1

    def close_talk(self, talk_id: int, *, now_iso: str) -> bool:
        """Stamp ``closed_at`` on an open talk.

        Returns:
            True if this call closed it, False if it was missing or already closed.
        """
        with self._conn:
            cur = self._conn.execute(
                "UPDATE talks SET closed_at = ?, last_active_at = ? "
                "WHERE id = ? AND closed_at IS NULL",
                (now_iso, now_iso, talk_id),
            )
        return cur.rowcount == 1


def _collect_elements(rows: Sequence[sqlite3.Row]) -> tuple[str, ...]:
    """Return the ``elements`` items of each row's ``content_json``, skipping bad JSON."""
    collected: list[str] = []
    for row in rows:
        try:
            payload = json.loads(row["content_json"])
        except (json.JSONDecodeError, TypeError):
            continue
        elements = payload.get("elements") if isinstance(payload, dict) else None
        if isinstance(elements, list):
            collected.extend(str(item) for item in elements if str(item).strip())
    return tuple(collected)
