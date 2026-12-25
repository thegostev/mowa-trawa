"""Run one mode once and exit — the stable command the scheduler calls.

The runner is the only place a run has side effects. Material modes take one path
(AGENTS.md): resolve the group -> load config -> exit 0 if disabled -> build -> store ->
post -> mark posted. A mode with ``produces_material = False`` (heartbeat) instead builds
a short report and posts it, storing nothing and attaching no Work button. Exit codes
are part of the contract either way: 0 for success *and* for a mode switched off in
config, 1 for any failure. ``--dry-run`` builds and previews without storing or sending.

Every run serves one group: ``--group <slug>`` picks a ``[groups.<slug>]`` table; with
exactly one configured it may be left out, and a config predating LAG-1201 resolves to a
legacy ``main`` group built from ``[chats] group``. The group supplies the mode's settings
(over ``[modes.<name>]`` defaults), the chat delivery posts to, and the key stored on the
material (``RepositoryMaterialStore``).

See ``docs/adr/0001-modes-run-from-an-outside-scheduler.md`` for why scheduling lives
outside this process.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import cast

from babciobot.cli.live import build_live
from babciobot.config import Config, ConfigError, load_config
from babciobot.db.schema import connect, init_db
from babciobot.healthcheck import ping_for_exit_code
from babciobot.llm.models import check_models, log_model_check
from babciobot.logmask import MaskingFormatter
from babciobot.materials import MaterialsRepository
from babciobot.materials.models import Material
from babciobot.modes import get_mode
from babciobot.modes.base import (
    Clock,
    MaterialDraft,
    MaterialStore,
    ModeContext,
    Poster,
    PrintPoster,
    ReportDraft,
    SystemClock,
    VolatileMaterialStore,
    timestamp,
)

LOG = logging.getLogger("babciobot.mode_run")

# One log file per process type (LAG-1222): a mode run writes run-mode.log, the
# long-running bot writes bot.log. RotatingFileHandler is not safe across processes —
# at rotation, lines can go to the old file or get lost — so the processes stopped
# sharing one file. cli may not import bot (layer rule), so the name and format sit
# on both sides of the boundary.
LOG_FILENAME = "run-mode.log"
_HANDLER_TAG = "babciobot-mode-file"

#: A group notice points at the log; it never forwards a provider's raw error body.
MAX_NOTICE_CHARS = 200
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s %(message)s"

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = _REPO_ROOT / "config.toml"


def _say(message: str) -> None:
    """Print one timestamped line; humans and the run-mode log read the same output."""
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
        handler.setFormatter(MaskingFormatter(_FORMAT))
        root.addHandler(handler)
    # httpx logs every request URL at INFO, and a Telegram Bot API URL carries the bot
    # token (/bot<token>/...). Keep it at WARNING, as bot/logging_setup.py does.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return log_path


def _failure_line(mode_name: str, exc: BaseException) -> str:
    """Return a one-line, bounded group notice; the full traceback stays in the log."""
    detail = " ".join(str(exc).split())
    if len(detail) > MAX_NOTICE_CHARS:
        detail = detail[: MAX_NOTICE_CHARS - 1].rstrip() + "…"
    return f"mode {mode_name} failed: {type(exc).__name__}: {detail}"


def _dedupe_minutes(config: Config, mode_name: str) -> int:
    """Return ``[modes.<name>] min_minutes_between_runs``, default 0 (off).

    Raises:
        ConfigError: if the value is not a non-negative whole number.
    """
    raw = config.mode_config(mode_name).settings.get("min_minutes_between_runs", 0)
    try:
        minutes = int(cast("int | str", raw))
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            f"Bad [modes.{mode_name}] min_minutes_between_runs: {raw!r} is not a number."
        ) from exc
    if minutes < 0:
        raise ConfigError(
            f"[modes.{mode_name}] min_minutes_between_runs must not be negative."
        )
    return minutes


def _recently_posted(
    config: Config,
    mode_name: str,
    group_slug: str,
    *,
    now: datetime,
    minutes: int,
) -> Material | None:
    """Return the last material when it was posted inside the dedupe window.

    Two triggers (a manual test and an automation) can run minutes apart; the second
    must not buy another picture or post a duplicate.
    """
    if minutes <= 0:
        return None
    conn = connect(config.storage.db_path)
    try:
        last = MaterialsRepository(conn).latest_posted_for(mode_name, group_slug)
    finally:
        conn.close()
    if last is None or not last.posted_at:
        return None
    try:
        posted = datetime.fromisoformat(last.posted_at)
    except ValueError:
        return None
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=UTC)
    return last if now - posted < timedelta(minutes=minutes) else None


def _notify_failure(poster: Poster, mode_name: str, exc: BaseException) -> None:
    """Try to post a short error line; a delivery failure must not mask the exit code."""
    message = _failure_line(mode_name, exc)
    try:
        poster.post_error(message)
    except Exception:  # noqa: BLE001 - the exit code is the contract; this is best effort
        LOG.exception("could not deliver the failure notice for mode %s", mode_name)


def _run_report(
    mode_name: str,
    result: MaterialDraft | ReportDraft,
    poster: Poster,
    *,
    group_slug: str,
    dry_run: bool,
) -> int:
    """Post a report-mode run's message; store nothing and attach no Work button.

    Raises:
        TypeError: if a mode that claims to produce no material returned one.
    """
    if not isinstance(result, ReportDraft):
        raise TypeError(
            f"mode {mode_name!r} produces no material but build returned "
            f"{type(result).__name__}"
        )
    if dry_run:
        _say(
            f"dry-run: mode={mode_name} group={group_slug} would post report: {result.text}"
        )
        return 0
    poster.post_report(result)
    LOG.info("mode %s posted report for group %s", mode_name, group_slug)
    _say(f"mode={mode_name} group={group_slug} posted report")
    return 0


def run(
    mode_name: str,
    config: Config,
    *,
    group: str | None = None,
    dry_run: bool = False,
    store: MaterialStore | None = None,
    poster: Poster | None = None,
    clock: Clock | None = None,
    lister: Callable[[], tuple[str, ...]] | None = None,
    ping_sender: Callable[..., int] | None = None,
) -> int:
    """Execute one mode run and return the process exit code.

    The run's exit code is also pinged to the mode's outside healthcheck (LAG-1216):
    exit 0 pings success, any other exit code pings ``/fail``. A dry run never pings. A
    ping can never change the exit code: alerts must never break the bot.

    Args:
        mode_name: Registered mode to run, e.g. ``"template"``.
        config: Loaded config; ``[modes.<name>]`` decides whether the run happens.
        group: ``[groups.<slug>]`` key to run for; omit it when one group is configured.
        dry_run: Build and print the material, but store and send nothing.
        store: where the draft is persisted; defaults to the SQLite repository for a real
            run and to the in-process placeholder for a dry run.
        poster: Delivery seam; defaults to the real Telegram delivery for a real run and
            to the print placeholder for a dry run.
        clock: Injectable clock; defaults to the system clock.
        lister: How to read the endpoint's model list (tests pass a fake); defaults to
            the real ``/v1/models`` call. A failing call is logged, never raised.
        ping_sender: Transport for the dead-man ping (LAG-1216); defaults to the real HTTP
            request. A ping never changes the exit code.

    Returns:
        0 on success or when the mode is disabled, 1 on any failure.
    """
    code = _run(
        mode_name,
        config,
        group=group,
        dry_run=dry_run,
        store=store,
        poster=poster,
        clock=clock,
        lister=lister,
    )
    _ping_check(config, mode_name, code, dry_run=dry_run, sender=ping_sender)
    return code


def _ping_check(
    config: Config,
    mode_name: str,
    exit_code: int,
    *,
    dry_run: bool,
    sender: Callable[..., int] | None,
) -> None:
    """Ping the mode's outside check; a dry run never pings (it may not even send)."""
    if dry_run:
        return
    try:
        ping_for_exit_code(config, mode_name, exit_code, sender=sender)
    except Exception:  # noqa: BLE001 - alerting must never change the exit code
        LOG.exception("could not ping the healthcheck for mode %s", mode_name)


