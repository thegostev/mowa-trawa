"""Config loading for babciobot.

Everything changeable lives in ``config.toml`` (TOML, read with stdlib ``tomllib``) and the
``.env`` secrets file — nothing model-, endpoint-, chat- or time-related is hardcoded.
``load_config()`` returns a typed ``Config``; ``get_secret()`` resolves any secret from the
environment, loading the ``.env`` file first if needed (``get_api_key`` and
``get_bot_token`` are the two named wrappers).

Two things the rest of the codebase depends on and that are easy to get wrong:

* **Chat ids are unset until T-03/FYR-180 captures them.** They ship as the ``0`` sentinel
  rather than fake numbers, and asking for one before it is set raises a ``ConfigError``
  that spells out the fix. Nothing crashes merely because they are unset — the bot boots
  in bootstrap mode so Ania can read the ids off ``/status``.
* **Learners are identity only.** Daily timing moved to the outside scheduler (ADR 0001);
  what remains per learner is the slug used as a key and the display name the bot uses.
"""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date as dt_date
from enum import StrEnum
from pathlib import Path
from typing import cast

# Chat ids are Telegram integers (negative for groups); 0 is never valid, so it is the
# "not captured yet" sentinel. Written out so grep finds every place that assumes it.
UNSET_CHAT_ID = 0

# The slug a run uses when config.toml predates [groups.<slug>]: its one group is the
# [chats] group. Keeps an existing config working until the human adds a group table.
LEGACY_GROUP_SLUG = "main"

# Coach languages the product supports; the coach package keeps the same set and a test
# guards against drift (config must not import coach — dependency direction).
COACH_LANGUAGES = frozenset({"uk", "pl", "en", "ru"})
DEFAULT_COACH_LANGUAGE = "uk"

# Weekday tokens a ``weekly`` schedule accepts, in calendar order (Monday first).
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

#: Path parts that mark a synced notes folder. The live DB must stay out of them.
SYNCED_MARKERS = ("/Documents/Obsidian/", "iCloud~md~obsidian", "/Mobile Documents/")

#: Default SQLite path: next to .env, outside the repo and any synced vault (LAG-1453).
DEFAULT_DB_PATH = Path("~/Projects/babciobot/babciobot.db")


def is_synced_path(path: Path) -> bool:
    """Return True if ``path`` sits inside a synced notes folder."""
    text = str(path)
    return any(marker in text for marker in SYNCED_MARKERS)


def _as_int(value: object) -> int:
    """Coerce a TOML scalar to int; TypeError/ValueError when it is not numeric."""
    return int(cast("int | str", value))


def _as_float(value: object) -> float:
    """Coerce a TOML scalar to float; TypeError/ValueError when it is not numeric."""
    return float(cast("int | float | str", value))


class ConfigError(Exception):
    """Raised when config is missing, malformed, or incomplete."""


@dataclass(frozen=True)
class LlmConfig:
    """LLM transport settings — the one retry/timeout policy."""

    base_url: str
    timeout_seconds: float
    max_retries: int  # retry count for transport + JSON-validation failures
    retry_backoff_seconds: float


@dataclass(frozen=True)
class SecretsConfig:
    """Path to the ``.env`` file holding ``OLLAMA_API_KEY`` (outside the repo/vault)."""

    env_path: Path


@dataclass(frozen=True)
class StorageConfig:
    """Where the SQLite database lives (outside the synced vault and repo)."""

    db_path: Path = DEFAULT_DB_PATH  # "~" expanded; relative paths resolve against the repo root


@dataclass(frozen=True)
class TelegramConfig:
    """Long-polling transport settings for the bot (no public IP, so no webhook)."""

    token_env_var: str  # name of the env var / .env key holding the BotFather token
    bot_username: str  # without the leading @; used to detect group mentions
    poll_interval_seconds: float
    poll_timeout_seconds: int  # long-poll hold time on getUpdates
    drop_pending_updates: bool  # discard the backlog on start (avoid replaying old drills)


@dataclass(frozen=True)
class LogConfig:
    """Where the bot writes its rotating log files (launchd reads them — FYR-184)."""

    dir: Path  # absolute, resolved against the repo root
    level: str
    max_bytes: int
    backup_count: int


@dataclass(frozen=True)
class HealthchecksConfig:
    """``[healthchecks]`` — dead-man pings to an outside check service (LAG-1216).

    Only the switches live here; the ping URLs are secrets in the ``.env`` file
    (``HEALTHCHECK_URL_BOT``, ``HEALTHCHECK_URL_<MODE>``) and the check periods are set in
    the service's web UI. ``enabled = false`` turns every ping off without editing ``.env``.
    """

    enabled: bool = True
    timeout_seconds: float = 10.0


@dataclass(frozen=True)
class ExamConfig:
    """The telc exam the learner is working toward; ``None`` means no countdown."""

    date: dt_date | None = None


