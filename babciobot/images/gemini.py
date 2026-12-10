"""Gemini Flash Image provider behind the ``ImageProvider`` protocol (LAG-1176).

One prompt in, one picture out, using the official ``google-genai`` SDK. The API key is
resolved through :func:`babciobot.config.get_secret` (``GEMINI_API_KEY``; the real key
lives in the macOS Keychain) and never appears in config, logs, or results.

No retries: each image costs roughly $0.04, so a failed call is logged once and re-raised
rather than silently re-billed. Every attempt writes one ``llm_calls`` row.
"""

from __future__ import annotations

import time
from typing import Any

from google.genai import types

from babciobot.config import Config, get_secret
from babciobot.images.call_log import SqliteImageCallLog
from babciobot.images.provider import (
    ImageCallLog,
    ImageGenerationError,
    ImageResult,
)

JOB = "image"
DEFAULT_MIME = "image/png"
# Image-only output: one picture per call, no caption text to discard.
RESPONSE_MODALITIES = ["IMAGE"]
KEY_ENV_VAR = "GEMINI_API_KEY"
KEY_HINT = (
    "The Gemini key lives in the macOS Keychain. Load it at run time with: export "
    "GEMINI_API_KEY=$(security find-generic-password -s gemini-api-key -a \"$USER\" -w)"
)


class GeminiImageProvider:
    """Generate one picture with ``gemini-3.1-flash-image`` (blocking, no retries).

    Args:
        config: Loaded ``Config``; ``config.images`` supplies model and timeout.
        api_key: Override the resolved ``GEMINI_API_KEY`` (tests pass a dummy).
        client: Inject a ``google.genai.Client``-compatible fake; skips key resolution.
        log: Inject an ``ImageCallLog``; defaults to the SQLite ``llm_calls`` writer.
    """

    name = "gemini"

    def __init__(
        self,
        config: Config,
        *,
        api_key: str | None = None,
        client: Any = None,
        log: ImageCallLog | None = None,
    ) -> None:
        self.model = config.images.model
        self.timeout_seconds = config.images.timeout_seconds
        if client is None:
            if api_key is None:
                api_key = get_secret(config, KEY_ENV_VAR, hint=KEY_HINT)
            client = _build_client(api_key, self.timeout_seconds)
        self._client = client
        self._log = log if log is not None else SqliteImageCallLog(config.storage.db_path)

    def generate(self, prompt: str) -> ImageResult:
        """Generate one picture from ``prompt``; log the attempt either way.

        Raises:
            ImageGenerationError: when the API call fails or the response holds no image.
        """
        start = time.monotonic()
        try:
            response = self._client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(response_modalities=RESPONSE_MODALITIES),
            )
            image_bytes, mime_type = _extract_image(response)
        except ImageGenerationError as exc:
            self._log_failure(start, exc)
            raise
        except Exception as exc:
            wrapped = ImageGenerationError(
                f"Gemini image generation failed for model {self.model!r}: {exc}"
            )
            self._log_failure(start, wrapped)
            raise wrapped from exc

        self._log.log(
            job=JOB,
            model=self.model,
            attempt=1,
            status="ok",
            latency_ms=_latency_ms(start),
            response_preview=f"{mime_type}, {len(image_bytes)} bytes",
        )
        return ImageResult(
            image_bytes=image_bytes,
            mime_type=mime_type,
            prompt=prompt,
            model=self.model,
        )

    def _log_failure(self, start: float, exc: Exception) -> None:
        """Write the error row for a failed attempt."""
        self._log.log(
            job=JOB,
            model=self.model,
            attempt=1,
            status="error",
            latency_ms=_latency_ms(start),
            error=str(exc),
        )


def _build_client(api_key: str, timeout_seconds: float) -> Any:
    """Build the real SDK client; imported lazily so tests need no SDK internals."""
    from google import genai

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
    )


def _extract_image(response: Any) -> tuple[bytes, str]:
    """Pull the first inline image out of a Gemini response.

    Raises:
        ImageGenerationError: if no candidate carries image bytes (e.g. a safety block).
    """
    for candidate in getattr(response, "candidates", None) or []:
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            data = getattr(inline, "data", None) if inline is not None else None
            if data:
                mime_type = getattr(inline, "mime_type", None) or DEFAULT_MIME
                return bytes(data), mime_type
    reason = getattr(getattr(response, "prompt_feedback", None), "block_reason", None)
    detail = f" (block_reason={reason})" if reason else ""
    raise ImageGenerationError(f"Gemini returned no image data{detail}")


def _latency_ms(start: float) -> int:
    """Milliseconds elapsed since a ``time.monotonic()`` mark."""
    return int((time.monotonic() - start) * 1000)
