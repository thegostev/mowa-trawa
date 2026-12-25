"""Tests for the one-shot mode runner: exit codes, store/post order, dry-run."""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from babciobot.cli import run_mode
from babciobot.config import GroupConfig, ModeConfig, ModeOverride
from babciobot.db.schema import connect, init_db
from babciobot.materials import MaterialsRepository
from babciobot.modes.base import MaterialDraft, Part

MINIMAL_CONFIG = """
[llm]
base_url = "https://example.invalid/v1"
timeout_seconds = 1
max_retries = 0
retry_backoff_seconds = 0.0

[storage]
db_path = "data/test.db"

[secrets]
env_path = "/nonexistent/babciobot-test.env"
"""


class FixedClock:
    """A clock frozen at one instant."""

    def now(self) -> datetime:
        """Return the frozen instant."""
        return datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


@dataclass
class FakeStore:
    """A material store that records the runner's calls in order."""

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
    """A poster that records posts and failure notices, optionally failing."""

    def __init__(self, *, fail_post: bool = False) -> None:
        self.posts: list[tuple[MaterialDraft, int]] = []
        self.errors: list[str] = []
        self._fail_post = fail_post

    def post(self, material: MaterialDraft, material_id: int) -> None:
        """Record a successful post, or raise if configured to fail."""
        if self._fail_post:
            raise RuntimeError("telegram is down")
        self.posts.append((material, material_id))

    def post_error(self, message: str) -> None:
        """Record the short failure notice sent to the group."""
        self.errors.append(message)


class BrokenMode:
    """A mode whose build always fails, to exercise the runner's failure path."""

    name = "broken"

    def build(self, ctx: Any) -> MaterialDraft:
        """Fail before producing material."""
        raise RuntimeError("build exploded")

    def on_reply(self, talk: Any, text: str) -> str | None:
        """Never called in this test."""
        return None


class DedupeMode:
    """A material mode used to exercise the recent-post guard."""

    name = "dedupe"
    produces_material = True

    def build(self, ctx: Any) -> MaterialDraft:
        """Return a tiny material; the guard must stop this before it is stored."""
        return MaterialDraft(mode=self.name, text="hello", answer_key="the key")

    def on_reply(self, talk: Any, text: str) -> str | None:
        """Never called in this test."""
        return None


def seed_posted(config: Any, mode: str, *, minutes_ago: int) -> None:
    """Store one already-posted material ``minutes_ago`` before the test clock."""
    init_db(config.storage.db_path)
    conn = connect(config.storage.db_path)
    try:
        repository = MaterialsRepository(conn)
        posted = FixedClock().now() - timedelta(minutes=minutes_ago)
        stored = repository.create(
            mode=mode,
            group_slug="main",
            content_json='{"text": "old"}',
            answer_key_json=None,
            now_iso=posted.isoformat(),
        )
        repository.mark_posted(
            stored.id, group_message_id=1, now_iso=posted.isoformat()
        )
    finally:
        conn.close()


class LoudMode:
    """A mode whose exception text is long and multi-line, like a provider error body."""

    name = "loud"
    produces_material = True

    def build(self, ctx: Any) -> MaterialDraft:
        """Fail with a message that must not reach the group verbatim."""
        raise RuntimeError("first line of the failure\n" + "x" * 500)

    def on_reply(self, talk: Any, text: str) -> str | None:
        """Never called in this test."""
        return None


class SeriesMode:
    """A mode whose material is posted as one message per part."""

    name = "series"
    produces_material = True

    def build(self, ctx: Any) -> MaterialDraft:
        """Return two parts, as flashcards does for two sentences."""
        return MaterialDraft(
            mode=self.name,
            text="part one\n\npart two",
            parts=(Part(text="part one"), Part(text="part two")),
        )

    def on_reply(self, talk: Any, text: str) -> str | None:
        """Never called in this test."""
        return None


class SettingsMode:
    """A mode that records the effective config its build saw."""

    name = "settings"
    produces_material = True

    def __init__(self) -> None:
        self.seen: list[ModeConfig] = []

    def build(self, ctx: Any) -> MaterialDraft:
        """Record the resolved [modes.settings] table and return a tiny material."""
        self.seen.append(ctx.config.mode_config(self.name))
        return MaterialDraft(mode=self.name, text="hello")

    def on_reply(self, talk: Any, text: str) -> str | None:
        """Never called in this test."""
        return None


