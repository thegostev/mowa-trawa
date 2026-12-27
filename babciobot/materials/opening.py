"""Opening a coaching talk from the Work button (Заряджай) or the free-chat link, ADR 0003.

One tap arrives as ``/start m<material_id>`` in the learner's DM. This module is the whole
domain step behind that payload: make sure the learner row exists, load the material, and
let :meth:`MaterialsRepository.open_talk` reuse or reopen the talk for that pair — closing
whatever other talk the learner had open. ``/start f`` is the same move for a free chat:
a talk with no material, reused or reopened. The handler only renders the reply.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from babciobot.db.learners import LearnerRecord, ensure_learner
from babciobot.db.schema import utc_now_iso
from babciobot.materials.models import Material, Talk
from babciobot.materials.repository import MaterialsRepository


@dataclass(frozen=True)
class OpenedTalk:
    """What one Work button tap opened: the material and its now-open talk."""

    material: Material
    talk: Talk
    learner: LearnerRecord


@dataclass(frozen=True)
class OpenedFreeTalk:
    """What ``/start f`` opened: the learner's free chat (a talk with no material)."""

    talk: Talk
    learner: LearnerRecord


def open_material_talk(
    conn: sqlite3.Connection,
    *,
    learner_slug: str,
    learner_display_name: str,
    material_id: int,
    now_iso: str | None = None,
) -> OpenedTalk | None:
    """Open or reopen the coaching talk for one material.

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        learner_slug: The learner's stable config key.
        learner_display_name: How config addresses the learner.
        material_id: The id carried by the Work button's deep link.
        now_iso: Clock seam; defaults to the current UTC instant.

    Returns:
        The opened talk, or None when no material has that id (the button points at a
        material this database never saw). Nothing is written in that case.
    """
    repo = MaterialsRepository(conn)
    material = repo.get(material_id)
    if material is None:
        return None
    when = now_iso or utc_now_iso()
    learner = ensure_learner(
        conn, slug=learner_slug, display_name=learner_display_name, now_iso=when
    )
    talk = repo.open_talk(learner_id=learner.id, material_id=material_id, now_iso=when)
    return OpenedTalk(material=material, talk=talk, learner=learner)


def open_free_talk(
    conn: sqlite3.Connection,
    *,
    learner_slug: str,
    learner_display_name: str,
    now_iso: str | None = None,
) -> OpenedFreeTalk:
    """Open or reopen the learner's free chat (a talk with no material).

    Args:
        conn: An open connection from :func:`babciobot.db.schema.connect`.
        learner_slug: The learner's stable config key.
        learner_display_name: How config addresses the learner.
        now_iso: Clock seam; defaults to the current UTC instant.
    """
    when = now_iso or utc_now_iso()
    learner = ensure_learner(
        conn, slug=learner_slug, display_name=learner_display_name, now_iso=when
    )
    talk = MaterialsRepository(conn).open_free_talk(learner_id=learner.id, now_iso=when)
    return OpenedFreeTalk(talk=talk, learner=learner)
