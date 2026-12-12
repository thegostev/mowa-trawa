"""The ``/status`` report — the "is it alive" probe from T-06's done-when.

Built as data first (``StatusReport``) and rendered second, so the whole thing is testable
without Telegram, an event loop, or a network. What it reports is chosen for a service
running unattended on a Mac under launchd: the five questions Ania would otherwise have to
ssh in and answer by hand — is it up and for how long, are the chat ids configured yet, is
the database reachable, which models are in use. It also prints the id of the chat it was
called from, which is how the T-03/FYR-180 chat ids get captured in the first place.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from babciobot.config import Config
from babciobot.llm.models import ModelCheck, check_models, configured_models


@dataclass(frozen=True)
class ChatStatus:
    """One configured chat slot and whether its id is known yet."""

    name: str  # "group" or a learner key
    label: str  # human name, e.g. "Ania DM"
    chat_id: int  # 0 while unset
    configured: bool


@dataclass(frozen=True)
class StatusReport:
    """Everything ``/status`` answers, as data. Render with ``as_text``."""

    generated_at: datetime
    uptime: timedelta
    bot_username: str
    bootstrap_mode: bool  # no chat ids configured yet — bot answers anywhere
    chats: tuple[ChatStatus, ...]
    db_path: Path
    db_ok: bool
    db_detail: str
    models: dict[str, str]
    log_path: Path
    run_mode_log_path: Path
    model_check: ModelCheck = ModelCheck(available=None, error="not checked")
    model_uses: dict[str, str] = field(default_factory=dict)

    def as_text(self, current_chat_id: int | None = None) -> str:
        """Render the report as the plain-text message the bot sends.

        **Bootstrap mode redacts the deployment detail.** With no chat ids configured the
        allowlist cannot be enforced, so anyone who finds ``@babciobot`` gets an answer —
        that is the price of the id-capture workflow FYR-180 needs. It is not a reason to
        hand a stranger the absolute SQLite path, the absolute log path and the model ids;
        those say where the bot runs, what it stores and what it costs, and none of them
        are needed to copy a chat id out of the reply. So while the allowlist is empty the
        paths and model ids are replaced by a "configured / not configured" summary. Once
        the ids are in ``config.toml`` the reply is the full report again.

        Args:
            current_chat_id: Id of the chat ``/status`` was called from. Included so Ania
                can read the chat id straight off the reply while filling in [chats].
        """
        redact = self.bootstrap_mode
        lines = [
            f"babciobot @{self.bot_username} — alive",
            f"uptime: {_format_uptime(self.uptime)} "
            f"(since {(self.generated_at - self.uptime):%Y-%m-%d %H:%M:%S %Z})",
        ]

        lines.append("chats:")
        for chat in self.chats:
            value = str(chat.chat_id) if chat.configured else "NOT CONFIGURED (0)"
            lines.append(f"  {chat.label}: {value}")
        if current_chat_id is not None:
            known = next((c.label for c in self.chats if c.chat_id == current_chat_id), None)
            suffix = f" ({known})" if known else " (not in config)"
            lines.append(f"  this chat: {current_chat_id}{suffix}")
        if self.bootstrap_mode:
            lines.append(
                "  ! no chat ids configured — answering everywhere (bootstrap). "
                "Put the ids above into config.toml [chats] and restart."
            )

        lines.append(f"database: {'ok' if self.db_ok else 'PROBLEM'} — {self.db_detail}")
        if not redact:
            lines.append(f"  path: {self.db_path}")

        if redact:
            lines.append(f"models: {len(self.models)} configured (hidden until [chats] is set)")
            lines.append("logs: (hidden until [chats] is set)")
            return "\n".join(lines)

        lines.append(f"models: {self.model_check.summary()}")
        lines.extend(self._model_lines())
        lines.append(
            f"logs: {self.log_path} (bot)\n  run-mode: {self.run_mode_log_path} (mode runs)"
        )
        return "\n".join(lines)

    def _model_lines(self) -> list[str]:
        """One ``where=model [state]`` line per configured model, missing ones first.

        ``where`` is the config table that sets the id (``models.correction``,
        ``modes.flashcards.checker_model``), so the fix is a one-line edit.
        """
        if not self.model_uses:
            return ["  (none configured)"]
        rows = [
            (self._mark(self.model_check.knows(model)), where, model)
            for where, model in self.model_uses.items()
        ]
        rows.sort()
        return [f"  {where}={model} [{mark}]" for mark, where, model in rows]

    @staticmethod
    def _mark(known: bool | None) -> str:
        """Render one model's state for ``/status``."""
        if known is None:
            return "not verified"
        return "ok" if known else "MISSING"