class ContextMode:
    """A mode that records the context its build saw and returns an answer key."""

    name = "context"
    produces_material = True

    def __init__(self) -> None:
        self.contexts: list[Any] = []

    def build(self, ctx: Any) -> MaterialDraft:
        """Record the context and return a tiny material with a key."""
        self.contexts.append(ctx)
        return MaterialDraft(mode=self.name, text="hello", answer_key="the key")

    def on_reply(self, talk: Any, text: str) -> str | None:
        """Never called in this test."""
        return None


def _group_settings_config(config: Any, override: ModeOverride) -> Any:
    """Add one configured group and a [modes.settings] default to a test config."""
    return dataclasses.replace(
        config,
        modes={"settings": ModeConfig(settings={"count": 3})},
        groups={
            "ania-piotr": GroupConfig(
                slug="ania-piotr",
                chat_id=-1001234567890,
                modes={"settings": override},
            )
        },
    )


def _disabled(config: Any) -> Any:
    """Return a copy of the config with the template mode switched off."""
    return dataclasses.replace(config, modes={"template": ModeConfig(enabled=False)})


def test_disabled_mode_exits_zero_and_touches_nothing(tmp_config: Any, capsys: Any) -> None:
    """A mode switched off in config is a successful no-op, so the scheduler stays quiet."""
    store, poster = FakeStore(), FakePoster()
    code = run_mode.run(
        "template", _disabled(tmp_config), store=store, poster=poster, clock=FixedClock()
    )
    assert code == 0
    assert store.saved == [] and store.marked == []
    assert poster.posts == [] and poster.errors == []
    assert "disabled" in capsys.readouterr().out


def test_normal_run_saves_posts_then_marks_posted(tmp_config: Any, capsys: Any) -> None:
    """The run order is build -> store -> post (with the id) -> mark posted."""
    store, poster = FakeStore(), FakePoster()
    code = run_mode.run("template", tmp_config, store=store, poster=poster, clock=FixedClock())
    assert code == 0
    assert len(store.saved) == 1
    assert store.saved[0].mode == "template"
    assert poster.posts == [(store.saved[0], 1)]
    assert store.marked == [1]
    out = capsys.readouterr().out
    assert "posted" in out and "material_id=1" in out


def test_dry_run_builds_but_does_not_store_or_post(tmp_config: Any, capsys: Any) -> None:
    """--dry-run prints the material and leaves the store and group untouched."""
    store, poster = FakeStore(), FakePoster()
    code = run_mode.run(
        "template",
        tmp_config,
        dry_run=True,
        store=store,
        poster=poster,
        clock=FixedClock(),
    )
    assert code == 0
    assert store.saved == [] and store.marked == []
    assert poster.posts == []
    out = capsys.readouterr().out
    assert "dry-run" in out
    assert "2026-01-02" in out  # the built material is previewed


def test_a_recent_post_skips_the_run(tmp_config: Any, monkeypatch: Any, capsys: Any) -> None:
    """Two triggers close together must not post the material twice."""
    config = dataclasses.replace(
        tmp_config, modes={"dedupe": ModeConfig(settings={"min_minutes_between_runs": 60})}
    )
    seed_posted(config, "dedupe", minutes_ago=10)
    monkeypatch.setattr(run_mode, "get_mode", lambda name: DedupeMode())
    store, poster = FakeStore(), FakePoster()

    code = run_mode.run("dedupe", config, store=store, poster=poster, clock=FixedClock())

    assert code == 0
    assert store.saved == [] and poster.posts == []
    out = capsys.readouterr().out
    assert "skipped" in out and "min_minutes_between_runs=60" in out


def test_an_old_post_does_not_skip_the_run(tmp_config: Any, monkeypatch: Any) -> None:
    """Outside the window the mode runs normally, so a daily schedule still posts."""
    config = dataclasses.replace(
        tmp_config, modes={"dedupe": ModeConfig(settings={"min_minutes_between_runs": 60})}
    )
    seed_posted(config, "dedupe", minutes_ago=120)
    monkeypatch.setattr(run_mode, "get_mode", lambda name: DedupeMode())
    store, poster = FakeStore(), FakePoster()

    code = run_mode.run("dedupe", config, store=store, poster=poster, clock=FixedClock())

    assert code == 0
    assert len(store.saved) == 1 and poster.posts


