"""File logging for a service nobody is watching.

Under launchd (FYR-184) stdout goes to a file the OS owns and rotates never; a bot that
runs for 90 days needs its own rotating file plus a machine-greppable line format. Console
output is kept for ``scripts/run_bot.py`` in a terminal. Under launchd stderr is not a TTY,
so it receives only WARNING and up (LAG-1222): ``launchd.err.log`` keeps startup errors and
tracebacks without mirroring the file log, which it would otherwise copy in full.

One log file per process type (LAG-1222): the bot writes ``bot.log``; a mode run writes
its own ``run-mode.log`` (see ``cli/run_mode.py`` — the layer rule keeps ``cli`` from
importing this module, so the name, format and rotation settings sit on both sides).
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from babciobot.config import Config
from babciobot.logmask import MaskingFormatter

LOG_FILENAME = "bot.log"
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s %(message)s"
_HANDLER_TAG = "babciobot-file"
_STREAM_TAG = "babciobot-stderr"


def configure_logging(config: Config, *, console: bool = True) -> Path:
    """Attach a rotating file handler (and optionally a console one) to the root logger.

    Idempotent: calling it twice does not double every log line.

    Args:
        config: Loaded config; ``[logs]`` supplies the directory, level, and rotation.
        console: Also log to stderr. On a terminal (TTY) stderr shows every line; under
            launchd stderr is not a TTY, so it carries WARNING and up only (LAG-1222) —
            ``launchd.err.log`` then holds start-up errors and tracebacks, not the INFO
            copy of the file log.

    Returns:
        The path of the bot's log file, ``bot.log``. Mode runs have their own file,
        ``run-mode.log`` (``cli/run_mode.py``).

    Raises:
        OSError: if the log directory cannot be created.
    """
    config.logs.dir.mkdir(parents=True, exist_ok=True)
    log_path = config.logs.dir / LOG_FILENAME

    root = logging.getLogger()
    root.setLevel(getattr(logging, config.logs.level, logging.INFO))

    if not any(getattr(h, "name", None) == _HANDLER_TAG for h in root.handlers):
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=config.logs.max_bytes,
            backupCount=config.logs.backup_count,
            encoding="utf-8",
        )
        file_handler.name = _HANDLER_TAG
        file_handler.setFormatter(MaskingFormatter(_FORMAT))
        root.addHandler(file_handler)

    if console and not any(getattr(h, "name", None) == _STREAM_TAG for h in root.handlers):
        stream_handler = logging.StreamHandler()
        stream_handler.name = _STREAM_TAG
        stream_handler.setFormatter(MaskingFormatter(_FORMAT))
        if not sys.stderr.isatty():
            # launchd.err.log is never rotated: a full INFO copy there hides the
            # tracebacks it exists to catch, so only WARNING and up reach it.
            stream_handler.setLevel(logging.WARNING)
        root.addHandler(stream_handler)

    # httpx logs every getUpdates poll at INFO — one line per second is not signal.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return log_path


__all__ = ["LOG_FILENAME", "configure_logging"]
