#!/usr/bin/env python3
"""Run the babciobot Telegram bot on long-polling — the FYR-183 entry point.

One command, no arguments needed; launchd (FYR-184) will invoke exactly this line. The
token comes from the environment or ``~/Projects/babciobot/.env``, never from the CLI, so
it never lands in shell history or a plist.

Examples:
    .venv/bin/python scripts/run_bot.py
    .venv/bin/python scripts/run_bot.py --config config.toml
    .venv/bin/python scripts/run_bot.py --check     # validate config + token, then exit
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

# Run as `python scripts/run_bot.py` without installing: put repo root on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from telegram.error import InvalidToken, NetworkError

from babciobot.bot.app import init_database, log_models, log_startup_state, run
from babciobot.bot.logging_setup import configure_logging
from babciobot.bot.status import collect_status
from babciobot.bot.token_check import verify_token
from babciobot.config import ConfigError, get_bot_token, load_config
from babciobot.logmask import mask_secrets


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the babciobot Telegram bot on long-polling (FYR-183)."
    )
    parser.add_argument(
        "--config", default="config.toml", help="Path to config.toml (default: config.toml)"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate config and token, print the /status report, and exit without polling.",
    )
    parser.add_argument(
        "--quiet", action="store_true", help="Log to the file only, not to the console."
    )
    args = parser.parse_args()

    try:
        if args.check:
            config = load_config(args.config)
            configure_logging(config, console=not args.quiet)
            init_database(config)
            log_startup_state(config)
            log_models(config)  # a retired model is loud here, not on the first DM
            token = get_bot_token(config)  # raises with instructions if the token is missing
            # A token in .env proves nothing: ask Telegram, so a revoked one fails here.
            username = verify_token(token, env_var=config.telegram.token_env_var)
            print(collect_status(config, started_at=datetime.now(tz=UTC)).as_text())
            print(f"\nconfig OK, Telegram accepts the token (@{username}) — ready to run.")
            return 0
        return run(args.config, console_logs=not args.quiet)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except InvalidToken:
        # python-telegram-bot puts the whole token in this message: never print it raw.
        print(
            "config error: Telegram rejected the bot token (revoked or mistyped). "
            "Fix: bin/set-secret TELEGRAM_BOT_TOKEN, then restart the service.",
            file=sys.stderr,
        )
        return 3
    except NetworkError as exc:
        print(f"network error: {mask_secrets(str(exc))}", file=sys.stderr)
        return 4
    except KeyboardInterrupt:  # pragma: no cover - interactive only
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