def test_dry_run_ignores_the_recent_post_guard(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """A preview never stores or posts, so a recent material must not block it."""
    config = dataclasses.replace(
        tmp_config, modes={"dedupe": ModeConfig(settings={"min_minutes_between_runs": 60})}
    )
    seed_posted(config, "dedupe", minutes_ago=5)
    monkeypatch.setattr(run_mode, "get_mode", lambda name: DedupeMode())
    store, poster = FakeStore(), FakePoster()

    code = run_mode.run(
        "dedupe", config, dry_run=True, store=store, poster=poster, clock=FixedClock()
    )

    assert code == 0
    assert store.saved == [] and poster.posts == []
    assert "dry-run" in capsys.readouterr().out


def test_bad_dedupe_minutes_exits_one(tmp_config: Any, monkeypatch: Any) -> None:
    """A typo in the knob is a visible config failure, not a silent no-op."""
    config = dataclasses.replace(
        tmp_config,
        modes={"dedupe": ModeConfig(settings={"min_minutes_between_runs": "soon"})},
    )
    monkeypatch.setattr(run_mode, "get_mode", lambda name: DedupeMode())
    poster = FakePoster()

    code = run_mode.run(
        "dedupe", config, store=FakeStore(), poster=poster, clock=FixedClock()
    )

    assert code == 1
    assert any("min_minutes_between_runs" in message for message in poster.errors)


def test_dry_run_is_visible_to_the_mode_context(
    tmp_config: Any, monkeypatch: Any
) -> None:
    """A mode that spends money (picture) can skip it when the runner is dry."""
    mode = ContextMode()
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)

    run_mode.run(
        "context", tmp_config, dry_run=True, store=FakeStore(), poster=FakePoster()
    )

    assert mode.contexts[0].dry_run is True


def test_a_live_run_marks_the_context_not_dry(tmp_config: Any, monkeypatch: Any) -> None:
    """The default context tells every other mode it may do its real work."""
    mode = ContextMode()
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)

    run_mode.run("context", tmp_config, store=FakeStore(), poster=FakePoster())

    assert mode.contexts[0].dry_run is False


def test_dry_run_prints_the_answer_key(tmp_config: Any, monkeypatch: Any, capsys: Any) -> None:
    """The picture done-when needs the scene prompt in the dry-run output."""
    monkeypatch.setattr(run_mode, "get_mode", lambda name: ContextMode())

    run_mode.run(
        "context", tmp_config, dry_run=True, store=FakeStore(), poster=FakePoster()
    )

    assert "answer key: the key" in capsys.readouterr().out