@dataclass(frozen=True)
class CoachConfig:
    """``[coach]`` — how a coaching talk behaves, independent of any one learner.

    ``talk_idle_minutes`` is the silence after which the next DM closes the open talk
    (ADR 0003). The close is lazy: no timer ever runs.
    """

    talk_idle_minutes: int = 60


class ScheduleKind(StrEnum):
    """How a mode's ``schedule`` repeats: every day, or one day of the week."""

    DAILY = "daily"
    WEEKLY = "weekly"


@dataclass(frozen=True)
class ModeSchedule:
    """A mode's ``schedule`` value: when the scheduler should run it (LAG-1430).

    ``weekday`` is one of :data:`WEEKDAYS` for a weekly schedule and ``None`` for a daily
    one. ``hour`` and ``minute`` are on the 24-hour clock.
    """

    kind: ScheduleKind
    weekday: str | None
    hour: int
    minute: int


@dataclass(frozen=True)
class ModeConfig:
    """One mode's ``[modes.<name>]`` table: its on/off switch plus mode-specific knobs.

    ``settings`` holds every key except ``enabled`` and ``schedule`` unchanged, so a mode
    can grow its own knobs without changing this parser. ``schedule`` is typed so the
    scheduler reads a parsed value, not a string. An unlisted mode is enabled with no
    settings and no schedule.
    """

    enabled: bool = True
    schedule: ModeSchedule | None = None
    settings: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ModeOverride:
    """One mode's settings inside a group: an optional switch plus settings overrides.

    ``enabled`` and ``schedule`` are ``None`` when the group sets neither, so a group can
    tune a mode's settings without turning the shared default on or off or moving its time.
    """

    enabled: bool | None = None
    schedule: ModeSchedule | None = None
    settings: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class GroupConfig:
    """One Telegram group's training setup: its chat id and per-plugin overrides.

    The slug is the stable key stored on every training material
    (``materials.group_slug``, LAG-1201); the human picks it in ``config.toml``.
    """

    slug: str
    chat_id: int
    modes: dict[str, ModeOverride] = field(default_factory=dict)


@dataclass(frozen=True)
class ChatsConfig:
    """The three Telegram chat ids: the shared group and one DM per learner.

    All of them are ``UNSET_CHAT_ID`` until T-03/FYR-180 captures them from a real
    conversation. Unset is a normal, expected state — see ``require``.
    """

    group: int
    dms: dict[str, int] = field(default_factory=dict)  # learner key -> DM chat id

    def is_configured(self, name: str) -> bool:
        """Return True if the named chat (``group`` or a learner key) has a real id."""
        if name == "group":
            return self.group != UNSET_CHAT_ID
        return self.dms.get(name, UNSET_CHAT_ID) != UNSET_CHAT_ID

    def unconfigured(self) -> list[str]:
        """Return the names of the chats still holding the unset sentinel, sorted."""
        names = [n for n in self.dms if not self.is_configured(n)]
        if not self.is_configured("group"):
            names.append("group")
        return sorted(names)

    def allowed_ids(self) -> set[int]:
        """Return every configured chat id — the bot's allowlist. May be empty."""
        ids = {cid for cid in self.dms.values() if cid != UNSET_CHAT_ID}
        if self.group != UNSET_CHAT_ID:
            ids.add(self.group)
        return ids

    def require(self, name: str) -> int:
        """Return a configured chat id.

        Args:
            name: ``"group"`` or a learner key such as ``"ania"``.

        Raises:
            ConfigError: if the chat is unknown or still unset, with the exact fix.
        """
        if name != "group" and name not in self.dms:
            known = ", ".join(sorted(["group", *self.dms])) or "(none)"
            raise ConfigError(f"Unknown chat {name!r}. Known chats: {known}.")
        if not self.is_configured(name):
            raise ConfigError(
                f"Chat id for {name!r} is not configured yet (still {UNSET_CHAT_ID}). "
                f"Fix: start the bot, send it a message from that chat, run /status there "
                f"— it prints the chat id — then put that number in config.toml under "
                f"[chats] as {name} = <id> and restart. Group ids are negative."
            )
        return self.group if name == "group" else self.dms[name]


@dataclass(frozen=True)
class LearnerConfig:
    """One learner: their stable key and how the bot addresses them."""

    key: str  # stable id used in [chats] and as the DB foreign key
    display_name: str
    coach_language: str = DEFAULT_COACH_LANGUAGE  # code from COACH_LANGUAGES; default Ukrainian


@dataclass(frozen=True)
class ImagesConfig:
    """Image-generation settings — provider switch, model id, request timeout (LAG-1176).

    ``provider`` selects the implementation in :mod:`babciobot.images.registry`; a local
    Ollama image model can be added later without touching the callers.
    """

    provider: str = "gemini"
    model: str = "gemini-3.1-flash-image"
    timeout_seconds: float = 60.0  # generation usually takes 5-15 s


