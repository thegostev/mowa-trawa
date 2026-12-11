"""Pydantic schemas for the flashcards LLM jobs (the only JSON edge here).

The writer asks for a set of Ukrainian/Polish pairs; the checker asks for one review per
pair. Ollama Cloud has no structured output, so :class:`babciobot.llm.client.LLMClient`
validates the model's JSON against these classes client-side.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class SentencePair(BaseModel):
    """One flashcard: a Ukrainian sentence and its Polish translation."""

    ukrainian: str = Field(description="Short Ukrainian sentence, 2-6 words, everyday teen register.")
    polish: str = Field(description="Natural, correct Polish translation of the Ukrainian sentence.")


class SentenceSet(BaseModel):
    """The writer's response: the sentence pairs for one run."""

    sentences: list[SentencePair] = Field(description="The new sentence pairs, in order.")


class SentenceReview(BaseModel):
    """The checker's verdict on one sentence pair."""

    index: int = Field(description="Zero-based index of the pair in the list that was checked.")
    ok: bool = Field(description="True when the Polish is a correct, natural translation.")
    corrected_polish: str | None = Field(
        default=None,
        description="When ok is false, the corrected natural Polish; otherwise null.",
    )


class CheckResult(BaseModel):
    """The checker's response: one review per pair, in the same order."""

    reviews: list[SentenceReview] = Field(description="One review for every pair that was checked.")
