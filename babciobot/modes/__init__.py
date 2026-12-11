"""Learning modes: the one-run contract, the registry, and the shipped modes."""

from __future__ import annotations

from babciobot.modes.base import (
    MaterialDraft,
    MaterialStore,
    Mode,
    ModeContext,
    Poster,
    PrintPoster,
    ReportDraft,
    SystemClock,
    Talk,
    UnknownModeError,
    VolatileMaterialStore,
    available_modes,
    get_mode,
    register,
    timestamp,
)
from babciobot.modes.flashcards.mode import FlashcardsMode
from babciobot.modes.heartbeat.mode import HeartbeatMode
from babciobot.modes.picture.mode import PictureMode
from babciobot.modes.template.mode import TemplateMode

register(TemplateMode())
register(HeartbeatMode())
register(FlashcardsMode())
register(PictureMode())

__all__ = [
    "FlashcardsMode",
    "HeartbeatMode",
    "MaterialDraft",
    "MaterialStore",
    "Mode",
    "ModeContext",
    "PictureMode",
    "Poster",
    "PrintPoster",
    "ReportDraft",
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
