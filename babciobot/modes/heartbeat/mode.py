"""The heartbeat mode: a weekly liveness report, not a training material.

Run once a week by the outside scheduler (ADR 0001), it reads the shared database and
posts a short status line to the group so a silent bot is noticed in days, not weeks.
``produces_material = False`` tells the runner to post the report without storing a row
or attaching a Work button. The snapshot reader is injectable because tests must not
need a database.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from babciobot.config import Config
from babciobot.materials.models import Material, Talk
from babciobot.modes.base import ModeContext, ReportDraft
from babciobot.modes.heartbeat.stats import (
    HeartbeatSnapshot,
    read_snapshot,
    render_report,
)

SnapshotReader = Callable[[Config, datetime], HeartbeatSnapshot]


class HeartbeatMode:
    """Report liveness and the week's material count to the shared group."""

    name = "heartbeat"
    produces_material = False

    def __init__(self, *, snapshot_reader: SnapshotReader = read_snapshot) -> None:
        """Args:
        snapshot_reader: Read-only statistics source; defaults to the shared database.
        """
        self._read_snapshot = snapshot_reader

    def build(self, ctx: ModeContext) -> ReportDraft:
        """Build the report text from the clock and the database; send nothing."""
        snapshot = self._read_snapshot(ctx.config, ctx.clock.now())
        return ReportDraft(text=render_report(snapshot))

    def on_reply(self, talk: Talk, material: Material, text: str) -> str | None:
        """Heartbeat has no coaching talk; defer every reply to the coach."""
        return None

    def coach_brief(self, material: Material) -> str:
        """The heartbeat produces no material, so there is nothing to brief."""
        return ""
