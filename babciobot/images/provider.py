"""Image-generation providers and the shared result/logging contract (LAG-1176).

The provider is deliberately **synchronous**, like :class:`babciobot.llm.LLMClient`:
callers inside async handlers wrap it with ``asyncio.to_thread`` (see AGENTS.md traps),
so one blocking contract serves both the LLM and the image path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class ImageProviderError(Exception):
    """Base class for image-provider failures."""


class ImageGenerationError(ImageProviderError):
    """The provider ran but returned no usable image, or the API call failed."""


@dataclass(frozen=True)
class ImageResult:
    """One generated picture plus the prompt/model that produced it."""

    image_bytes: bytes
    mime_type: str
    prompt: str
    model: str


class ImageCallLog(Protocol):
    """One row per image attempt — the same ``llm_calls`` shape as LLM calls."""

    def log(
        self,
        *,
        job: str,
        model: str,
        attempt: int,
        status: str,
        latency_ms: int | None,
        error: str | None = None,
        response_preview: str | None = None,
    ) -> None:
        """Append one attempt row; success and failure both count."""
        ...


class ImageProvider(Protocol):
    """A config-selected image generator. Blocking; callers use ``asyncio.to_thread``."""

    name: str
    model: str

    def generate(self, prompt: str) -> ImageResult:
        """Generate one picture from a text prompt, logging the attempt."""
        ...
