"""Tests for the picture mode (oral 1): scene prompt, image, caption, coach brief."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from babciobot.config import ConfigError, ModeConfig
from babciobot.images.provider import ImageResult
from babciobot.materials.models import Material, MaterialStatus
from babciobot.modes import get_mode
from babciobot.modes.base import MaterialDraft, ModeContext, SystemClock
from babciobot.modes.picture import PictureMode, PictureSettings
from babciobot.modes.picture.mode import MODE_NAME, QUESTIONS, SCENE_JOB
from babciobot.modes.picture.schemas import ScenePrompt

REPO_ROOT = Path(__file__).resolve().parents[3]
SCENE = "A busy schoolyard with three teenagers, a football, and a poster."


class FakeLlm:
    """A scripted LLM seam recording the picture_scene job and its model."""

    def __init__(self, scene: str = SCENE) -> None:
        self.calls: list[dict[str, Any]] = []
        self.scene = ScenePrompt(prompt=scene)

    def complete_json(
        self,
        job: str,
        messages: list[dict[str, str]],
        schema_model: Any,
        *,
        model: str | None = None,
    ) -> Any:
        """Record the call and return the canned scene."""
        assert schema_model is ScenePrompt
        self.calls.append({"job": job, "messages": messages, "model": model})
        return self.scene


class FakeImageProvider:
    """Records prompts and returns fixed image bytes."""

    name = "fake"
    model = "fake-image"

    def __init__(self, *, error: Exception | None = None) -> None:
        self.prompts: list[str] = []
        self.error = error

    def generate(self, prompt: str) -> ImageResult:
        """Record the prompt, then return the canned image or raise."""
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return ImageResult(
            image_bytes=b"png-bytes",
            mime_type="image/png",
            prompt=prompt,
            model=self.model,
        )


def picture_config(tmp_config: Any, **settings: Any) -> Any:
    """Add the picture_scene job and optional [modes.picture] knobs."""
    return dataclasses.replace(
        tmp_config,
        models={"picture_scene": "scene-model"},
        modes={"picture": ModeConfig(settings=settings)},
    )


def make_ctx(config: Any, *, dry_run: bool = False) -> ModeContext:
    """Build the mode context against the real repo, which holds prompts/."""
    return ModeContext(
        config=config, clock=SystemClock(), repo_root=REPO_ROOT, dry_run=dry_run
    )


def make_mode(
    llm: FakeLlm, provider: FakeImageProvider | None = None
) -> tuple[PictureMode, FakeImageProvider]:
    """Build the mode with a scripted LLM and a recording image provider."""
    image = provider if provider is not None else FakeImageProvider()
    return (
        PictureMode(llm_factory=lambda config: llm, image_factory=lambda config: image),
        image,
    )


# ------------------------------------------------------------------- build


def test_registry_exposes_picture() -> None:
    """The mode ships registered under the name the scheduler uses."""
    mode = get_mode("picture")
    assert mode.name == "picture"
    assert mode.produces_material is True


def test_build_asks_for_a_scene_prompt_with_the_configured_model(
    tmp_config: Any,
) -> None:
    """One LLM job writes the scene prompt, on the picture_scene model."""
    llm = FakeLlm()
    mode, _ = make_mode(llm)
    config = picture_config(tmp_config, scene_model="chosen-model")

    mode.build(make_ctx(config))

    assert llm.calls[0]["job"] == SCENE_JOB
    assert llm.calls[0]["model"] == "chosen-model"
    assert llm.calls[0]["messages"][0]["role"] == "user"
    assert "telc" in llm.calls[0]["messages"][0]["content"].lower()


def test_build_defaults_the_scene_model_to_the_job_model(tmp_config: Any) -> None:
    """Without a mode knob the model comes from [models] picture_scene."""
    llm = FakeLlm()
    mode, _ = make_mode(llm)

    mode.build(make_ctx(picture_config(tmp_config)))

    assert llm.calls[0]["model"] == "scene-model"


def test_build_generates_the_picture_from_the_scene_prompt(tmp_config: Any) -> None:
    """The image provider receives the LLM's scene prompt; the draft carries the bytes."""
    llm, provider = FakeLlm(), FakeImageProvider()
    mode, image = make_mode(llm, provider)

    material = mode.build(make_ctx(picture_config(tmp_config)))

    assert image.prompts == [SCENE]
    assert material.photo == b"png-bytes"
    assert material.answer_key == SCENE


