"""Tests for the weekly heartbeat mode: report numbers, no material, exit codes.

The heartbeat is the first mode that produces no training material (CONTEXT.md). These
tests pin the two halves of that: the report is built from read-only statistics, and the
runner posts it without touching the material store.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from babciobot.cli import run_mode
from babciobot.config import ModeConfig
from babciobot.modes import get_mode
from babciobot.modes.base import (
    Clock,
    MaterialDraft,
    ModeContext,
    ReportDraft,
)
from babciobot.modes.heartbeat import HeartbeatMode
from babciobot.modes.heartbeat.stats import HeartbeatSnapshot

FROZEN_NOW = datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC)


class FixedClock:
    """A clock frozen at one instant."""

    def __init__(self, moment: datetime = FROZEN_NOW) -> None:
        self._moment = moment

    def now(self) -> datetime:
        """Return the frozen instant."""
        return self._moment


class ExplodingClock:
    """A clock that fails, standing in for a broken system clock."""

    def now(self) -> datetime:
        """Fail the way a broken clock would."""
        raise OSError("system clock unavailable")


@dataclass
class FakeStore:
    """A material store that records calls; the heartbeat must never call it."""

    saved: list[MaterialDraft] = field(default_factory=list)
    marked: list[int] = field(default_factory=list)

    def save(self, material: MaterialDraft) -> int:
        """Record the material and return its id."""
        self.saved.append(material)
        return len(self.saved)

    def mark_posted(self, material_id: int) -> None:
        """Record that a material was posted."""
        self.marked.append(material_id)


class FakePoster:
    """A poster that records reports and failure notices, optionally failing."""

    def __init__(self, *, fail_report: bool = False) -> None:
        self.reports: list[ReportDraft] = []
        self.errors: list[str] = []
        self._fail_report = fail_report

    def post(self, material: MaterialDraft, material_id: int) -> None:
        """Fail: a report mode must not take the material path."""
        raise AssertionError("heartbeat must not post a material")

    def post_report(self, report: ReportDraft) -> None:
        """Record a report, or raise if configured to fail."""
        if self._fail_report:
            raise RuntimeError("telegram is down")
        self.reports.append(report)

    def post_error(self, message: str) -> None:
        """Record the short failure notice sent to the group."""
        self.errors.append(message)


def _snapshot(
    *,
    posted: int = 3,
    last_posted_at: datetime | None = FROZEN_NOW - timedelta(hours=15),
) -> HeartbeatSnapshot:
    """Build the statistics a heartbeat report renders."""
    return HeartbeatSnapshot(
        now=FROZEN_NOW,
        posted_last_7_days=posted,
        last_posted_at=last_posted_at,
    )


def _reader(snapshot: HeartbeatSnapshot) -> Any:
    """Return a snapshot reader that ignores config and clock."""

    def read(config: Any, now: datetime) -> HeartbeatSnapshot:
        return snapshot

    return read


def _ctx(config: Any, clock: Clock | None = None) -> ModeContext:
    """Build a mode context with a controllable clock."""
    return ModeContext(config=config, clock=clock or FixedClock(), repo_root=config.repo_root)


def _run(config: Any, mode: HeartbeatMode, **kwargs: Any) -> int:
    """Run the heartbeat through the real runner with a patched registry."""
    return run_mode.run(
        "heartbeat",
        config,
        clock=kwargs.pop("clock", FixedClock()),
        poster=kwargs.pop("poster", FakePoster()),
        store=kwargs.pop("store", FakeStore()),
        **kwargs,
    )


def test_heartbeat_is_registered_without_material() -> None:
    """The registry exposes the mode, and the contract says it produces no material."""
    mode = get_mode("heartbeat")
    assert mode.name == "heartbeat"
    assert mode.produces_material is False


def test_build_returns_a_report_using_the_injected_reader(tmp_config: Any) -> None:
    """build() reads the snapshot at the clock's instant and renders a ReportDraft."""
    mode = HeartbeatMode(snapshot_reader=_reader(_snapshot()))
    report = mode.build(_ctx(tmp_config))
    assert isinstance(report, ReportDraft)
    assert "3" in report.text
    assert "2026-12-09 18:00 UTC" in report.text