def test_dry_run_previews_each_part_of_a_series(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """--dry-run shows all N messages of a part series and sends nothing."""
    monkeypatch.setattr(run_mode, "get_mode", lambda name: SeriesMode())
    store, poster = FakeStore(), FakePoster()

    code = run_mode.run(
        "series", tmp_config, dry_run=True, store=store, poster=poster, clock=FixedClock()
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "part 1/2: part one" in out
    assert "part 2/2: part two" in out
    assert store.saved == [] and poster.posts == []


def test_group_flag_merges_that_groups_mode_settings(
    tmp_config: Any, monkeypatch: Any
) -> None:
    """A run with --group builds with the group's settings over [modes.<name>]."""
    config = _group_settings_config(tmp_config, ModeOverride(settings={"count": 5}))
    mode = SettingsMode()
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)

    code = run_mode.run(
        "settings",
        config,
        group="ania-piotr",
        store=FakeStore(),
        poster=FakePoster(),
        clock=FixedClock(),
    )

    assert code == 0
    assert mode.seen == [ModeConfig(enabled=True, settings={"count": 5})]


def test_group_flag_can_switch_a_mode_off_for_that_group(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """The group's enabled=false wins without touching the shared default."""
    config = _group_settings_config(tmp_config, ModeOverride(enabled=False))
    mode = SettingsMode()
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)

    code = run_mode.run(
        "settings",
        config,
        group="ania-piotr",
        store=FakeStore(),
        poster=FakePoster(),
        clock=FixedClock(),
    )

    assert code == 0
    assert mode.seen == []
    assert "disabled" in capsys.readouterr().out


def test_unknown_group_exits_one_and_notifies(
    tmp_config: Any, monkeypatch: Any
) -> None:
    """A typo in --group fails loudly instead of posting to the wrong chat."""
    config = _group_settings_config(tmp_config, ModeOverride())
    monkeypatch.setattr(run_mode, "get_mode", lambda name: SettingsMode())
    poster = FakePoster()

    code = run_mode.run(
        "settings",
        config,
        group="nope",
        store=FakeStore(),
        poster=poster,
        clock=FixedClock(),
    )

    assert code == 1
    assert any("Unknown group" in message for message in poster.errors)


def test_live_run_wires_delivery_for_the_resolved_group(
    tmp_config: Any, monkeypatch: Any
) -> None:
    """The real run hands build_live the resolved group, which owns the chat id."""
    config = _group_settings_config(tmp_config, ModeOverride())
    monkeypatch.setattr(run_mode, "get_mode", lambda name: SettingsMode())
    captured: dict[str, Any] = {}
    store, poster = FakeStore(), FakePoster()

    def fake_build_live(run_config: Any, group: Any) -> tuple[Any, Any]:
        captured["group"] = group
        captured["config"] = run_config
        return store, poster

    monkeypatch.setattr(run_mode, "build_live", fake_build_live)

    code = run_mode.run("settings", config, clock=FixedClock())

    assert code == 0
    assert captured["group"].slug == "ania-piotr"
    assert captured["group"].chat_id == -1001234567890
    assert store.saved[0].mode == "settings" and poster.posts


def test_main_accepts_group_flag(tmp_path: Path, capsys: Any) -> None:
    """bin/run-mode <mode> --group <slug> reaches the runner from the command line."""
    path = tmp_path / "c.toml"
    path.write_text(
        MINIMAL_CONFIG + "\n[groups.ania-piotr]\nchat_id = -1001234567890\n",
        encoding="utf-8",
    )
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        code = run_mode.main(
            ["--config", str(path), "template", "--group", "ania-piotr", "--dry-run"]
        )
    finally:
        # main() installs its file handler on the root logger; leave the next test clean.
        for handler in [h for h in root.handlers if h not in before]:
            root.removeHandler(handler)
            handler.close()

    assert code == 0
    assert "group=ania-piotr" in capsys.readouterr().out


def test_build_failure_exits_one_and_notifies(tmp_config: Any, monkeypatch: Any, capsys: Any) -> None:
    """A failure returns non-zero, is logged, and tries to post a short error line."""
    monkeypatch.setattr(run_mode, "get_mode", lambda name: BrokenMode())
    store, poster = FakeStore(), FakePoster()
    code = run_mode.run("broken", tmp_config, store=store, poster=poster, clock=FixedClock())
    assert code == 1
    assert poster.posts == []
    assert any("build exploded" in message for message in poster.errors)
    assert "FAILED" in capsys.readouterr().out


def test_failure_notice_is_one_bounded_line(tmp_config: Any, monkeypatch: Any) -> None:
    """The group gets a pointer, not a provider's raw multi-line error body."""
    monkeypatch.setattr(run_mode, "get_mode", lambda name: LoudMode())
    poster = FakePoster()

    code = run_mode.run(
        "loud", tmp_config, store=FakeStore(), poster=poster, clock=FixedClock()
    )

    assert code == 1
    notice = poster.errors[0]
    assert "\n" not in notice
    assert "first line of the failure" in notice
    assert notice.endswith("…")
    assert len(notice) <= run_mode.MAX_NOTICE_CHARS + 40


def test_unknown_mode_exits_one_and_lists_known_modes(tmp_config: Any) -> None:
    """A typo in the scheduled mode name is a visible failure listing the modes that exist."""
    store, poster = FakeStore(), FakePoster()
    code = run_mode.run("no-such-mode", tmp_config, store=store, poster=poster, clock=FixedClock())
    assert code == 1
    assert poster.errors and "template" in poster.errors[0]


def test_post_failure_exits_one_and_does_not_mark_posted(tmp_config: Any) -> None:
    """A failed send must not be recorded as posted — the next run may retry."""
    store, poster = FakeStore(), FakePoster(fail_post=True)
    code = run_mode.run("template", tmp_config, store=store, poster=poster, clock=FixedClock())
    assert code == 1
    assert len(store.saved) == 1
    assert store.marked == []
    assert any("telegram is down" in message for message in poster.errors)


class UnreachablePoster(FakePoster):
    """A poster that fails at both posting and the failure notice."""

    def post_error(self, message: str) -> None:
        """Fail to deliver the notice too."""
        raise RuntimeError("group unreachable")


def test_failure_notice_failure_still_exits_one(tmp_config: Any) -> None:
    """Failing to announce a failure must not mask the original non-zero exit."""
    poster = UnreachablePoster(fail_post=True)
    code = run_mode.run("template", tmp_config, store=FakeStore(), poster=poster, clock=FixedClock())
    assert code == 1


def test_main_dry_run_exits_zero_and_sends_nothing(tmp_path: Path, capsys: Any) -> None:
    """The real entry point loads config, previews with the template, and sends nothing."""
    config_path = tmp_path / "config.toml"
    config_path.write_text(MINIMAL_CONFIG)
    code = run_mode.main(["--config", str(config_path), "template", "--dry-run"])
    assert code == 0
    assert (tmp_path / "logs" / "run-mode.log").exists()
    assert "dry-run" in capsys.readouterr().out


def test_main_accepts_the_mode_flag(tmp_path: Path) -> None:
    """--mode is an alias for the positional mode name, for one-line shell use."""
    config_path = tmp_path / "config.toml"
    config_path.write_text(MINIMAL_CONFIG)
    assert run_mode.main(["--config", str(config_path), "--mode", "template", "--dry-run"]) == 0


def test_main_requires_a_mode(capsys: Any) -> None:
    """No mode is a usage failure (exit 1), not a silent success."""
    assert run_mode.main([]) == 1
    assert "mode" in capsys.readouterr().err.lower()


def test_main_missing_config_exits_one(tmp_path: Path, capsys: Any) -> None:
    """A missing config is a visible failure with a readable message."""
    code = run_mode.main(["--config", str(tmp_path / "nope.toml"), "template"])
    assert code == 1
    assert "config" in capsys.readouterr().err.lower()


def test_mode_log_never_records_the_bot_token(tmp_config: Any) -> None:
    """httpx logs each request URL at INFO, and a Telegram URL holds the bot token.

    The mode runner must quiet httpx like the long-running bot does, so a mode run
    never writes ``/bot<token>/`` into logs/run-mode.log (LAG-1166 live check).
    """
    import logging

    secret = "123456:SECRET-token_value"
    root = logging.getLogger()
    stale = [h for h in root.handlers if getattr(h, "name", None) == run_mode._HANDLER_TAG]
    for handler in stale:  # an earlier test's file handler would point at its own tmp dir
        root.removeHandler(handler)
    log_path = run_mode._configure_logging(tmp_config)
    logging.getLogger("httpx").info(
        'HTTP Request: POST https://api.telegram.org/bot%s/sendMessage "HTTP/1.1 200 OK"', secret
    )
    for handler in root.handlers:
        handler.flush()
    assert log_path.exists()
    assert secret not in log_path.read_text(encoding="utf-8")


def test_mode_run_writes_its_own_log_not_the_bot_log(tmp_config: Any) -> None:
    """LAG-1222: one log file per process type — a mode run writes run-mode.log only.

    The bot and a mode run used to share one rotating file; RotatingFileHandler is
    not safe across processes (lines can go to a rotated-away file or drop at
    rotation), so the two entries point at separate files now.
    """
    log_path = run_mode._configure_logging(tmp_config)
    assert log_path.name == "run-mode.log"
    assert (tmp_config.logs.dir / "bot.log").exists() is False


def test_the_mode_context_carries_the_resolved_group(
    tmp_config: Any, monkeypatch: Any
) -> None:
    """A mode with per-group state (picture folder) sees which group the run is for."""
    mode = ContextMode()
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)

    run_mode.run("context", tmp_config, store=FakeStore(), poster=FakePoster())

    assert mode.contexts[0].group_slug == tmp_config.resolve_group(None).slug


