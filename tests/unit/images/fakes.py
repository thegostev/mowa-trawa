"""Fake Gemini transport for offline image tests (LAG-1176)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any


def image_response(data: bytes = b"fake-png-bytes", mime_type: str = "image/png") -> Any:
    """Build a response shaped like ``client.models.generate_content``'s."""
    part = SimpleNamespace(inline_data=SimpleNamespace(data=data, mime_type=mime_type))
    content = SimpleNamespace(parts=[part])
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)])


class FakeModels:
    """Records generate_content calls and returns a canned response or raises."""

    def __init__(self, *, response: Any = None, error: Exception | None = None) -> None:
        self.response = response if response is not None else image_response()
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        """Record the call, then return the response or raise the canned error."""
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


class FakeClient:
    """Minimal stand-in for ``google.genai.Client``."""

    def __init__(self, *, response: Any = None, error: Exception | None = None) -> None:
        self.models = FakeModels(response=response, error=error)
