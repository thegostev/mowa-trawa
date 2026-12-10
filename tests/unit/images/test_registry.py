"""Tests for image-provider selection from config (LAG-1176)."""

from __future__ import annotations

import dataclasses

import pytest

from babciobot.config import ConfigError
from babciobot.images import GeminiImageProvider, make_image_provider

from .fakes import FakeClient


def test_factory_selects_gemini_from_config(tmp_config) -> None:
    """The default provider value builds a GeminiImageProvider with its model/timeout."""
    provider = make_image_provider(tmp_config, client=FakeClient(), log=None)
    assert isinstance(provider, GeminiImageProvider)
    assert provider.name == "gemini"
    assert provider.model == "gemini-3.1-flash-image"
    assert provider.timeout_seconds == tmp_config.images.timeout_seconds


def test_factory_unknown_provider_names_known_ones(tmp_config) -> None:
    """A typo in [images] provider fails loudly and lists what is available."""
    cfg = dataclasses.replace(tmp_config, images=dataclasses.replace(tmp_config.images, provider="dalle"))
    with pytest.raises(ConfigError, match="gemini"):
        make_image_provider(cfg, client=FakeClient())
