"""Replace one secret in the ``.env`` file without echoing it anywhere.

The loader (``config._load_dotenv``) keeps the *first* ``NAME=`` line, so a stale first
line silently wins over a new one added below it. This tool writes exactly one line per
name, keeps every other line, and leaves the file chmod 600.

Usage:
    bin/set-secret TELEGRAM_BOT_TOKEN            # prompts, input hidden
    bin/set-secret TELEGRAM_BOT_TOKEN --dry-run  # prompts, shows the plan, writes nothing
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from babciobot.config import ConfigError, load_config
from babciobot.logmask import mask_secrets

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config.toml"
NAME_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*$")


@dataclass(frozen=True)
class SecretChange:
    """The new file text and how many existing ``NAME=`` lines it replaces."""

    text: str
    replaced: int


def plan_secret(text: str, name: str, value: str) -> SecretChange:
    """Return ``text`` with exactly one ``name=value`` line.

    The first existing line (``NAME=`` or ``export NAME=``) is replaced in place; later
    duplicates are dropped; comments are untouched. With none, the line is appended.

    Raises:
        ValueError: if the name is not an env-var name or the value is empty or holds
            whitespace.
    """
    if not NAME_PATTERN.match(name):
        raise ValueError(f"not an environment variable name: {name!r}")
    if not value or any(ch.isspace() for ch in value):
        raise ValueError("the value is empty or contains spaces or line breaks")
    line_re = re.compile(rf"^\s*(?:export\s+)?{re.escape(name)}\s*=")
    out: list[str] = []
    replaced = 0
    for line in text.splitlines():
        if line_re.match(line):
            replaced += 1
            if replaced == 1:
                out.append(f"{name}={value}")
            continue
        out.append(line)
    if replaced == 0:
        out.append(f"{name}={value}")
    return SecretChange(text="\n".join(out) + "\n", replaced=replaced)


def write_secret(env_path: Path, name: str, value: str, *, dry_run: bool) -> SecretChange:
    """Plan the change and, unless ``dry_run``, write it atomically with mode 600."""
    current = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    change = plan_secret(current, name, value)
    if dry_run:
        return change
    env_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=env_path.parent, prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(change.text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, env_path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return change


def main(argv: Sequence[str] | None = None) -> int:
    """Prompt for the value (hidden) and write it to ``[secrets] env_path``."""
    parser = argparse.ArgumentParser(prog="set-secret", description=__doc__.splitlines()[0])
    parser.add_argument("name", help="e.g. TELEGRAM_BOT_TOKEN or GEMINI_API_KEY")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="path to config.toml")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, write nothing")
    args = parser.parse_args(argv)
    try:
        env_path = load_config(args.config).secrets.env_path
        value = getpass.getpass(f"New value for {args.name} (input hidden): ").strip()
        change = write_secret(env_path, args.name, value, dry_run=args.dry_run)
    except (ConfigError, ValueError, OSError) as exc:
        print(f"set-secret: {exc}", file=sys.stderr)
        return 1
    verb = "would write" if args.dry_run else "wrote"
    print(
        f"set-secret: {verb} {args.name}={mask_secrets(value) if ':' in value else '…'} "
        f"to {env_path} (replaced {change.replaced} existing line(s), mode 600)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
