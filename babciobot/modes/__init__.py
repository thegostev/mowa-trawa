"""Learning modes: the one-run contract, the registry, and the shipped modes."""

from __future__ import annotations

from babciobot.modes.base import (
    MaterialDraft,
    MaterialStore,
    Mode,
    ModeContext,
    Poster,
    PrintPoster,
    SystemClock,
    Talk,
    UnknownModeError,
    VolatileMaterialStore,
    available_modes,
    get_mode,
    register,
    timestamp,
)
from babciobot.modes.template.mode import TemplateMode

register(TemplateMode())

__all__ = [
    "MaterialDraft",
    "MaterialStore",
    "Mode",
    "ModeContext",
    "Poster",
    "PrintPoster",
    "SystemClock",
    "Talk",
    "TemplateMode",
    "UnknownModeError",
    "VolatileMaterialStore",
    "available_modes",
    "get_mode",
    "register",
    "timestamp",
]
