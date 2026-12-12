#!/usr/bin/env python3
"""Render the launchd plist template with this checkout's absolute paths.

launchd does not expand ``~`` or environment variables inside a plist, so the committed
template carries ``__REPO_ROOT__`` and ``__LOG_DIR__``; this script substitutes absolute
paths. The log dir defaults to ``<repo>/logs``; the deploy clone passes
``~/Library/Logs/babciobot`` (LAG-1215).
Print-only by default — redirect stdout into ``~/Library/LaunchAgents/``. With
``--output`` it writes a file; ``--dry-run`` then prints instead of writing.

Examples:
    .venv/bin/python scripts/render_launchd_plist.py
    .venv/bin/python scripts/render_launchd_plist.py > ~/Library/LaunchAgents/com.babciobot.bot.plist
    .venv/bin/python scripts/render_launchd_plist.py --output build/com.babciobot.bot.plist
    .venv/bin/python scripts/render_launchd_plist.py --dry-run --output /tmp/com.babciobot.bot.plist
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = REPO_ROOT / "packaging" / "launchd" / "com.babciobot.bot.plist.template"
PLACEHOLDER_REPO_ROOT = "__REPO_ROOT__"
PLACEHOLDER_LOG_DIR = "__LOG_DIR__"
LABEL = "com.babciobot.bot"


def render(repo_root: Path | None = None, log_dir: Path | None = None) -> str:
    """Return the plist template with ``__REPO_ROOT__`` and ``__LOG_DIR__`` made absolute.

    Args:
        repo_root: Checkout to bake into the plist; defaults to this script's repo root.
        log_dir: Where launchd writes stdout/stderr; defaults to ``<repo_root>/logs``.

    Raises:
        FileNotFoundError: if the template is missing.
        ValueError: if the template still contains the placeholder after substitution.
    """
    root = (repo_root or REPO_ROOT).resolve()
    text = TEMPLATE_PATH.read_text(encoding="utf-8")
    logs = (log_dir.expanduser() if log_dir else root / "logs").resolve()
    rendered = text.replace(PLACEHOLDER_REPO_ROOT, str(root)).replace(PLACEHOLDER_LOG_DIR, str(logs))
    for placeholder in (PLACEHOLDER_REPO_ROOT, PLACEHOLDER_LOG_DIR):
        if placeholder in rendered:
            raise ValueError(f"unrendered {placeholder} left in {TEMPLATE_PATH}")
    return rendered


def main(argv: list[str] | None = None) -> int:
    """Print (or write) the rendered plist. Returns a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Checkout path to bake in (default: this script's repo root).",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="Directory for launchd's stdout/stderr files (default: <repo-root>/logs).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Write the rendered plist here instead of printing it.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="With --output, print the target and the plist instead of writing it.",
    )
    args = parser.parse_args(argv)

    try:
        rendered = render(args.repo_root, args.log_dir)
    except FileNotFoundError:
        print(f"template not found: {TEMPLATE_PATH}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"render error: {exc}", file=sys.stderr)
        return 2

    if args.output is None:
        print(rendered, end="")
        return 0

    target = args.output.expanduser().resolve()
    if args.dry_run:
        print(f"[dry-run] would write {target}", file=sys.stderr)
        print(rendered, end="")
        return 0

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered, encoding="utf-8")
    print(f"wrote {target}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
