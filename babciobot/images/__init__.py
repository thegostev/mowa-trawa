"""Image generation behind an ``ImageProvider`` protocol (LAG-1176).

Public surface: :func:`make_image_provider` picks the implementation from
``config.images.provider``; :class:`ImageResult` is what a caller receives.
"""

from __future__ import annotations

from babciobot.images.call_log import SqliteImageCallLog
from babciobot.images.gemini import GeminiImageProvider
from babciobot.images.provider import (
    ImageCallLog,
    ImageGenerationError,
    ImageProvider,
    ImageProviderError,
    ImageResult,
)
from babciobot.images.registry import make_image_provider

__all__ = [
    "GeminiImageProvider",
    "ImageCallLog",
    "ImageGenerationError",
    "ImageProvider",
    "ImageProviderError",
    "ImageResult",
    "SqliteImageCallLog",
    "make_image_provider",
]
