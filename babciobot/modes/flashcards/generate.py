"""Write, check and repair flashcard sentences without any transport or database code.

The writer model produces pairs; a second, different checker model reviews every pair.
Pairs that fail the word range or were used before are dropped; a failed Polish is
replaced either by the checker's correction or by the writer on the next round. The
seams are protocols, so tests script both models without a network.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from babciobot.modes.flashcards.prompts import render_check_prompt, render_generate_prompt
from babciobot.modes.flashcards.schemas import CheckResult, SentenceSet

WRITE_JOB = "flashcards_generate"
CHECK_JOB = "flashcards_check"

#: How many writer/checker rounds may run before the material is declared impossible.
MAX_ROUNDS = 3


class GenerationError(RuntimeError):
    """The configured models could not deliver the requested number of checked pairs."""


@dataclass(frozen=True)
class Sentence:
    """One accepted flashcard: the Ukrainian the learner sees and the Polish behind it."""

    ukrainian: str
    polish: str


@dataclass(frozen=True)
class Review:
    """The checker's verdict on one sentence."""

    ok: bool
    corrected_polish: str | None = None


class Writer(Protocol):
    """Produces new sentence pairs, avoiding the sentences already used."""

    def write(self, *, count: int, used: tuple[str, ...]) -> tuple[Sentence, ...]:
        """Return up to ``count`` new pairs that do not repeat ``used``."""


class Checker(Protocol):
    """Reviews sentence pairs with a second, different model."""

    def check(self, sentences: tuple[Sentence, ...]) -> tuple[Review, ...]:
        """Return one review per sentence, in the same order."""


class LlmSeam(Protocol):
    """The one LLM method the adapters need; ``LLMClient`` satisfies it."""

    def complete_json(
        self,
        job: str,
        messages: list[dict[str, str]],
        schema_model: Any,
        *,
        model: str | None = None,
    ) -> Any:
        """Run one JSON-schema completion."""


def normalize(text: str) -> str:
    """Collapse whitespace and case-fold a sentence for the never-repeat check."""
    return re.sub(r"\s+", " ", text).strip().casefold()


def word_count(text: str) -> int:
    """Count whitespace-separated words."""
    return len(text.split())


class LlmWriter:
    """Writer adapter over the shared LLM client and the committed prompt."""

    def __init__(
        self,
        llm: LlmSeam,
        *,
        template: str,
        model: str,
        min_words: int,
        max_words: int,
    ) -> None:
        """Store the client, the prompt template and the run's word range."""
        self._llm = llm
        self._template = template
        self._model = model
        self._min_words = min_words
        self._max_words = max_words

    def write(self, *, count: int, used: tuple[str, ...]) -> tuple[Sentence, ...]:
        """Ask the writer model for ``count`` pairs and return them in order."""
        prompt = render_generate_prompt(
            self._template,
            count=count,
            min_words=self._min_words,
            max_words=self._max_words,
            used=used,
        )
        result: SentenceSet = self._llm.complete_json(
            WRITE_JOB,
            [{"role": "system", "content": prompt}],
            SentenceSet,
            model=self._model,
        )
        return tuple(
            Sentence(item.ukrainian.strip(), item.polish.strip()) for item in result.sentences
        )


class LlmChecker:
    """Checker adapter over the shared LLM client and the committed prompt."""

    def __init__(self, llm: LlmSeam, *, template: str, model: str) -> None:
        """Store the client, the prompt template and the second model id."""
        self._llm = llm
        self._template = template
        self._model = model

    def check(self, sentences: tuple[Sentence, ...]) -> tuple[Review, ...]:
        """Ask the checker model to review every pair, in order."""
        prompt = render_check_prompt(
            self._template,
            tuple((sentence.ukrainian, sentence.polish) for sentence in sentences),
        )
        result: CheckResult = self._llm.complete_json(
            CHECK_JOB,
            [{"role": "system", "content": prompt}],
            CheckResult,
            model=self._model,
        )
        by_index = {review.index: review for review in result.reviews}
        expected = set(range(len(sentences)))
        if set(by_index) != expected:
            raise GenerationError(
                f"checker returned indexes {sorted(by_index)}, expected {sorted(expected)}"
            )
        return tuple(
            Review(ok=by_index[index].ok, corrected_polish=by_index[index].corrected_polish)
            for index in range(len(sentences))
        )


def _clean(sentence: Sentence) -> Sentence:
    """Collapse whitespace in both halves of a pair."""
    return Sentence(
        ukrainian=" ".join(sentence.ukrainian.split()),
        polish=" ".join(sentence.polish.split()),
    )


def collect_checked(
    *,
    count: int,
    min_words: int,
    max_words: int,
    used: tuple[str, ...],
    writer: Writer,
    checker: Checker,
) -> tuple[Sentence, ...]:
    """Produce exactly ``count`` checked, unseen sentence pairs.

    A pair outside the word range, repeating a used sentence, or rejected by the checker
    without a correction is dropped; the next round asks the writer for replacements.

    Raises:
        GenerationError: if the models cannot fill the set within :data:`MAX_ROUNDS`.
    """
    accepted: list[Sentence] = []
    # Normalised key -> the sentence as written, so the writer prompt stays readable.
    seen: dict[str, str] = {normalize(item): item for item in used}
    last_problem = ""

    for _ in range(MAX_ROUNDS):
        need = count - len(accepted)
        if need <= 0:
            break
        candidates: list[Sentence] = []
        for proposal in writer.write(count=need, used=tuple(sorted(seen.values()))):
            sentence = _clean(proposal)
            if not sentence.ukrainian or not sentence.polish:
                continue
            if not min_words <= word_count(sentence.ukrainian) <= max_words:
                last_problem = (
                    f"outside the {min_words}-{max_words} word range: {sentence.ukrainian!r}"
                )
                continue
            key = normalize(sentence.ukrainian)
            if key in seen:
                continue
            seen[key] = sentence.ukrainian
            candidates.append(sentence)

        if not candidates:
            continue

        reviews = checker.check(tuple(candidates))
        if len(reviews) != len(candidates):
            raise GenerationError(
                f"checker reviewed {len(reviews)} pairs but {len(candidates)} were sent"
            )
        for sentence, review in zip(candidates, reviews, strict=True):
            if review.ok:
                accepted.append(sentence)
            elif review.corrected_polish and review.corrected_polish.strip():
                accepted.append(
                    Sentence(sentence.ukrainian, " ".join(review.corrected_polish.split()))
                )
            else:
                last_problem = f"checker rejected: {sentence.ukrainian!r}"
            if len(accepted) == count:
                break

    if len(accepted) < count:
        detail = f" Last problem: {last_problem}." if last_problem else ""
        raise GenerationError(
            f"Could not produce {count} checked sentence pairs after {MAX_ROUNDS} rounds.{detail}"
        )
    return tuple(accepted[:count])
