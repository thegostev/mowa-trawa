"""Opening a coaching talk from the Work button (Заряджай), ADR 0003.

One tap arrives as ``/start m<material_id>`` in the learner's DM. This module is the whole
domain step behind that payload: make sure the learner row exists, load the material, and
let :meth:`MaterialsRepository.open_talk` reuse or reopen the talk for that pair — closing
whatever other talk the learner had open. The handler only renders the reply.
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
