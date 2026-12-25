"""Offline tests for moving the live SQLite database out of the vault (LAG-1454).

Every test builds its own tiny database under ``tmp_path``; nothing touches the live DB.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.move_db import MoveError, plan_move


def test_missing_source_raises(tmp_path: Path) -> None:
    with pytest.raises(MoveError, match="not found"):
        plan_move(tmp_path / "gone.db", tmp_path / "new.db")