# --- dead-man ping of the exit code (LAG-1216) ---------------------------------------


class RecordingPinger:
    """A ping transport that records endpoints, optionally failing like the service would."""

    def __init__(self, *, fail: bool = False) -> None:
        self.endpoints: list[str] = []
        self._fail = fail

    def __call__(self, endpoint: str, timeout: float) -> int:
        """Record one request, then succeed or raise."""
        if self._fail:
            raise OSError("healthchecks.io unreachable")
        self.endpoints.append(endpoint)
        return 200


def _with_url(monkeypatch: Any) -> None:
    """Give the template mode a ping URL for the duration of a test."""
    monkeypatch.setenv("HEALTHCHECK_URL_TEMPLATE", "https://hc-ping.com/t1")


def test_a_successful_run_pings_success(tmp_config: Any, monkeypatch: Any) -> None:
    """A finished run tells the mode's check it fired: exit 0, plain ping, exit 0."""
    _with_url(monkeypatch)
    pinger = RecordingPinger()
    code = run_mode.run(
        "template",
        tmp_config,
        store=FakeStore(),
        poster=FakePoster(),
        clock=FixedClock(),
        ping_sender=pinger,
    )
    assert code == 0
    assert pinger.endpoints == ["https://hc-ping.com/t1"]


def test_a_failed_run_pings_fail_and_keeps_the_exit_code(
    tmp_config: Any, monkeypatch: Any, capsys: Any
) -> None:
    """exit 1 pings ``<url>/fail`` and the code is still 1: alerts never rewrite results."""
    monkeypatch.setenv("HEALTHCHECK_URL_BROKEN", "https://hc-ping.com/b1")
    mode = BrokenMode()
    monkeypatch.setattr(run_mode, "get_mode", lambda name: mode)
    pinger = RecordingPinger()
    code = run_mode.run(
        "broken",
        tmp_config,
        store=FakeStore(),
        poster=FakePoster(),
        clock=FixedClock(),
        ping_sender=pinger,
    )
    assert code == 1
    assert pinger.endpoints == ["https://hc-ping.com/b1/fail"]
    out = capsys.readouterr().out
    assert "FAILED" in out