@dataclass(frozen=True)
class SpeechConfig:
    """``[speech]`` — how a Telegram voice note becomes a transcript (LAG-1171).

    The backend is a one-line switch (Superwhisper today). ``mode_key`` is Superwhisper's
    generated key for the Mowa mode; the display name is the stable part, so the
    transcriber falls back to looking the mode up by name. ``restore_mode_key`` is the mode
    the shared Mac is returned to after each note (the meetings daemon uses ``custom``).
    """

    backend: str = "superwhisper"
    mode_key: str = "mowa"
    restore_mode_key: str = "custom"
    recordings_dir: Path = Path("~/Documents/superwhisper/recordings")
    modes_dir: Path = Path("~/Documents/superwhisper/modes")
    lock_path: Path = Path("~/.superwhisper.lock")
    timeout_seconds: float = 120.0
    lock_timeout_seconds: int = 120
    max_seconds: int = 180
    hint_enabled: bool = True
    hint_model: str = "gemini-3.8-flash"
    hint_timeout_seconds: float = 30.0


@dataclass(frozen=True)
class Config:
    """Resolved config — all knobs from ``config.toml`` plus the repo root."""

    repo_root: Path
    llm: LlmConfig
    secrets: SecretsConfig
    storage: StorageConfig
    telegram: TelegramConfig
    logs: LogConfig
    chats: ChatsConfig
    models: dict[str, str] = field(default_factory=dict)
    model_fallbacks: dict[str, str] = field(default_factory=dict)
    learners: dict[str, LearnerConfig] = field(default_factory=dict)
    images: ImagesConfig = field(default_factory=ImagesConfig)
    speech: SpeechConfig = field(default_factory=SpeechConfig)
    exam: ExamConfig = field(default_factory=ExamConfig)
    healthchecks: HealthchecksConfig = field(default_factory=HealthchecksConfig)
    modes: dict[str, ModeConfig] = field(default_factory=dict)
    groups: dict[str, GroupConfig] = field(default_factory=dict)
    coach: CoachConfig = field(default_factory=CoachConfig)

    def learner_for_chat(self, chat_id: int) -> LearnerConfig | None:
        """Return the learner whose DM this chat id is, or None (group/unknown)."""
        for key, cid in self.chats.dms.items():
            if cid != UNSET_CHAT_ID and cid == chat_id:
                return self.learners.get(key)
        return None

    def model_for(self, job: str) -> str:
        """Return the configured model id for a job.

        Falls back to the ``default`` entry in ``[models]`` when the job has no
        explicit model, so a new job works before it is named in config. Raises
        ``ConfigError`` when neither the job nor a default is configured.
        """
        model = self.models.get(job) or self.models.get("default")
        if model:
            return model
        known = ", ".join(sorted(k for k in self.models if k != "default")) or "(none configured)"
        raise ConfigError(
            f"No model configured for job {job!r} and no [models] default set. "
            f"Add a [models] line in config.toml. Known jobs: {known}."
        )

    def fallback_model_for(self, job: str) -> str | None:
        """Return the fallback model for a job, or None when no fallback is configured.

        Resolves ``[models.fallback]`` like ``[models]`` resolves primaries: the job's own
        entry first, then ``default``.
        """
        return self.model_fallbacks.get(job) or self.model_fallbacks.get("default")

    def mode_config(self, name: str) -> ModeConfig:
        """Return one mode's config, defaulting to enabled when it has no table."""
        return self.modes.get(name, ModeConfig())

    def resolve_group(self, slug: str | None) -> GroupConfig:
        """Return the group a run posts for, by slug or by the only configured group.

        With no ``[groups.<slug>]`` table at all, a config predating LAG-1201 resolves to
        one legacy group keyed :data:`LEGACY_GROUP_SLUG` whose chat id is ``[chats] group``.
        The chat id may still be the unset sentinel: a dry run needs no chat, and a live
        run fails with the fix in :class:`babciobot.delivery.Delivery`.

        Raises:
            ConfigError: if ``slug`` names no group, or if several groups exist and no
                slug was given.
        """
        if slug is not None:
            group = self.groups.get(slug)
            if group is None:
                known = ", ".join(sorted(self.groups)) or "(none configured)"
                raise ConfigError(
                    f"Unknown group {slug!r}. Groups in config.toml: {known}. "
                    f"Add [groups.{slug}] with a chat_id, or fix the typo."
                )
            return group
        if len(self.groups) == 1:
            return next(iter(self.groups.values()))
        if len(self.groups) > 1:
            known = ", ".join(sorted(self.groups))
            raise ConfigError(f"More than one group is configured ({known}); pass --group <slug>.")
        return GroupConfig(slug=LEGACY_GROUP_SLUG, chat_id=self.chats.group)

    def for_group(self, group: GroupConfig) -> Config:
        """Return a copy whose ``[modes.<name>]`` tables carry this group's overrides.

        A mode reads ``ctx.config.mode_config(name)``, so resolving the group once here keeps
        every mode unaware of groups: its knobs simply have the group's values.
        """
        modes = dict(self.modes)
        for name, override in group.modes.items():
            base = modes.get(name, ModeConfig())
            modes[name] = ModeConfig(
                enabled=base.enabled if override.enabled is None else override.enabled,
                schedule=base.schedule if override.schedule is None else override.schedule,
                settings={**base.settings, **override.settings},
            )
        return replace(self, modes=modes)


