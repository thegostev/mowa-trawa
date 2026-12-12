#!/usr/bin/env python3
"""Render the daily-backup launchd plist with this checkout's absolute paths (LAG-1221).

launchd does not expand ``~`` in a plist, so the template carries ``__REPO_ROOT__``.
Print-only: redirect stdout into ``~/Library/LaunchAgents/com.babciobot.backup.plist``.
Installing the job stays a human step (see docs/launchd-service.md).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = REPO_ROOT / "packaging" / "launchd" / "com.babciobot.backup.plist.template"
PLACEHOLDER = "__REPO_ROOT__"
LABEL = "com.babciobot.backup"


def render(repo_root: Path | None = None) -> str:
    """Return the backup plist with every ``__REPO_ROOT__`` made absolute."""
    root = (repo_root or REPO_ROOT).resolve()
    rendered = TEMPLATE_PATH.read_text(encoding="utf-8").replace(PLACEHOLDER, str(root))
    if PLACEHOLDER in rendered:
        raise ValueError(f"unrendered {PLACEHOLDER} left in {TEMPLATE_PATH}")
    return rendered


def main(argv: list[str] | None = None) -> int:
    """Print the rendered plist to stdout."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Checkout to bake in.")
    args = parser.parse_args(argv)
    sys.stdout.write(render(args.repo_root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
