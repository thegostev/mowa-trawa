"""One coach answer per learner turn — persona, the material's brief, and the talk.

Every LLM answer in a coaching talk comes through :func:`reply` (ADR 0002). The context is
the learner's persona, the material's ``coach_brief`` (when the talk has a material), and
that talk's recent turns. Learner data (coach language, exam countdown) is added here; no
other material or learner can leak in because the caller passes one talk's turns only.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from babciobot.coach.persona import DEFAULT_COACH_LANGUAGE, coach_system_prompt
from babciobot.db.messages import Turn

#: The ``[models]`` job every coaching reply is logged under.
COACH_JOB = "coach"


def build_messages(
    *,
    persona: str,
    brief: str | None,
    turns: Sequence[Turn],
    text: str,
) -> list[dict[str, str]]:
    """Compose the request: persona, optional material brief, the talk's turns, this one.

    Args:
        persona: The composed system prompt for the learner's coach language.
        brief: The mode's ``coach_brief`` text, or None for a talk with no material.
        turns: The talk's earlier turns, oldest first.
        text: The learner's new message.
    """
    messages: list[dict[str, str]] = [{"role": "system", "content": persona}]
    if brief:
        messages.append({"role": "system", "content": brief})
    messages.extend({"role": turn.role, "content": turn.text} for turn in turns)
    messages.append({"role": "user", "content": text})
    return messages


def exam_note(days: int) -> str:
    """Return the one system line telling the coach how close the exam is."""
    if days < 0:
        return "The learner's telc B1 exam has already passed."
    if days == 0:
        return "The learner's telc B1 exam is today."
    return f"The learner's telc B1 exam is in {days} days."


def reply(
    client,
    *,
    coach_language: str = DEFAULT_COACH_LANGUAGE,
    exam_days: int | None = None,
    brief: str | None = None,
    turns: Sequence[Turn] = (),
    text: str,
    persona_path: Path | None = None,
) -> str:
    """Ask the coach for one answer and return it.

    Synchronous: the handler calls this through :func:`asyncio.to_thread`, so long polling
    never waits on the model.

    Args:
        client: An ``LLMClient`` (a fake in tests); it logs every attempt itself.
        coach_language: The learner's coach language code.
        exam_days: Days until the telc exam, or None when no date is configured.
        brief: The open material's ``coach_brief`` text, or None for a free chat.
        turns: The talk's earlier turns, oldest first.
        text: The learner's new message.
        persona_path: Override the committed persona prompt (tests).
    """
    persona = coach_system_prompt(coach_language, path=persona_path)
    messages = build_messages(persona=persona, brief=brief, turns=turns, text=text)
    if exam_days is not None:
        messages.insert(1, {"role": "system", "content": exam_note(exam_days)})
    return client.complete(COACH_JOB, messages)