def test_a_dry_run_never_pings(tmp_config: Any, monkeypatch: Any) -> None:
    """--dry-run builds and prints only: no ping, or every manual rehearsal would look alive."""
    _with_url(monkeypatch)
    pinger = RecordingPinger()
    code = run_mode.run(
        "template",
        tmp_config,
        dry_run=True,
        store=FakeStore(),
        poster=FakePoster(),
        clock=FixedClock(),
        ping_sender=pinger,
    )
    assert code == 0
    assert pinger.endpoints == []


def test_a_disabled_mode_pings_success_it_was_still_scheduled(
    tmp_config: Any, monkeypatch: Any
) -> None:
    """Disabled exits 0 without doing anything: the check tracks that the scheduler fired."""
    _with_url(monkeypatch)
    pinger = RecordingPinger()
    code = run_mode.run(
        "template", _disabled(tmp_config), poster=FakePoster(), ping_sender=pinger
    )
    assert code == 0
    assert pinger.endpoints == ["https://hc-ping.com/t1"]


def test_a_broken_ping_never_changes_the_exit_code(
    tmp_config: Any, monkeypatch: Any, caplog: Any
) -> None:
    """The alerting service being down must not fail the mode run, either way."""
    _with_url(monkeypatch)
    monkeypatch.setenv("HEALTHCHECK_URL_BROKEN", "https://hc-ping.com/b1")
    with caplog.at_level(logging.WARNING):
        code_ok = run_mode.run(
            "template",
            tmp_config,
            store=FakeStore(),
            poster=FakePoster(),
            clock=FixedClock(),
            ping_sender=RecordingPinger(fail=True),
        )
        broken = BrokenMode()
        monkeypatch.setattr(run_mode, "get_mode", lambda name: broken)
        code_fail = run_mode.run(
            "broken",
            tmp_config,
            store=FakeStore(),
            poster=FakePoster(),
            clock=FixedClock(),
            ping_sender=RecordingPinger(fail=True),
        )
    assert code_ok == 0
    assert code_fail == 1
    # The transport failure is a warning, not an exception: alerting never breaks the bot.
    assert "ping failed" in caplog.text
    assert "hc-ping.com" not in caplog.text


def test_a_run_without_a_url_pings_nothing(tmp_config: Any, monkeypatch: Any) -> None:
    """No URL for the mode: no transport call, normal run, normal exit code."""
    monkeypatch.delenv("HEALTHCHECK_URL_TEMPLATE", raising=False)
    pinger = RecordingPinger()
    code = run_mode.run(
        "template",
        tmp_config,
        store=FakeStore(),
        poster=FakePoster(),
        clock=FixedClock(),
        ping_sender=pinger,
    )
    assert code == 0
    assert pinger.endpoints == []
