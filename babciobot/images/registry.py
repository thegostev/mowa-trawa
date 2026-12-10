"""Provider selection keyed by ``[images] provider`` in config.toml (LAG-1176).

Adding a local Ollama image model later means one entry in ``_PROVIDERS``; callers keep
building providers through :func:`make_image_provider`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from babciobot.config import Config, ConfigError
from babciobot.images.call_log import SqliteImageCallLog
from babciobot.images.gemini import GeminiImageProvider
from babciobot.images.provider import ImageCallLog, ImageProvider

_PROVIDERS: dict[str, Callable[..., ImageProvider]] = {
    "gemini": GeminiImageProvider,
}


def make_image_provider(
    config: Config,
    *,
    api_key: str | None = None,
    client: Any = None,
    log: ImageCallLog | None = None,
) -> ImageProvider:
    """Build the provider named by ``config.images.provider``.

    Args:
        config: Loaded config; ``[images]`` picks the implementation.
        api_key: Override the provider's key resolution (tests).
        client: Inject a fake transport (tests); skips key resolution.
        log: Inject an ``ImageCallLog``; defaults to the SQLite writer.

    Raises:
        ConfigError: if the provider name is unknown, naming the known ones.
    """
    name = config.images.provider
    provider_cls = _PROVIDERS.get(name)
    if provider_cls is None:
        known = ", ".join(sorted(_PROVIDERS))
        raise ConfigError(
            f"Unknown [images] provider {name!r}. Known providers: {known}. "
            f"Add one in babciobot/images/registry.py or fix the typo in config.toml."
        )
    return provider_cls(config, api_key=api_key, client=client, log=log)


__all__ = [
    "ImageCallLog",
    "SqliteImageCallLog",
    "make_image_provider",
]
