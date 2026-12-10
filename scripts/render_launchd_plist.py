#!/usr/bin/env python3
"""Render the launchd plist template with this checkout's absolute paths.

launchd does not expand ``~`` or environment variables inside a plist, so the committed
template carries ``__REPO_ROOT__`` and this script substitutes the absolute repo root.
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
LABEL = "com.babciobot.bot"


def render(repo_root: Path | None = None) -> str:
    """Return the plist template with every ``__REPO_ROOT__`` replaced by an absolute path.

    Args:
        repo_root: Checkout to bake into the plist; defaults to this script's repo root.

    Raises:
        FileNotFoundError: if the template is missing.
        ValueError: if the template still contains the placeholder after substitution.
    """
    root = (repo_root or REPO_ROOT).resolve()
    text = TEMPLATE_PATH.read_text(encoding="utf-8")
    rendered = text.replace(PLACEHOLDER_REPO_ROOT, str(root))
    if PLACEHOLDER_REPO_ROOT in rendered:
        raise ValueError(f"unrendered {PLACEHOLDER_REPO_ROOT} left in {TEMPLATE_PATH}")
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
        rendered = render(args.repo_root)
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
