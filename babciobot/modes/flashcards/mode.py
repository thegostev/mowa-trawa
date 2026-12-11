"""The three-sentence flashcards mode: Ukrainian shown, Polish hidden under spoilers.

One run produces one training material with ``count`` short Ukrainian sentences and their
Polish translations. A writer model drafts the pairs, a second, *different* checker model
reviews them, and a failed sentence is replaced before the material is returned. Sentences
already published are read back from earlier ``flashcards`` materials and never repeated.

The material is posted as one message per sentence: Telegram opens every spoiler in a
message on one tap, so separate messages are the only way to reveal one answer alone
(LAG-1214). ``build`` makes the LLM calls (the runner owns storing and posting);
``--dry-run`` therefore still calls the models but stores nothing. ``coach_brief`` hands
the pairs to the coach as the answer key (ADR 0002).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import cast

from babciobot.config import Config, ConfigError
from babciobot.db.schema import connect
from babciobot.llm.client import LLMClient
from babciobot.materials.models import Material, Talk
from babciobot.materials.repository import MaterialsRepository
from babciobot.modes.base import MaterialDraft, ModeContext, Part
from babciobot.modes.flashcards.generate import (
    CHECK_JOB,
    WRITE_JOB,
    Checker,
    LlmChecker,
    LlmSeam,
    LlmWriter,
    Sentence,
    Writer,
    collect_checked,
)
from babciobot.modes.flashcards.prompts import (
    CHECK_PROMPT,
    GENERATE_PROMPT,
    read_prompt,
)

MODE_NAME = "flashcards"
DEFAULT_COUNT = 3
DEFAULT_MIN_WORDS = 2
DEFAULT_MAX_WORDS = 6

LlmFactory = Callable[[Config], LlmSeam]
UsedReader = Callable[[Config], tuple[str, ...]]


def _setting_int(raw: Mapping[str, object], key: str, default: int) -> int:
    """Coerce one TOML scalar setting to int; TypeError/ValueError when it is not numeric."""
    return int(cast("int | str", raw.get(key, default)))


@dataclass(frozen=True)
class FlashcardsSettings:
    """The ``[modes.flashcards]`` knobs, with the two model ids resolved."""

    count: int
    min_words: int
    max_words: int
    writer_model: str
    checker_model: str

    @classmethod
    def from_config(cls, config: Config) -> FlashcardsSettings:
        """Parse and validate one run's knobs.

        Raises:
            ConfigError: on a non-numeric knob, a nonsensical range, or when both jobs
                resolve to the same model (the checker must be a second, different model).
        """
        raw = config.mode_config(MODE_NAME).settings
        try:
            count = _setting_int(raw, "count", DEFAULT_COUNT)
            min_words = _setting_int(raw, "min_words", DEFAULT_MIN_WORDS)
            max_words = _setting_int(raw, "max_words", DEFAULT_MAX_WORDS)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"Bad [modes.flashcards] value: {exc}") from exc
        if count < 1:
            raise ConfigError("[modes.flashcards] count must be at least 1.")
        if min_words < 1 or max_words < min_words:
            raise ConfigError(
                f"[modes.flashcards] needs 1 <= min_words <= max_words, got "
                f"{min_words} and {max_words}."
            )
        writer_model = str(raw.get("writer_model") or config.model_for(WRITE_JOB))
        checker_model = str(raw.get("checker_model") or config.model_for(CHECK_JOB))
        if writer_model == checker_model:
            raise ConfigError(
                f"[modes.flashcards] writer_model and checker_model are both {writer_model!r}. "
                f"The Polish must be checked by a second, different model: set model ids in "
                f"[models] {WRITE_JOB}/{CHECK_JOB} or in [modes.flashcards]."
            )
        return cls(
            count=count,
            min_words=min_words,
            max_words=max_words,
            writer_model=writer_model,
            checker_model=checker_model,
        )


def render_pair(index: int, pair: Sentence) -> str:
    """Render one group message: the Ukrainian sentence with its hidden Polish below."""
    return f"{index}. {pair.ukrainian}\n🇵🇱 {pair.polish}"


def render_pairs(pairs: tuple[Sentence, ...]) -> str:
    """Render the full one-message view of the pairs (storage, elements, coach brief)."""
    return "\n\n".join(
        render_pair(index, pair) for index, pair in enumerate(pairs, start=1)
    )


def render_answer_key(pairs: tuple[Sentence, ...]) -> str:
    """Render the coach's answer key as Ukrainian -> Polish, one pair per line."""
    return "\n".join(
        f"{index}. {pair.ukrainian} → {pair.polish}"
        for index, pair in enumerate(pairs, start=1)
    )


