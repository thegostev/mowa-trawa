"""Application wiring: build the python-telegram-bot app and run it on long-polling.

Long-polling (``getUpdates``) is the whole transport story — the Mac has no public IP, so a
webhook would mean a tunnel and an inbound port for no gain. Everything else here is
deliberately dull: build, register handlers, stash config in ``bot_data``, run. Keeping the
wiring free of logic is what lets ``tests/unit/test_bot.py`` cover behaviour without a
network or an event loop.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from telegram import Update
from telegram.ext import Application, ApplicationBuilder, CommandHandler, MessageHandler, filters
from telegram.request import HTTPXRequest

from babciobot import db
from babciobot.bot import commands, handlers, last_seen
from babciobot.bot.healthcheck import DEFAULT_INTERVAL_SECONDS, LivenessBot, start_ping_loop
from babciobot.bot.logging_setup import configure_logging
from babciobot.config import Config, get_bot_token, load_config
from babciobot.llm.models import check_models, log_model_check

log = logging.getLogger(__name__)

#: ``app.bot_data`` key holding the dead-man ping task, so a test can inspect or cancel it.
PING_TASK_KEY = "healthcheck_ping_task"

#: ``app.bot_data`` key holding the last-seen writer task, so a test can inspect or cancel it.
LAST_SEEN_TASK_KEY = "last_seen_task"


def build_application(
    config: Config,
    token: str,
    *,
    started_at: datetime | None = None,
    ping_interval_seconds: float | None = None,
    ping_sender: Callable[..., int] | None = None,
) -> Application:
    """Build the Telegram application with handlers registered and config attached.

    The bot is a :class:`babciobot.bot.healthcheck.LivenessBot`: the polling loop's
    ``getUpdates`` calls mark liveness, which the dead-man ping (LAG-1216) gates on.

    Args:
        config: Loaded config (chats, learners, polling knobs, healthchecks).
        token: The BotFather token — resolved by the caller, never read from here.
        started_at: Process start time reported by ``/status``; defaults to now (UTC).
        ping_interval_seconds: Seconds between dead-man pings; defaults to 150.
        ping_sender: The ping transport (tests pass a fake); defaults to the real HTTP ping.

    Returns:
        A ready-to-run ``Application``; the caller starts polling.
    """
    bot = LivenessBot(
        token=token,
        # The long poll holds up to poll_timeout_seconds; without this the read timeout
        # would fall back to HTTPXRequest's short default and time out every poll.
        get_updates_request=HTTPXRequest(
            read_timeout=float(config.telegram.poll_timeout_seconds)
        ),
    )

    async def post_init(application: Application) -> None:
        """Publish the command menu and start the ping and last-seen tasks."""
        await commands.register_menu(application.bot)
        application.bot_data[PING_TASK_KEY] = await start_ping_loop(
            application,
            config,
            interval_seconds=(
                DEFAULT_INTERVAL_SECONDS
                if ping_interval_seconds is None
                else ping_interval_seconds
            ),
            sender=ping_sender,
        )
        application.bot_data[LAST_SEEN_TASK_KEY] = await last_seen.start_last_seen_loop(
            config.storage.db_path
        )

    app = ApplicationBuilder().bot(bot).post_init(post_init).build()
    app.bot_data[handlers.CONFIG_KEY] = config
    app.bot_data[handlers.STARTED_AT_KEY] = started_at or datetime.now(tz=UTC)

    app.add_handler(CommandHandler("start", handlers.start_command))
    app.add_handler(CommandHandler("status", handlers.status_command))
    app.add_handler(CommandHandler("zglos", handlers.zglos_command))
    app.add_handler(CommandHandler("dalej", handlers.dalej_command))
    app.add_handler(CommandHandler("koniec", handlers.koniec_command))
    app.add_handler(CommandHandler("pomoc", handlers.pomoc_command))
    # Hidden easter egg: wired here, deliberately absent from /pomoc and the bot menu.
    app.add_handler(CommandHandler("zart", handlers.zart_command))
    # Commands are excluded so an unknown /command is not echoed back as chatter.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.coach_message))
    app.add_handler(MessageHandler(filters.VOICE, handlers.voice_message))
    app.add_error_handler(handlers.on_error)
    return app


def init_database(config: Config) -> Path:
    """Create the SQLite schema if needed, before anything reads or writes it.

    ``init_db`` is idempotent, so calling it on every boot is the intended use. Without it
    a fresh install leaves ``/status`` reporting "file missing" forever.

    Args:
        config: Loaded config holding ``storage.db_path``.

    Returns:
        The resolved path to the database file.
    """
    db_path = db.init_db(config.storage.db_path)
    log.info("database ready at %s (schema v%s)", db_path, db.SCHEMA_VERSION)
    return db_path


def log_startup_state(config: Config) -> None:
    """Log what the bot knows at boot — especially the not-configured-yet chat ids.

    Missing chat ids are a warning, never a crash: the bot has to be running before the
    ids can be captured at all (T-03 / FYR-180).
    """
    log.info(
        "starting @%s — long-polling, interval=%ss timeout=%ss drop_pending=%s",
        config.telegram.bot_username,
        config.telegram.poll_interval_seconds,
        config.telegram.poll_timeout_seconds,
        config.telegram.drop_pending_updates,
    )
    for key, learner in sorted(config.learners.items()):
        log.info(
            "learner %s (%s): DM id %s",
            key,
            learner.display_name,
            config.chats.dms.get(key) or "NOT CONFIGURED",
        )
    missing = config.chats.unconfigured()
    if handlers.is_bootstrap_mode(config):
        log.warning(
            "no chat ids configured (%s) — running in bootstrap mode: the bot answers in "
            "ANY chat so you can read the ids off /status. Put them in config.toml "
            "[chats] and restart to lock it down.",
            ", ".join(missing),
        )
    elif missing:
        log.warning(
            "chat ids still unconfigured: %s — those chats will be ignored until set.",
            ", ".join(missing),
        )
    else:
        log.info("chat allowlist active: %s", sorted(config.chats.allowed_ids()))


def log_models(config: Config, *, lister: Callable[[], tuple[str, ...]] | None = None) -> None:
    """Check every configured model against ``/v1/models`` and log the result.

    Never fatal: a retired model used to surface on the first learner message, which is
    exactly what this is here to prevent (LAG-1219). A failing list call is logged and
    the bot goes on with the config as written.

    Args:
        config: Loaded config; ``[models]``, their ``[models.fallback]`` ids (LAG-1199)
            and the mode model overrides are checked.
        lister: Injectable model-list reader (tests pass a fake).
    """
    log_model_check(config, check_models(config, lister=lister))


def run(config_path: str | Path = "config.toml", *, console_logs: bool = True) -> int:
    """Load config, resolve the token, and run the bot until interrupted.

    Args:
        config_path: Path to ``config.toml``.
        console_logs: Also log to stderr (on by default; harmless under launchd).

    Returns:
        A process exit code — 0 on a clean shutdown.

    Raises:
        ConfigError: if the config is unusable or the bot token cannot be resolved.
    """
    config = load_config(config_path)
    log_path = configure_logging(config, console=console_logs)
    log.info("logging to %s", log_path)
    init_database(config)
    token = get_bot_token(config)

    log_startup_state(config)
    log_models(config)  # a model retired upstream is loud now, not on the first DM
    app = build_application(config, token)
    app.run_polling(
        poll_interval=config.telegram.poll_interval_seconds,
        timeout=config.telegram.poll_timeout_seconds,
        drop_pending_updates=config.telegram.drop_pending_updates,
        allowed_updates=Update.ALL_TYPES,
    )
    log.info("stopped cleanly")
    return 0


__all__ = [
    "LAST_SEEN_TASK_KEY",
    "PING_TASK_KEY",
    "build_application",
    "init_database",
    "log_models",
    "log_startup_state",
    "run",
]
