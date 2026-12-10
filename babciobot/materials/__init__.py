"""Training material and coaching talk — the objects modes produce and learners discuss.

A mode run produces one :class:`~babciobot.materials.models.Material`; a learner opens a
:class:`~babciobot.materials.models.Talk` about it in a private chat. Storage lives in
:class:`~babciobot.materials.repository.MaterialsRepository`; this package imports only
``core`` and never reaches up into Telegram, LLM, coach or modes.
"""

from __future__ import annotations

from babciobot.materials.models import Material, MaterialStatus, Talk
from babciobot.materials.repository import MaterialsRepository

__all__ = ["Material", "MaterialStatus", "MaterialsRepository", "Talk"]
