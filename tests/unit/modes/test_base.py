"""Tests for the mode contract, the registry, and the [modes.<name>] config section."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from babciobot.config import ConfigError, load_config
from babciobot.modes import available_modes, get_mode
from babciobot.modes.base import (
    MaterialDraft,
    ModeContext,
    UnknownModeError,
    VolatileMaterialStore,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
REPO_CONFIG = REPO_ROOT / "config.example.toml"

# The minimum load_config accepts: [llm] is mandatory. env_path points nowhere on purpose.
MINIMAL_CONFIG = """
[llm]
base_url = "https://example.invalid/v1"
timeout_seconds = 1
max_retries = 0
retry_backoff_seconds = 0.0

[secrets]
env_path = "/nonexistent/babciobot-test.env"
"""


class FixedClock:
    """A clock frozen at one instant."""

    def __init__(self, moment: datetime) -> None:
        self._moment = moment

    def now(self) -> datetime:
        """Return the frozen instant."""
        return self._moment


def test_template_mode_is_registered() -> None:
    """The template mode ships registered, so the entry point works end to end today."""
    assert get_mode("template").name == "template"


def test_available_modes_lists_template() -> None:
    """The registry exposes its names for error messages and --help."""
    assert "template" in available_modes()


def test_unknown_mode_lists_available_names() -> None:
    """An unknown mode fails with the names that do exist, not a bare KeyError."""
    with pytest.raises(UnknownModeError, match="template"):
        get_mode("no-such-mode")


def test_template_build_returns_material_using_the_context_clock(tmp_config: Any) -> None:
    """build() takes config + clock from ModeContext and returns a MaterialDraft."""
    clock = FixedClock(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    ctx = ModeContext(config=tmp_config, clock=clock, repo_root=tmp_config.repo_root)
    material = get_mode("template").build(ctx)
    assert isinstance(material, MaterialDraft)
    assert material.mode == "template"
    assert "2026-01-02" in material.text


def test_material_is_frozen() -> None:
    """Domain data crosses module boundaries as frozen dataclasses, never dicts."""
    material = MaterialDraft(mode="template", text="x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        material.text = "y"  # type: ignore[misc]


def test_modes_section_parses_enabled_and_knobs(tmp_path: Path) -> None:
    """A [modes.<name>] table carries enabled plus any mode-specific knobs."""
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL_CONFIG + "\n[modes.template]\nenabled = false\ncount = 3\n")
    cfg = load_config(path, load_secrets=False)
    mode = cfg.mode_config("template")
    assert mode.enabled is False
    assert mode.settings["count"] == 3


def test_unlisted_mode_is_enabled_by_default(tmp_config: Any) -> None:
    """A mode added in code runs until a config table explicitly switches it off."""
    assert tmp_config.mode_config("anything").enabled is True


def test_non_boolean_enabled_is_rejected(tmp_path: Path) -> None:
    """enabled = "yes" is a typo, not a truthy value; reject it at load time."""
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL_CONFIG + '\n[modes.template]\nenabled = "yes"\n')
    with pytest.raises(ConfigError, match="enabled"):
        load_config(path, load_secrets=False)


def test_example_config_enables_template() -> None:
    """The committed template is a working example of the [modes.<name>] shape."""
    cfg = load_config(REPO_CONFIG, load_secrets=False)
    assert cfg.mode_config("template").enabled is True


def test_volatile_store_assigns_increasing_ids_and_marks_posted() -> None:
    """The placeholder store behaves enough like a repository to exercise the runner."""
    store = VolatileMaterialStore()
    material = MaterialDraft(mode="template", text="x")
    first = store.save(material)
    second = store.save(material)
    assert (first, second) == (1, 2)
    store.mark_posted(first)
    assert store.is_posted(first)
    assert not store.is_posted(second)