def test_build_caption_carries_the_three_telc_questions(tmp_config: Any) -> None:
    """The group caption is the fixed question set a learner answers."""
    llm = FakeLlm()
    mode, _ = make_mode(llm)

    material = mode.build(make_ctx(picture_config(tmp_config)))

    assert all(question in material.text for question in QUESTIONS)
    assert material.mode == MODE_NAME
    assert material.parts == ()


def test_dry_run_skips_image_generation(tmp_config: Any) -> None:
    """--dry-run still writes the scene prompt but never buys an image."""
    llm = FakeLlm()
    provider = FakeImageProvider(error=AssertionError("image must not be generated"))
    mode, _ = make_mode(llm, provider)

    material = mode.build(make_ctx(picture_config(tmp_config), dry_run=True))

    assert provider.prompts == []
    assert material.photo is None
    assert material.answer_key == SCENE
    assert all(question in material.text for question in QUESTIONS)


def test_empty_scene_prompt_is_refused_before_any_image(tmp_config: Any) -> None:
    """A blank model answer must not buy a picture with an empty prompt."""
    mode, provider = make_mode(FakeLlm(scene="   "), FakeImageProvider())

    with pytest.raises(ValueError, match="empty scene prompt"):
        mode.build(make_ctx(picture_config(tmp_config)))
    assert provider.prompts == []


def test_image_failure_propagates(tmp_config: Any) -> None:
    """A provider failure is the runner's exit-1 path, not a silent empty material."""
    llm = FakeLlm()
    provider = FakeImageProvider(error=RuntimeError("gemini down"))
    mode, _ = make_mode(llm, provider)

    with pytest.raises(RuntimeError, match="gemini down"):
        mode.build(make_ctx(picture_config(tmp_config)))


# ------------------------------------------------------------------ settings


def test_settings_reject_a_missing_model(tmp_config: Any) -> None:
    """No picture_scene model and no default is a config error, not a crash later."""
    config = dataclasses.replace(tmp_config, models={}, modes={})
    with pytest.raises(ConfigError, match="model"):
        PictureSettings.from_config(config)


def test_settings_read_the_mode_table(tmp_config: Any) -> None:
    """A [modes.picture] scene_model wins over [models] picture_scene."""
    settings = PictureSettings.from_config(
        picture_config(tmp_config, scene_model="mode-model")
    )
    assert settings.scene_model == "mode-model"


# --------------------------------------------------------------- coach talk


def _stored_material(material: MaterialDraft, *, content: str | None = None) -> Material:
    """Build the stored shape of a picture material for coach_brief."""
    return Material(
        id=1,
        mode=material.mode,
        group_slug="ania-piotr",
        content_json=json.dumps({"text": content if content is not None else material.text}),
        answer_key_json=json.dumps({"text": material.answer_key}),
        group_message_id=None,
        status=MaterialStatus.CREATED,
        created_at="2026-01-02T03:04:05+00:00",
        posted_at=None,
    )


def test_coach_brief_hands_over_scene_prompt_and_questions(tmp_config: Any) -> None:
    """Text answers are compared against the prompt without an image-reading model."""
    llm = FakeLlm()
    mode, _ = make_mode(llm)
    material = mode.build(make_ctx(picture_config(tmp_config)))

    brief = mode.coach_brief(_stored_material(material))

    assert SCENE in brief
    assert all(question in brief for question in QUESTIONS)


def test_coach_brief_survives_a_missing_answer_key(tmp_config: Any) -> None:
    """A row without an answer key still tells the coach what the learner saw."""
    llm = FakeLlm()
    mode, _ = make_mode(llm)
    material = mode.build(make_ctx(picture_config(tmp_config)))
    stored = dataclasses.replace(_stored_material(material), answer_key_json=None)

    brief = mode.coach_brief(stored)

    assert all(question in brief for question in QUESTIONS)
    assert "no scene prompt" in brief.lower()


def test_on_reply_defers_to_the_coach() -> None:
    """Every answer in a picture talk goes through coach.reply (ADR 0002)."""
    mode, _ = make_mode(FakeLlm())
    assert mode.on_reply(None, None, "Opisuję zdjęcie.") is None  # type: ignore[arg-type]


# ------------------------------------------------------------- prompt file


def test_prompt_file_is_committed() -> None:
    """The prompt lives in prompts/, never as a string in code (AGENTS.md)."""
    assert (REPO_ROOT / "prompts" / "picture_scene.md").is_file()
