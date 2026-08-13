"""Shared fixtures for unit tests."""

from __future__ import annotations

import sys
from datetime import time as dt_time
from pathlib import Path

import pytest

# Put the repo root on sys.path so `import babciobot` works without installing.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from babciobot.config import (
    ChatsConfig,
    Config,
    LearnerConfig,
    LlmConfig,
    LogConfig,
    SecretsConfig,
    StorageConfig,
    TelegramConfig,
)


def make_config(
    tmp_path: Path,
    *,
    group: int = 0,
    ania: int = 0,
    piotr: int = 0,
) -> Config:
    """Build a Config on temp paths, with chat ids overridable per test.

    Args:
        tmp_path: pytest tmp dir used for the .env, db, and log paths.
        group: Group chat id (0 = unset, the shipped placeholder).
        ania: Ania's DM chat id (0 = unset).
        piotr: Piotr's DM chat id (0 = unset).
    """
    return Config(
        repo_root=tmp_path,
        llm=LlmConfig(
            base_url="https://example.invalid/v1",
            timeout_seconds=30,
            max_retries=1,
            retry_backoff_seconds=0.0,  # no real sleeping in tests
        ),
        secrets=SecretsConfig(env_path=tmp_path / ".env"),
        storage=StorageConfig(db_path=tmp_path / "data" / "test.db"),
        telegram=TelegramConfig(
            token_env_var="TELEGRAM_BOT_TOKEN",
            bot_username="babciobot",
            poll_interval_seconds=0.0,
            poll_timeout_seconds=1,
            drop_pending_updates=True,
        ),
        logs=LogConfig(dir=tmp_path / "logs", level="INFO", max_bytes=1000, backup_count=1),
        chats=ChatsConfig(group=group, dms={"ania": ania, "piotr": piotr}),
        models={"correction": "fake-model", "grading": "fake-grader"},
        learners={
            "ania": LearnerConfig(
                key="ania",
                display_name="Ania",
                anchor_time=dt_time(7, 15),
                timezone="Europe/Warsaw",
            ),
            "piotr": LearnerConfig(
                key="piotr",
                display_name="Piotr",
                anchor_time=dt_time(21, 0),
                timezone="Europe/Warsaw",
            ),
        },
    )


@pytest.fixture
def tmp_config(tmp_path: Path) -> Config:
    """A Config pointed at temp paths, two configured jobs, chat ids still unset."""
    return make_config(tmp_path)


@pytest.fixture
def configured_config(tmp_path: Path) -> Config:
    """A Config with all three chat ids filled in, as after T-03/FYR-180."""
    return make_config(tmp_path, group=-1001234567890, ania=111111, piotr=222222)
