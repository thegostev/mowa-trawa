"""The picture mode (telc oral 1): one picture, three questions, one talk.

``[modes.picture] source`` picks where the picture comes from: ``"generated"`` (below) or
``"folder"``, which posts a stored picture with its own description as the answer key and
never calls the LLM or the image provider (see :mod:`babciobot.modes.picture.folder`).

One run writes a scene prompt with the ``picture_scene`` LLM job, generates the picture
(LAG-1176), and returns the caption with the three telc questions. The scene prompt is
the answer key: ``coach_brief`` hands it to the coach, so a text answer is compared
against a description instead of an image-reading model. A dry run stops before the image
provider, because printing the prompt and questions must not cost a picture. Voice
answers arrive with LAG-1171; until then the talk handles text.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from babciobot.config import Config, ConfigError
from babciobot.images import ImageProvider, make_image_provider
from babciobot.llm.client import LLMClient
from babciobot.materials.models import Material, Talk
from babciobot.modes.base import MaterialDraft, ModeContext
from babciobot.modes.picture.folder import pick_unused, read_used, used_key
from babciobot.modes.picture.prompts import SCENE_PROMPT, read_prompt
from babciobot.modes.picture.schemas import ScenePrompt

MODE_NAME = "picture"
SCENE_JOB = "picture_scene"
SOURCE_GENERATED = "generated"
SOURCE_FOLDER = "folder"
SOURCES = (SOURCE_GENERATED, SOURCE_FOLDER)
DEFAULT_FOLDER = "pictures"

CAPTION_HEADER = "🖼 Oral 1 - obrazek"
QUESTIONS = (
    "1. Co widzisz na zdjęciu? Opisz osoby, miejsce i to, co robią.",
    "2. Opowiedz o podobnej sytuacji z Twojego życia.",
    "3. Co myślisz o tej sytuacji? Podaj swoją opinię.",
)
CAPTION = (
    f"{CAPTION_HEADER}\n"
    "Naciśnij przycisk pod zdjęciem i odpowiedz w prywatnej wiadomości.\n\n"
    + "\n".join(QUESTIONS)
)

BRIEF_HEADER = (
    "The learner saw a picture, with the telc oral-1 questions below. Compare the "
    "learner's Polish answer against the scene description (people, place, action, "
    "visible details), not against the image itself."
)


class LlmSeam(Protocol):
    """The one LLM method the mode needs; ``LLMClient`` satisfies it."""

    def complete_json(
        self,
        job: str,
        messages: list[dict[str, str]],
        schema_model: Any,
        *,
        model: str | None = None,
    ) -> Any:
        """Run one JSON-schema completion."""


LlmFactory = Callable[[Config], LlmSeam]
ImageFactory = Callable[[Config], ImageProvider]


@dataclass(frozen=True)
class PictureSettings:
    """The ``[modes.picture]`` knobs: picture source, folder, and scene model."""

    scene_model: str
    source: str = SOURCE_GENERATED
    folder: Path = Path(DEFAULT_FOLDER)

    @classmethod
    def from_config(cls, config: Config) -> PictureSettings:
        """Read ``source`` and ``folder``; resolve ``scene_model`` for the generated source.

        Raises:
            ConfigError: if ``source`` is unknown, or the generated source has no model.
        """
        raw = config.mode_config(MODE_NAME).settings
        source = str(raw.get("source") or SOURCE_GENERATED).strip().lower()
        if source not in SOURCES:
            raise ConfigError(
                f"Bad [modes.picture] source {source!r}: use one of {', '.join(SOURCES)}."
            )
        folder = Path(str(raw.get("folder") or DEFAULT_FOLDER)).expanduser()
        if not folder.is_absolute():
            folder = config.repo_root / folder
        model = str(raw.get("scene_model") or "").strip()
        if source == SOURCE_GENERATED:
            model = model or config.model_for(SCENE_JOB)
        return cls(scene_model=model, source=source, folder=folder)


class PictureMode:
    """Build one picture material per run."""

    name = MODE_NAME
    produces_material = True

    def __init__(
        self,
        *,
        llm_factory: LlmFactory = LLMClient,
        image_factory: ImageFactory = make_image_provider,
    ) -> None:
        """Args:
        llm_factory: Builds the shared LLM client; tests inject a scripted fake.
        image_factory: Builds the image provider; never called on a dry run.
        """
        self._llm_factory = llm_factory
        self._image_factory = image_factory

    def build(self, ctx: ModeContext) -> MaterialDraft:
        """Write the scene prompt, generate the picture, return the group material.

        A dry run keeps the prompt and questions in the draft but skips the image call.
        """
        settings = PictureSettings.from_config(ctx.config)
        if settings.source == SOURCE_FOLDER:
            return self._from_folder(ctx, settings)
        template = read_prompt(ctx.repo_root, SCENE_PROMPT)
        scene = self._scene_prompt(ctx.config, settings, template)
        prompt = scene.prompt.strip()
        if not prompt:
            raise ValueError("picture_scene returned an empty scene prompt")
        if ctx.dry_run:
            return MaterialDraft(mode=self.name, text=CAPTION, answer_key=prompt)
        image = self._image_factory(ctx.config).generate(prompt)
        return MaterialDraft(
            mode=self.name,
            text=CAPTION,
            answer_key=prompt,
            photo=image.image_bytes,
        )

    def _from_folder(self, ctx: ModeContext, settings: PictureSettings) -> MaterialDraft:
        """Pick this group's next unused stored picture; storing the draft marks it used."""
        used = read_used(ctx.config, MODE_NAME, ctx.group_slug)
        picture = pick_unused(settings.folder, used, group_slug=ctx.group_slug)
        return MaterialDraft(
            mode=self.name,
            text=CAPTION,
            answer_key=picture.description,
            elements=(used_key(picture.name),),
            photo=picture.image_bytes,
        )

    def _scene_prompt(
        self, config: Config, settings: PictureSettings, template: str
    ) -> ScenePrompt:
        """Run the one LLM job that writes the image prompt."""
        llm = self._llm_factory(config)
        try:
            return llm.complete_json(
                SCENE_JOB,
                [{"role": "user", "content": template}],
                ScenePrompt,
                model=settings.scene_model,
            )
        finally:
            close = getattr(llm, "close", None)
            if callable(close):
                close()

    def on_reply(self, talk: Talk, material: Material, text: str) -> str | None:
        """Defer every reply to the coach (ADR 0002)."""
        return None

    def coach_brief(self, material: Material) -> str:
        """Give the coach the scene prompt and the questions the learner saw."""
        questions = _text_field(material.content_json)
        scene = _text_field(material.answer_key_json)
        lines = [BRIEF_HEADER]
        if questions:
            lines.append(f"\nQuestions:\n{questions}")
        if scene:
            lines.append(f"\nScene description (English):\n{scene}")
        else:
            lines.append("\nThis material has no scene prompt or description.")
        return "\n".join(lines)


def _text_field(json_text: str | None) -> str:
    """Return the ``{"text": ...}`` payload a mode stores, or an empty string."""
    if not json_text:
        return ""
    try:
        payload = json.loads(json_text)
    except json.JSONDecodeError:
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("text") or "").strip()