def _load_dotenv(path: Path, *, overwrite: bool = False) -> None:
    """Parse a minimal KEY=VALUE .env file into os.environ.

    Skips blank lines and ``#`` comments. Existing env vars are preserved unless
    ``overwrite`` is set. Values may be bare or single/double-quoted.
    """
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if overwrite or key not in os.environ:
            os.environ[key] = value


def get_secret(config: Config, env_var: str, *, hint: str = "") -> str:
    """Resolve a secret from the environment, loading the .env file if needed.

    One resolution order for every secret in the project: process environment first, then
    the ``[secrets] env_path`` file, then a clear error naming both places.

    Args:
        config: Loaded config (its ``secrets.env_path`` is the fallback file).
        env_var: Name of the environment variable / ``.env`` key.
        hint: Extra sentence appended to the error, e.g. where to get the value.

    Raises:
        ConfigError: if the secret is absent after loading the .env file.
    """
    if env_var not in os.environ:
        _load_dotenv(config.secrets.env_path)
    value = os.environ.get(env_var)
    if not value:
        message = (
            f"{env_var} not set. Either export it or add it to "
            f"{config.secrets.env_path} (see .env.example)."
        )
        if hint:
            message = f"{message} {hint}"
        raise ConfigError(message)
    return value


#: The macOS Keychain item holding the Gemini key (shared by images and speech).
KEYCHAIN_GEMINI_SERVICE = "gemini-api-key"


def _keychain_secret(service: str) -> str | None:
    """Read a generic password from the macOS Keychain; None when it is absent."""
    try:
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-s",
                service,
                "-a",
                os.environ.get("USER", ""),
                "-w",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    value = result.stdout.strip()
    return value or None


def get_gemini_key(
    config: Config,
    *,
    keychain: Callable[[str], str | None] | None = None,
) -> str:
    """Resolve ``GEMINI_API_KEY`` from env/.env, then the macOS Keychain.

    Scheduled mode runs have no exported key, so the Keychain item is the normal path.
    Both the image provider and the pronunciation hint use this one resolver.

    Args:
        config: Loaded config; ``secrets.env_path`` is the .env fallback.
        keychain: Override the Keychain reader (tests pass a fake).

    Raises:
        ConfigError: if the key is in none of the three places.
    """
    try:
        return get_secret(config, "GEMINI_API_KEY")
    except ConfigError:
        pass
    resolver = keychain if keychain is not None else _keychain_secret
    value = resolver(KEYCHAIN_GEMINI_SERVICE)
    if value:
        return value
    raise ConfigError(
        "GEMINI_API_KEY not set. Export it, add it to "
        f"{config.secrets.env_path}, or store it in the macOS Keychain item "
        f"{KEYCHAIN_GEMINI_SERVICE!r} (see .env.example)."
    )


def get_api_key(config: Config, *, env_var: str = "OLLAMA_API_KEY") -> str:
    """Resolve the LLM API key. Thin wrapper over ``get_secret``.

    Raises:
        ConfigError: if the key is absent after loading the .env file.
    """
    return get_secret(config, env_var)


def get_bot_token(config: Config) -> str:
    """Resolve the Telegram bot token named by ``[telegram] token_env_var``.

    Raises:
        ConfigError: if the token is absent after loading the .env file.
    """
    return get_secret(
        config,
        config.telegram.token_env_var,
        hint="The token comes from BotFather; keep the .env file chmod 600 and never commit it.",
    )