def test_runner_posts_report_and_stores_no_material(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """The no-material path posts the report, saves nothing and marks nothing posted."""
    mode = HeartbeatMode(snapshot_reader=_reader(_snapshot()))
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)
    store, poster = FakeStore(), FakePoster()

    code = _run(tmp_config, mode, store=store, poster=poster)

    assert code == 0
    assert store.saved == [] and store.marked == []
    assert len(poster.reports) == 1
    assert "3" in poster.reports[0].text
    out = capsys.readouterr().out
    assert "posted" in out and "report" in out


def test_disabled_heartbeat_exits_zero_and_posts_nothing(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """Switching the weekly report off in config is a silent, successful no-op."""
    mode = HeartbeatMode(snapshot_reader=_reader(_snapshot()))
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)
    config = dataclasses.replace(
        tmp_config, modes={"heartbeat": ModeConfig(enabled=False)}
    )
    store, poster = FakeStore(), FakePoster()

    code = _run(config, mode, store=store, poster=poster)

    assert code == 0
    assert store.saved == []
    assert poster.reports == [] and poster.errors == []
    assert "disabled" in capsys.readouterr().out


def test_dry_run_builds_the_report_without_posting(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """--dry-run prints the report and sends nothing."""
    mode = HeartbeatMode(snapshot_reader=_reader(_snapshot()))
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)
    poster = FakePoster()

    code = _run(tmp_config, mode, poster=poster, dry_run=True)

    assert code == 0
    assert poster.reports == []
    out = capsys.readouterr().out
    assert "dry-run" in out and "3" in out


def test_poster_failure_exits_one_and_notifies(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """A failed send is a visible failure, not a quiet heartbeat."""
    mode = HeartbeatMode(snapshot_reader=_reader(_snapshot()))
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)
    poster = FakePoster(fail_report=True)

    code = _run(tmp_config, mode, poster=poster)

    assert code == 1
    assert any("telegram is down" in message for message in poster.errors)
    assert "FAILED" in capsys.readouterr().out


def test_stats_failure_exits_one_with_a_clear_line(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """A DB failure while reading the numbers is non-zero and logged, not swallowed."""
    mode = HeartbeatMode(snapshot_reader=_reader_that_fails)
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)
    poster = FakePoster()

    code = _run(tmp_config, mode, poster=poster)

    assert code == 1
    assert "FAILED" in capsys.readouterr().out
    assert any("database locked" in message for message in poster.errors)


def test_clock_failure_exits_one(tmp_config: Any, monkeypatch: Any, capsys: Any) -> None:
    """A broken clock also fails the run loudly; liveness claims need a real time."""
    mode = HeartbeatMode(snapshot_reader=_reader(_snapshot()))
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)

    code = _run(tmp_config, mode, clock=ExplodingClock())

    assert code == 1
    assert "FAILED" in capsys.readouterr().out


def test_mode_claiming_no_material_must_return_a_report(
    tmp_config: Any, monkeypatch: Any
) -> None:
    """The runner rejects a contract violation instead of storing a stray material."""
    class ConfusedMode:
        name = "confused"
        produces_material = False

        def build(self, ctx: Any) -> MaterialDraft:
            return MaterialDraft(mode="confused", text="oops")

        def on_reply(self, talk: Any, text: str) -> str | None:
            return None

    monkeypatch.setattr(run_mode, "get_mode", lambda name: ConfusedMode())
    poster = FakePoster()

    code = _run(tmp_config, ConfusedMode(), poster=poster)  # type: ignore[arg-type]

    assert code == 1
    assert poster.reports == []


def _reader_that_fails(config: Any, now: datetime) -> HeartbeatSnapshot:
    """Stand in for a database that cannot be read."""
    raise RuntimeError("database locked")
