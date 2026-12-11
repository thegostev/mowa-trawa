"""The template mode: a working stand-in that proves the entry point end to end."""

from __future__ import annotations

import json

from babciobot.materials.models import Material, Talk
from babciobot.modes.base import MaterialDraft, ModeContext


class TemplateMode:
    """One small text material; replace this folder with a real mode when it lands.

    A real mode keeps this exact shape — ``name``, ``build(ctx) -> MaterialDraft`` and
    ``on_reply(talk, material, text)`` — and registers itself in ``babciobot.modes``. The
    runner never names a mode, so nothing outside the registry changes.
    """

    name = "template"
    produces_material = True

    def build(self, ctx: ModeContext) -> MaterialDraft:
        """Build a placeholder material stamped by the injected clock."""
        now = ctx.clock.now()
        return MaterialDraft(
            mode=self.name,
            text=f"Template mode ran at {now.isoformat()}. Replace it with a real mode.",
            answer_key="The template has no answer key.",
        )

    def on_reply(self, talk: Talk, material: Material, text: str) -> str | None:
        """Defer every reply to the coach (LAG-1180 settles the final split)."""
        return None

    def coach_brief(self, material: Material) -> str:
        """The template has no answer to compare against."""
        try:
            payload = json.loads(material.answer_key_json or "{}")
        except json.JSONDecodeError:
            payload = {}
        text = str(payload.get("text") or "") if isinstance(payload, dict) else ""
        return text or "The template material has no answer key."