def _format_uptime(delta: timedelta) -> str:
    """Format a timedelta as ``1d 02:03:04`` (days dropped when zero)."""
    total = int(max(delta.total_seconds(), 0))
    days, rest = divmod(total, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes, seconds = divmod(rest, 60)
    if days:
        return f"{days}d {hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _read_only_uri(db_path: Path) -> str:
    """Build a ``file:...?mode=ro`` URI for a path, escaped.

    An f-string is wrong here: SQLite parses everything after the first ``?`` as query
    parameters and treats ``#`` as a fragment, so a perfectly legal directory name like
    ``~/Dropbox/babcio (v2)?draft`` produces a URI that either fails to open or opens
    something else. ``quote`` escapes both, and leaves ``/`` alone.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        The URI to hand to ``sqlite3.connect(..., uri=True)``.
    """
    return f"file:{quote(str(db_path))}?mode=ro"


def check_database(db_path: Path) -> tuple[bool, str]:
    """Probe the SQLite file read-only, without creating it.

    A missing file is reported, not created: the bot must never mask the case where the
    schema (Lane 1 / FYR-182) has not been applied yet.

    Blocking: it opens a file, waits up to two seconds on a lock, and stats the file.
    Callers on the event loop must run it (or :func:`collect_status`, which calls it) in a
    thread — see :func:`babciobot.bot.handlers.status_command`.

    Args:
        db_path: Path to the SQLite database.

    Returns:
        ``(ok, detail)`` — detail is a short human phrase for the status message.
    """
    if not db_path.exists():
        return False, "file missing (schema not applied yet?)"
    try:
        conn = sqlite3.connect(_read_only_uri(db_path), uri=True, timeout=2.0)
    except sqlite3.Error as exc:  # pragma: no cover - platform-specific failure
        return False, f"cannot open: {exc}"
    try:
        rows = conn.execute(
            "select count(*) from sqlite_master where type = 'table'"
        ).fetchone()
        size_kb = db_path.stat().st_size / 1024
        return True, f"{rows[0]} tables, {size_kb:.0f} KB"
    except sqlite3.Error as exc:
        return False, f"query failed: {exc}"
    finally:
        conn.close()


def collect_status(
    config: Config,
    *,
    started_at: datetime,
    now: datetime | None = None,
    lister: Callable[[], tuple[str, ...]] | None = None,
) -> StatusReport:
    """Gather the current status of the bot into a ``StatusReport``.

    Args:
        config: Loaded config — chats, models, storage and log paths.
        started_at: When the process started (aware datetime).
        now: Reference instant; defaults to ``datetime.now`` in ``started_at``'s zone.
        lister: How to read the endpoint's model list (tests pass a fake); defaults to
            the real ``/v1/models`` call. A failing call is reported, never raised.
    """
    moment = now or datetime.now(tz=started_at.tzinfo)

    chats = [
        ChatStatus(
            name="group",
            label="group",
            chat_id=config.chats.group,
            configured=config.chats.is_configured("group"),
        )
    ]
    for key, learner in sorted(config.learners.items()):
        chats.append(
            ChatStatus(
                name=key,
                label=f"{learner.display_name} DM",
                chat_id=config.chats.dms.get(key, 0),
                configured=config.chats.is_configured(key),
            )
        )

    db_ok, db_detail = check_database(config.storage.db_path)

    return StatusReport(
        generated_at=moment,
        uptime=moment - started_at,
        bot_username=config.telegram.bot_username,
        bootstrap_mode=not config.chats.allowed_ids(),
        chats=tuple(chats),
        db_path=config.storage.db_path,
        db_ok=db_ok,
        db_detail=db_detail,
        models=dict(config.models),
        log_path=config.logs.dir / "bot.log",
        run_mode_log_path=config.logs.dir / "run-mode.log",
        model_check=check_models(config, lister=lister),
        model_uses=configured_models(config),
    )


__all__ = [
    "ChatStatus",
    "StatusReport",
    "check_database",
    "collect_status",
]