def _run(
    mode_name: str,
    config: Config,
    *,
    group: str | None = None,
    dry_run: bool = False,
    store: MaterialStore | None = None,
    poster: Poster | None = None,
    clock: Clock | None = None,
    lister: Callable[[], tuple[str, ...]] | None = None,
) -> int:
    """Run one mode and return its exit code, without touching the outside check."""
    active_clock: Clock = clock if clock is not None else SystemClock()
    active_store: MaterialStore = store if store is not None else VolatileMaterialStore()
    active_poster: Poster = poster if poster is not None else PrintPoster()

    try:
        mode = get_mode(mode_name)
        # The group decides the mode's knobs, its chat id, and the key stored on the row.
        resolved = config.resolve_group(group)
        run_config = config.for_group(resolved)
        if not run_config.mode_config(mode_name).enabled:
            LOG.info("mode %s disabled for group %s; exit 0", mode_name, resolved.slug)
            _say(
                f"mode={mode_name} group={resolved.slug} disabled in config; nothing to do"
            )
            return 0

        # Before any mode reads or writes the shared SQLite file (AGENTS.md trap).
        init_db(run_config.storage.db_path)

        # A mode that cannot run because its model was retired should say so at the top of
        # the log, not halfway through a build (LAG-1219). Never fatal: the run goes on.
        log_model_check(run_config, check_models(run_config, lister=lister))

        # Two triggers close together must not post the material twice (or buy two
        # pictures). Dry runs store nothing, so they are never skipped.
        if not dry_run and getattr(mode, "produces_material", True):
            minutes = _dedupe_minutes(run_config, mode_name)
            last = _recently_posted(
                run_config,
                mode_name,
                resolved.slug,
                now=active_clock.now(),
                minutes=minutes,
            )
            if last is not None:
                LOG.info(
                    "mode %s skipped: material_id=%s posted %s "
                    "(min_minutes_between_runs=%s)",
                    mode_name,
                    last.id,
                    last.posted_at,
                    minutes,
                )
                _say(
                    f"mode={mode_name} group={resolved.slug} skipped: "
                    f"material_id={last.id} posted {last.posted_at} "
                    f"(min_minutes_between_runs={minutes})"
                )
                return 0

        # A real run posts and stores for real; --dry-run never resolves the bot token.
        if not dry_run and poster is None:
            live_store, active_poster = build_live(run_config, resolved)
            if store is None:
                active_store = live_store

        ctx = ModeContext(
            config=run_config,
            clock=active_clock,
            repo_root=config.repo_root,
            dry_run=dry_run,
            group_slug=resolved.slug,
        )
        result = mode.build(ctx)

        if not getattr(mode, "produces_material", True):
            return _run_report(
                mode_name, result, active_poster, group_slug=resolved.slug, dry_run=dry_run
            )

        if not isinstance(result, MaterialDraft):
            raise TypeError(
                f"mode {mode_name!r} produces material but build returned "
                f"{type(result).__name__}"
            )
        material = result

        if dry_run:
            if material.parts:
                total = len(material.parts)
                for index, part in enumerate(material.parts, start=1):
                    _say(
                        f"dry-run: mode={mode_name} group={resolved.slug} "
                        f"would post part {index}/{total}: {part.text}"
                    )
            else:
                _say(
                    f"dry-run: mode={mode_name} group={resolved.slug} "
                    f"would post: {material.text}"
                )
            if material.answer_key:
                _say(
                    f"dry-run: mode={mode_name} group={resolved.slug} "
                    f"answer key: {material.answer_key}"
                )
            return 0

        material_id = active_store.save(material)
        active_poster.post(material, material_id)
        active_store.mark_posted(material_id)
        LOG.info(
            "mode %s posted material_id=%s for group %s",
            mode_name,
            material_id,
            resolved.slug,
        )
        _say(f"mode={mode_name} group={resolved.slug} posted material_id={material_id}")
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
        description="Run one learning mode once, then exit. Started by launchd or by hand.",
    )
    parser.add_argument("mode", nargs="?", help='mode to run, e.g. "template"')
    parser.add_argument("--mode", dest="mode_flag", metavar="MODE", help="alias for the positional mode")
    parser.add_argument(
        "--group",
        metavar="SLUG",
        help="[groups.<slug>] to run for; omit it when config.toml has one group",
    )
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
        "run-mode start: mode=%s group=%s dry_run=%s config=%s log=%s",
        mode_name,
        args.group,
        args.dry_run,
        args.config,
        log_path,
    )
    return run(mode_name, config, group=args.group, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
