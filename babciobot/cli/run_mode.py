"""Run one mode once and exit — the stable command Apple Shortcuts calls.

The runner is the only place a run has side effects, and every mode takes the same path
(AGENTS.md): load config -> exit 0 if disabled -> build -> store -> post -> mark posted.
Exit codes are part of the contract: 0 for success *and* for a mode switched off in
config, 1 for any failure. ``--dry-run`` builds and previews without storing or sending.

See ``docs/adr/0001-modes-run-from-an-outside-scheduler.md`` for why scheduling lives
outside this process.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from logging.handlers import RotatingFileHandler
from pathlib import Path

from babciobot.config import Config, ConfigError, load_config
from babciobot.db.schema import init_db
from babciobot.modes import get_mode
from babciobot.modes.base import (
    Clock,
    MaterialStore,
    ModeContext,
    Poster,
    PrintPoster,
    SystemClock,
    VolatileMaterialStore,
    timestamp,
)

LOG = logging.getLogger("babciobot.mode_run")

# The bot's rotating file, on purpose: one `tail -f logs/babciobot.log` shows both.
# Same name/format as babciobot.bot.logging_setup (cli may not import bot: layer rule).
LOG_FILENAME = "babciobot.log"
_HANDLER_TAG = "babciobot-mode-file"
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s %(message)s"

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = _REPO_ROOT / "config.toml"


def _say(message: str) -> None:
    """Print one timestamped line; humans and the Shortcut log read the same output."""
    print(f"[{timestamp()}] {message}", flush=True)


def _configure_logging(config: Config) -> Path:
    """Attach the rotating file handler every mode run must write to.

    Idempotent, so calling it again in the same process does not duplicate lines.

    Raises:
        OSError: if the log directory or file cannot be created.
    """
    config.logs.dir.mkdir(parents=True, exist_ok=True)
    log_path = config.logs.dir / LOG_FILENAME
    root = logging.getLogger()
    root.setLevel(getattr(logging, config.logs.level, logging.INFO))
    if not any(getattr(handler, "name", None) == _HANDLER_TAG for handler in root.handlers):
        handler = RotatingFileHandler(
            log_path,
            maxBytes=config.logs.max_bytes,
            backupCount=config.logs.backup_count,
            encoding="utf-8",
        )
        handler.name = _HANDLER_TAG
        handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(handler)
    return log_path


def _notify_failure(poster: Poster, mode_name: str, exc: BaseException) -> None:
    """Try to post a short error line; a delivery failure must not mask the exit code."""
    message = f"mode {mode_name} failed: {type(exc).__name__}: {exc}"
    try:
        poster.post_error(message)
    except Exception:  # noqa: BLE001 - the exit code is the contract; this is best effort
        LOG.exception("could not deliver the failure notice for mode %s", mode_name)


def run(
    mode_name: str,
    config: Config,
    *,
    dry_run: bool = False,
    store: MaterialStore | None = None,
    poster: Poster | None = None,
    clock: Clock | None = None,
) -> int:
    """Execute one mode run and return the process exit code.

    Args:
        mode_name: Registered mode to run, e.g. ``"template"``.
        config: Loaded config; ``[modes.<name>]`` decides whether the run happens.
        dry_run: Build and print the material, but store and send nothing.
        store: where the draft is persisted; defaults to the in-process placeholder.
        poster: Delivery seam; defaults to the print placeholder (never Telegram).
        clock: Injectable clock; defaults to the system clock.

    Returns:
        0 on success or when the mode is disabled, 1 on any failure.
    """
    active_store: MaterialStore = store if store is not None else VolatileMaterialStore()
    active_poster: Poster = poster if poster is not None else PrintPoster()
    active_clock: Clock = clock if clock is not None else SystemClock()

    try:
        mode = get_mode(mode_name)
        if not config.mode_config(mode_name).enabled:
            LOG.info("mode %s disabled in config; exit 0", mode_name)
            _say(f"mode={mode_name} disabled in config; nothing to do")
            return 0

        # Before any mode reads or writes the shared SQLite file (AGENTS.md trap).
        init_db(config.storage.db_path)

        ctx = ModeContext(config=config, clock=active_clock, repo_root=config.repo_root)
        material = mode.build(ctx)

        if dry_run:
            _say(f"dry-run: mode={mode_name} would post: {material.text}")
            return 0

        material_id = active_store.save(material)
        active_poster.post(material, material_id)
        active_store.mark_posted(material_id)
        LOG.info("mode %s posted material_id=%s", mode_name, material_id)
        _say(f"mode={mode_name} posted material_id={material_id}")
        return 0
    except Exception as exc:  # noqa: BLE001 - this is the process boundary; exit 1 is the contract
        LOG.exception("mode %s failed", mode_name)
        _say(f"mode={mode_name} FAILED: {type(exc).__name__}: {exc}")
        _notify_failure(active_poster, mode_name, exc)
        return 1


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse MODE [--mode MODE] [--config PATH] [--dry-run]."""
    parser = argparse.ArgumentParser(
        prog="run-mode",
        description="Run one learning mode once, then exit. Started by Apple Shortcuts.",
    )
    parser.add_argument("mode", nargs="?", help='mode to run, e.g. "template"')
    parser.add_argument("--mode", dest="mode_flag", metavar="MODE", help="alias for the positional mode")
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
        help=f"path to config.toml (default: {DEFAULT_CONFIG})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="build and print the material, store and send nothing",
    )
    return parser.parse_args(argv)


def _resolve_mode_name(args: argparse.Namespace) -> str:
    """Return the one mode name given positionally or via ``--mode``.

    Raises:
        ValueError: if neither was given, or if they disagree.
    """
    if args.mode and args.mode_flag and args.mode != args.mode_flag:
        raise ValueError(f"two different modes given: {args.mode!r} and {args.mode_flag!r}")
    name = args.mode or args.mode_flag
    if not name:
        raise ValueError("a mode name is required (positional or --mode)")
    return name


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point: parse, load config, configure the log, run one mode, exit."""
    args = _parse_args(argv)
    try:
        mode_name = _resolve_mode_name(args)
    except ValueError as exc:
        print(f"run-mode: {exc}", file=sys.stderr)
        return 1

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"run-mode: config error: {exc}", file=sys.stderr)
        return 1

    try:
        log_path = _configure_logging(config)
    except OSError as exc:
        print(f"run-mode: cannot open the log file: {exc}", file=sys.stderr)
        return 1

    LOG.info(
        "run-mode start: mode=%s dry_run=%s config=%s log=%s",
        mode_name,
        args.dry_run,
        args.config,
        log_path,
    )
    return run(mode_name, config, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