def read_used_sentences(config: Config) -> tuple[str, ...]:
    """Return every Ukrainian sentence earlier flashcards runs already published."""
    if not config.storage.db_path.exists():
        return ()
    conn = connect(config.storage.db_path)
    try:
        return MaterialsRepository(conn).elements_for_mode(MODE_NAME)
    finally:
        conn.close()


class FlashcardsMode:
    """Build one three-sentence flashcards material per run."""

    name = MODE_NAME
    produces_material = True
    coach_brief_header = (
        "The learner saw Ukrainian sentences, each posted as its own message with the "
        "Polish hidden under a spoiler. The answer key (Ukrainian → Polish) is:"
    )

    def __init__(
        self,
        *,
        llm_factory: LlmFactory = LLMClient,
        used_reader: UsedReader = read_used_sentences,
    ) -> None:
        """Args:
        llm_factory: Builds the shared LLM client; tests inject a scripted fake.
        used_reader: Read-only source of already published sentences.
        """
        self._llm_factory = llm_factory
        self._used_reader = used_reader

    def build(self, ctx: ModeContext) -> MaterialDraft:
        """Draft, check and return one flashcards material; send and store nothing."""
        settings = FlashcardsSettings.from_config(ctx.config)
        used = self._used_reader(ctx.config)
        generate_template = read_prompt(ctx.repo_root, GENERATE_PROMPT)
        check_template = read_prompt(ctx.repo_root, CHECK_PROMPT)

        llm = self._llm_factory(ctx.config)
        try:
            pairs = collect_checked(
                count=settings.count,
                min_words=settings.min_words,
                max_words=settings.max_words,
                used=used,
                writer=self._writer(llm, settings, generate_template),
                checker=self._checker(llm, settings, check_template),
            )
        finally:
            close = getattr(llm, "close", None)
            if callable(close):
                close()

        return MaterialDraft(
            mode=self.name,
            text=render_pairs(pairs),
            answer_key=render_answer_key(pairs),
            hidden=tuple(pair.polish for pair in pairs),
            elements=tuple(pair.ukrainian for pair in pairs),
            parts=tuple(
                Part(text=render_pair(index, pair), hidden=(pair.polish,))
                for index, pair in enumerate(pairs, start=1)
            ),
        )

    def _writer(
        self, llm: LlmSeam, settings: FlashcardsSettings, template: str
    ) -> Writer:
        """Build the writer adapter for this run's model and word range."""
        return LlmWriter(
            llm,
            template=template,
            model=settings.writer_model,
            min_words=settings.min_words,
            max_words=settings.max_words,
        )

    def _checker(
        self, llm: LlmSeam, settings: FlashcardsSettings, template: str
    ) -> Checker:
        """Build the checker adapter for this run's second model."""
        return LlmChecker(llm, template=template, model=settings.checker_model)

    def on_reply(self, talk: Talk, material: Material, text: str) -> str | None:
        """Defer every reply to the coach: doubts in a talk need the persona."""
        return None

    def coach_brief(self, material: Material) -> str:
        """Give the coach the Ukrainian/Polish pairs as the answer key."""
        answer_key = _answer_key_text(material.answer_key_json)
        if not answer_key:
            return "The learner saw flashcards with no answer key."
        return f"{self.coach_brief_header}\n{answer_key}"


def _answer_key_text(answer_key_json: str | None) -> str:
    """Return the answer key stored as ``{"text": ...}``, or an empty string."""
    if not answer_key_json:
        return ""
    try:
        payload = json.loads(answer_key_json)
    except json.JSONDecodeError:
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("text") or "").strip()
