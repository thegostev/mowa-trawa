"""The template mode: a working stand-in that proves the entry point end to end."""

from __future__ import annotations

from babciobot.modes.base import Material, ModeContext, Talk


class TemplateMode:
    """One small text material; replace this folder with a real mode when it lands.

    A real mode keeps this exact shape — ``name``, ``build(ctx) -> Material`` and
    ``on_reply(talk, text)`` — and registers itself in ``babciobot.modes``. The runner
    never names a mode, so nothing outside the registry changes.
    """

    name = "template"

    def build(self, ctx: ModeContext) -> Material:
        """Build a placeholder material stamped by the injected clock."""
        now = ctx.clock.now()
        return Material(
            mode=self.name,
            text=f"Template mode ran at {now.isoformat()}. Replace it with a real mode.",
            answer_key="The template has no answer key.",
        )

    def on_reply(self, talk: Talk, text: str) -> str | None:
        """Defer every reply to the coach (LAG-1180 settles the final split)."""
        return None