def _parse_telegram(raw: dict[str, object]) -> TelegramConfig:
    """Build TelegramConfig from the ``[telegram]`` table, defaults for anything absent.

    Raises:
        ConfigError: if a value is present but not coercible.
    """
    try:
        return TelegramConfig(
            token_env_var=str(raw.get("token_env_var", "TELEGRAM_BOT_TOKEN")),
            bot_username=str(raw.get("bot_username", "babciobot")).lstrip("@"),
            poll_interval_seconds=_as_float(raw.get("poll_interval_seconds", 1.0)),
            poll_timeout_seconds=_as_int(raw.get("poll_timeout_seconds", 30)),
            drop_pending_updates=bool(raw.get("drop_pending_updates", True)),
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Bad [telegram] value: {exc}") from exc


def _parse_logs(raw: dict[str, object], repo_root: Path) -> LogConfig:
    """Build LogConfig from the ``[logs]`` table; relative dirs resolve against the repo.

    Raises:
        ConfigError: if a value is present but not coercible.
    """
    log_dir = Path(str(raw.get("dir", "logs"))).expanduser()
    if not log_dir.is_absolute():
        log_dir = repo_root / log_dir
    try:
        return LogConfig(
            dir=log_dir,
            level=str(raw.get("level", "INFO")).upper(),
            max_bytes=_as_int(raw.get("max_bytes", 1_000_000)),
            backup_count=_as_int(raw.get("backup_count", 5)),
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Bad [logs] value: {exc}") from exc


def _parse_learners(raw: dict[str, object]) -> dict[str, LearnerConfig]:
    """Build the learner table from ``[learners.<key>]`` sub-tables.

    Raises:
        ConfigError: on a missing key or a sub-table that is not a table.
    """
    learners: dict[str, LearnerConfig] = {}
    for key, body in raw.items():
        if not isinstance(body, dict):
            raise ConfigError(
                f"[learners.{key}] must be a table with display_name."
            )
        try:
            display_name = str(body["display_name"])
        except KeyError as exc:
            raise ConfigError(f"Missing [learners.{key}] key: {exc}") from exc
        raw_language = str(body.get("coach_language", DEFAULT_COACH_LANGUAGE)).strip().lower()
        if raw_language not in COACH_LANGUAGES:
            supported = ", ".join(sorted(COACH_LANGUAGES))
            raise ConfigError(
                f"Bad coach_language {raw_language!r} for learner {key!r}: use one of "
                f"{supported} (default {DEFAULT_COACH_LANGUAGE!r})."
            )
        learners[str(key)] = LearnerConfig(
            key=str(key),
            display_name=display_name,
            coach_language=raw_language,
        )
    return learners


def _parse_chat_id(name: str, value: object) -> int:
    """Coerce one chat id, with an error that says what a chat id looks like.

    Raises:
        ConfigError: if the value is not an integer.
    """
    try:
        return _as_int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"Bad chat id for {name!r}: {value!r} is not an integer. Chat ids are "
            f"plain numbers (negative for groups), or {UNSET_CHAT_ID} when not yet known."
        ) from exc


def _parse_chats(
    raw: dict[str, object],
    learners: dict[str, LearnerConfig],
) -> ChatsConfig:
    """Build ChatsConfig from ``[chats]``; every learner gets a slot, unset by default.

    Raises:
        ConfigError: on a non-integer id or a key that matches no learner (a typo would
            otherwise silently leave a DM unconfigured).
    """
    unknown = sorted(set(raw) - {"group"} - set(learners))
    if unknown:
        known = ", ".join(sorted(["group", *learners]))
        raise ConfigError(
            f"[chats] has entries with no matching learner: {', '.join(unknown)}. "
            f"Known chats: {known}. Add a [learners.<key>] table or fix the typo."
        )

    group = _parse_chat_id("group", raw.get("group", UNSET_CHAT_ID))
    dms = {key: _parse_chat_id(key, raw.get(key, UNSET_CHAT_ID)) for key in learners}
    return ChatsConfig(group=group, dms=dms)


_SCHEDULE_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _parse_schedule(value: object, where: str) -> ModeSchedule:
    """Parse ``daily HH:MM`` or ``weekly <mon..sun> HH:MM`` into a ModeSchedule.

    Args:
        value: The raw TOML value; only a string with one of the two forms is accepted.
        where: The config table's path (e.g. ``[modes.flashcards]``), named in the error.

    Raises:
        ConfigError: naming the bad value and the two accepted forms.
    """
    text = value.strip().lower() if isinstance(value, str) else ""
    parts = text.split()
    weekday: str | None = None
    time_text = ""
    if len(parts) == 2 and parts[0] == ScheduleKind.DAILY:
        time_text = parts[1]
    elif (
        len(parts) == 3
        and parts[0] == ScheduleKind.WEEKLY
        and parts[1] in WEEKDAYS
    ):
        weekday, time_text = parts[1], parts[2]
    match = _SCHEDULE_TIME.match(time_text)
    if match is None:
        raise ConfigError(
            f"Bad schedule {value!r} in {where}: use \"daily HH:MM\" or "
            f"\"weekly <mon..sun> HH:MM\", 24-hour clock, e.g. \"daily 07:30\" or "
            f"\"weekly sun 19:00\"."
        )
    return ModeSchedule(
        kind=ScheduleKind.DAILY if weekday is None else ScheduleKind.WEEKLY,
        weekday=weekday,
        hour=int(match.group(1)),
        minute=int(match.group(2)),
    )


def _parse_group_modes(slug: str, raw: object) -> dict[str, ModeOverride]:
    """Build one group's per-plugin overrides from its ``modes`` sub-tables.

    Raises:
        ConfigError: if ``modes`` or a mode body is not a table, ``enabled`` is not a
            boolean, or ``schedule`` is malformed.
    """
    if not isinstance(raw, dict):
        raise ConfigError(
            f"[groups.{slug}.modes] must be a table of [groups.{slug}.modes.<name>] "
            f"overrides."
        )
    overrides: dict[str, ModeOverride] = {}
    for name, body in raw.items():
        where = f"[groups.{slug}.modes.{name}]"
        if not isinstance(body, dict):
            raise ConfigError(
                f"{where} must be a table with optional 'enabled', 'schedule' "
                f"and mode-specific knobs."
            )
        enabled = body.get("enabled")
        if enabled is not None and not isinstance(enabled, bool):
            raise ConfigError(f"{where} enabled must be true or false, got {enabled!r}.")
        schedule = (
            _parse_schedule(body["schedule"], where) if "schedule" in body else None
        )
        settings = {
            str(key): value
            for key, value in body.items()
            if key not in ("enabled", "schedule")
        }
        overrides[str(name)] = ModeOverride(
            enabled=enabled, schedule=schedule, settings=settings
        )
    return overrides


def _parse_groups(
    raw: dict[str, object],
    chats: ChatsConfig,
) -> dict[str, GroupConfig]:
    """Build the group table from ``[groups.<slug>]`` sub-tables (LAG-1201).

    A group's ``chat_id`` falls back to ``[chats] group`` when omitted, so one chat id in
    config.toml is enough until more groups arrive.

    Raises:
        ConfigError: if a group body is not a table or a chat id is not an integer.
    """
    groups: dict[str, GroupConfig] = {}
    for slug, body in raw.items():
        if not isinstance(body, dict):
            raise ConfigError(
                f"[groups.{slug}] must be a table with a chat_id and optional "
                f"[groups.{slug}.modes.<name>] overrides."
            )
        chat_id = _parse_chat_id(
            f"groups.{slug}.chat_id", body.get("chat_id", chats.group)
        )
        groups[str(slug)] = GroupConfig(
            slug=str(slug),
            chat_id=chat_id,
            modes=_parse_group_modes(str(slug), body.get("modes", {})),
        )
    return groups


def _parse_images(raw: dict[str, object]) -> ImagesConfig:
    """Build ImagesConfig from the ``[images]`` table; defaults when values are absent.

    Raises:
        ConfigError: if a value is present but not coercible or empty.
    """
    provider = str(raw.get("provider", ImagesConfig.provider)).strip().lower()
    model = str(raw.get("model", ImagesConfig.model)).strip()
    if not provider:
        raise ConfigError("[images] provider must not be empty. Use \"gemini\".")
    if not model:
        raise ConfigError("[images] model must not be empty. Use \"gemini-3.1-flash-image\".")
    try:
        timeout_seconds = _as_float(raw.get("timeout_seconds", ImagesConfig.timeout_seconds))
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Bad [images] value: {exc}") from exc
    if timeout_seconds <= 0:
        raise ConfigError("[images] timeout_seconds must be positive.")
    return ImagesConfig(provider=provider, model=model, timeout_seconds=timeout_seconds)


def _parse_speech(raw: object, repo_root: Path) -> SpeechConfig:
    """Build ``SpeechConfig`` from the optional ``[speech]`` table.

    ``~`` in a path is expanded; a relative path resolves against the repo root.

    Raises:
        ConfigError: if ``[speech]`` is not a table or a value is not coercible.
    """
    if not isinstance(raw, dict):
        raise ConfigError(
            "[speech] must be a table, e.g. [speech] / backend = \"superwhisper\"."
        )

    def path_of(key: str, default: Path) -> Path:
        value = Path(str(raw.get(key, default))).expanduser()
        return value if value.is_absolute() else repo_root / value

    try:
        timeout_seconds = _as_float(
            raw.get("timeout_seconds", SpeechConfig.timeout_seconds)
        )
        lock_timeout_seconds = _as_int(
            raw.get("lock_timeout_seconds", SpeechConfig.lock_timeout_seconds)
        )
        max_seconds = _as_int(raw.get("max_seconds", SpeechConfig.max_seconds))
        hint_timeout_seconds = _as_float(
            raw.get("hint_timeout_seconds", SpeechConfig.hint_timeout_seconds)
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Bad [speech] value: {exc}") from exc
    if timeout_seconds <= 0 or lock_timeout_seconds <= 0 or max_seconds <= 0:
        raise ConfigError("[speech] timeout, lock timeout and max_seconds must be positive.")
    if hint_timeout_seconds <= 0:
        raise ConfigError("[speech] hint_timeout_seconds must be positive.")
    return SpeechConfig(
        backend=str(raw.get("backend", SpeechConfig.backend)).strip().lower(),
        hint_enabled=bool(raw.get("hint_enabled", SpeechConfig.hint_enabled)),
        hint_model=str(raw.get("hint_model", SpeechConfig.hint_model)).strip(),
        hint_timeout_seconds=hint_timeout_seconds,
        mode_key=str(raw.get("mode_key", SpeechConfig.mode_key)).strip(),
        restore_mode_key=str(
            raw.get("restore_mode_key", SpeechConfig.restore_mode_key)
        ).strip(),
        recordings_dir=path_of("recordings_dir", SpeechConfig.recordings_dir),
        modes_dir=path_of("modes_dir", SpeechConfig.modes_dir),
        lock_path=path_of("lock_path", SpeechConfig.lock_path),
        timeout_seconds=timeout_seconds,
        lock_timeout_seconds=lock_timeout_seconds,
        max_seconds=max_seconds,
    )


def _parse_exam_date(value: object) -> dt_date | None:
    """Parse a strict ISO ``YYYY-MM-DD`` date; empty or absent means no exam date.

    Raises:
        ConfigError: if the value is not an exact ISO date.
    """
    if value is None or value == "":
        return None
    text = str(value)
    try:
        parsed = dt_date.fromisoformat(text)
    except ValueError as exc:
        raise ConfigError(
            f"Bad exam date {text!r}: use ISO YYYY-MM-DD, e.g. \"2027-01-22\", "
            "or leave it empty/absent."
        ) from exc
    if parsed.isoformat() != text:
        raise ConfigError(
            f"Bad exam date {text!r}: use strict ISO YYYY-MM-DD, e.g. \"2027-01-22\", "
            "or leave it empty/absent."
        )
    return parsed


def _parse_exam(raw: object) -> ExamConfig:
    """Build ExamConfig from the optional ``[exam]`` table.

    Raises:
        ConfigError: if ``[exam]`` is not a table or its ``date`` is malformed.
    """
    if not isinstance(raw, dict):
        raise ConfigError(
            "[exam] must be a table with an optional date key, "
            "e.g. [exam] / date = \"2027-01-22\"."
        )
    return ExamConfig(date=_parse_exam_date(raw.get("date")))


def _parse_coach(raw: object) -> CoachConfig:
    """Build ``CoachConfig`` from the optional ``[coach]`` table.

    Raises:
        ConfigError: if ``[coach]`` is not a table or ``talk_idle_minutes`` is not a
            positive whole number.
    """
    if not isinstance(raw, dict):
        raise ConfigError(
            "[coach] must be a table, e.g. [coach] / talk_idle_minutes = 60."
        )
    value = raw.get("talk_idle_minutes", 60)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(
            f"Bad [coach] talk_idle_minutes {value!r}: use a positive whole number of "
            "minutes (the default is 60)."
        )
    return CoachConfig(talk_idle_minutes=value)


def _parse_healthchecks(raw: object) -> HealthchecksConfig:
    """Build ``HealthchecksConfig`` from the optional ``[healthchecks]`` table.

    Absent is the shipped state: pings enabled, and with no URL in ``.env`` nothing is
    pinged. URLs are not read here — they are secrets and live in the environment.

    Raises:
        ConfigError: if ``[healthchecks]`` is not a table or a value is not coercible.
    """
    if not isinstance(raw, dict):
        raise ConfigError(
            "[healthchecks] must be a table, e.g. [healthchecks] / enabled = true."
        )
    enabled = raw.get("enabled", HealthchecksConfig.enabled)
    if not isinstance(enabled, bool):
        raise ConfigError(
            f"[healthchecks] enabled must be true or false, got {enabled!r}."
        )
    try:
        timeout_seconds = _as_float(
            raw.get("timeout_seconds", HealthchecksConfig.timeout_seconds)
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Bad [healthchecks] value: {exc}") from exc
    if timeout_seconds <= 0:
        raise ConfigError("[healthchecks] timeout_seconds must be positive.")
    return HealthchecksConfig(enabled=enabled, timeout_seconds=timeout_seconds)


def _parse_modes(raw: dict[str, object]) -> dict[str, ModeConfig]:
    """Build the mode table from ``[modes.<name>]`` sub-tables.

    Raises:
        ConfigError: if a mode's body is not a table, ``enabled`` is not a boolean, or
            ``schedule`` is malformed.
    """
    modes: dict[str, ModeConfig] = {}
    for name, body in raw.items():
        if not isinstance(body, dict):
            raise ConfigError(
                f"[modes.{name}] must be a table with an 'enabled' boolean and, "
                f"optionally, a 'schedule' and mode-specific knobs."
            )
        enabled = body.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigError(
                f"[modes.{name}] enabled must be true or false, got {enabled!r}."
            )
        schedule = (
            _parse_schedule(body["schedule"], f"[modes.{name}]")
            if "schedule" in body
            else None
        )
        settings = {
            str(key): value
            for key, value in body.items()
            if key not in ("enabled", "schedule")
        }
        modes[str(name)] = ModeConfig(enabled=enabled, schedule=schedule, settings=settings)
    return modes


def _parse_model_fallbacks(raw: object) -> dict[str, str]:
    """Build the fallback table from the ``[models.fallback]`` sub-table (LAG-1199).

    The bot has no fallback without this table, which is the valid pre-LAG-1199 state.

    Raises:
        ConfigError: if the entry is not a table, or a value is not a string-ish scalar.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(
            "[models.fallback] must be a table of job = fallback model id, "
            "e.g. [models.fallback] / default = \"gemma4:31b\"."
        )
    fallbacks: dict[str, str] = {}
    for job, value in raw.items():
        if not isinstance(value, str):
            raise ConfigError(
                f"[models.fallback.{job}] must be a model id string, got {value!r}."
            )
        fallbacks[str(job)] = value
    return fallbacks


def load_config(
    path: str | Path = "config.toml",
    *,
    load_secrets: bool = True,
) -> Config:
    """Load and validate config.toml into a Config.

    Args:
        path: Path to the config file. Relative paths resolve against CWD.
        load_secrets: If True (default), load the .env file so OLLAMA_API_KEY is
            available to ``get_api_key``. Tests may pass False to isolate env state.

    Raises:
        ConfigError: if the file is missing, unparseable, or missing required keys.
    """
    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise ConfigError(
            f"Config file not found: {config_path}. Copy config.example.toml to "
            "config.toml next to it and fill in your own values (config.toml is "
            "gitignored: names and chat ids never go to the repo)."
        )
    try:
        with config_path.open("rb") as fh:
            raw = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {config_path}: {exc}") from exc

    repo_root = config_path.parent

    try:
        llm_raw = raw["llm"]
        llm = LlmConfig(
            base_url=str(llm_raw["base_url"]),
            timeout_seconds=float(llm_raw["timeout_seconds"]),
            max_retries=int(llm_raw["max_retries"]),
            retry_backoff_seconds=float(llm_raw["retry_backoff_seconds"]),
        )
    except KeyError as exc:
        raise ConfigError(f"Missing [llm] key: {exc}") from exc
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Bad [llm] value: {exc}") from exc

    secrets_raw = raw.get("secrets", {})
    secrets = SecretsConfig(env_path=Path(str(secrets_raw.get("env_path", ""))).expanduser())

    storage_raw = raw.get("storage", {})
    db_path = Path(str(storage_raw.get("db_path", DEFAULT_DB_PATH))).expanduser()
    if not db_path.is_absolute():
        db_path = repo_root / db_path
    if is_synced_path(db_path):
        raise ConfigError(
            f"[storage] db_path {db_path} is inside a synced notes folder. SQLite WAL "
            f"files must stay out of iCloud/Obsidian sync; set db_path to "
            f"{DEFAULT_DB_PATH} (next to .env) or another path outside the vault."
        )
    storage = StorageConfig(db_path=db_path)

    raw_models = raw.get("models", {})
    # [models.fallback] (LAG-1199) is a sub-table inside [models]; TOML delivers it as a
    # nested dict, so it is pulled out before the flat job -> model id mapping is built.
    model_fallbacks = _parse_model_fallbacks(raw_models.get("fallback"))
    models = {
        str(job): str(model)
        for job, model in raw_models.items()
        if job != "fallback"
    }

    telegram = _parse_telegram(raw.get("telegram", {}))
    logs = _parse_logs(raw.get("logs", {}), repo_root)
    learners = _parse_learners(raw.get("learners", {}))
    chats = _parse_chats(raw.get("chats", {}), learners)
    groups = _parse_groups(raw.get("groups", {}), chats)
    images = _parse_images(raw.get("images", {}))
    speech = _parse_speech(raw.get("speech", {}), repo_root)
    exam = _parse_exam(raw.get("exam", {}))
    healthchecks = _parse_healthchecks(raw.get("healthchecks", {}))
    modes = _parse_modes(raw.get("modes", {}))
    coach = _parse_coach(raw.get("coach", {}))

    if load_secrets:
        _load_dotenv(secrets.env_path)

    return Config(
        repo_root=repo_root,
        llm=llm,
        secrets=secrets,
        storage=storage,
        telegram=telegram,
        logs=logs,
        chats=chats,
        models=models,
        model_fallbacks=model_fallbacks,
        learners=learners,
        images=images,
        speech=speech,
        exam=exam,
        healthchecks=healthchecks,
        modes=modes,
        groups=groups,
        coach=coach,
    )