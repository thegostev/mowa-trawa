"""`bin/set-secret` replaces one secret in .env without anyone seeing the value."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from babciobot.cli.set_secret import SecretChange, plan_secret, write_secret

OLD = "8758882471:AAESzfC3DjN7zrr3b0ERFUjOMcLBhyBGVSU"
NEW = "8758882471:BBNEWzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"


def test_replaces_the_line_in_place_and_keeps_the_rest() -> None:
    text = f"# bot\nOLLAMA_API_KEY=abc\nTELEGRAM_BOT_TOKEN={OLD}\nOTHER=1\n"
    change = plan_secret(text, "TELEGRAM_BOT_TOKEN", NEW)
    assert change.text == f"# bot\nOLLAMA_API_KEY=abc\nTELEGRAM_BOT_TOKEN={NEW}\nOTHER=1\n"
    assert change.replaced == 1


def test_duplicates_collapse_to_one_line_because_the_first_one_wins() -> None:
    """The loader keeps the first NAME= line; a stale first line hid the new token."""
    text = f"TELEGRAM_BOT_TOKEN={OLD}\nX=1\nexport TELEGRAM_BOT_TOKEN={OLD}\n"
    change = plan_secret(text, "TELEGRAM_BOT_TOKEN", NEW)
    assert change.text == f"TELEGRAM_BOT_TOKEN={NEW}\nX=1\n"
    assert change.replaced == 2


def test_comments_are_not_touched_and_a_missing_name_is_appended() -> None:
    text = "# TELEGRAM_BOT_TOKEN=put it here\nX=1"
    change = plan_secret(text, "TELEGRAM_BOT_TOKEN", NEW)
    assert change.text == f"# TELEGRAM_BOT_TOKEN=put it here\nX=1\nTELEGRAM_BOT_TOKEN={NEW}\n"
    assert change.replaced == 0


@pytest.mark.parametrize("bad", ["", "   ", "a\nb", "has space"])
def test_bad_values_are_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        plan_secret("", "TELEGRAM_BOT_TOKEN", bad)


def test_write_is_private_and_dry_run_writes_nothing(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={OLD}\n")
    env.chmod(0o644)

    dry = write_secret(env, "TELEGRAM_BOT_TOKEN", NEW, dry_run=True)
    assert isinstance(dry, SecretChange)
    assert OLD in env.read_text()

    write_secret(env, "TELEGRAM_BOT_TOKEN", NEW, dry_run=False)
    assert env.read_text() == f"TELEGRAM_BOT_TOKEN={NEW}\n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600


def test_missing_file_is_created_private(tmp_path: Path) -> None:
    env = tmp_path / "nested" / ".env"
    write_secret(env, "GEMINI_API_KEY", "k-123", dry_run=False)
    assert env.read_text() == "GEMINI_API_KEY=k-123\n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
