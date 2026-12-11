"""Tests for babciobot.coach.reply — one LLM answer per turn, persona plus the turn's context.

The context is the coach persona, the material's brief (through ``coach_brief``) and that
talk's recent turns. Nothing from other materials or learners (LAG-1170).
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

from babciobot.coach.reply import build_messages, reply
from babciobot.db.messages import Turn
from babciobot.llm import LLMClient
from babciobot.llm.logging import LlmCallsLog


class FakeClient:
    """Records each ``complete`` call and returns a fixed reply."""

    def __init__(self, answer: str = "Dobrze! Spróbuj tak: Idę do sklepu.") -> None:
        self.answer = answer
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def complete(self, job: str, messages: list[dict[str, str]]) -> str:
        self.calls.append((job, messages))
        return self.answer


TURNS = (
    Turn(role="user", text="Ja idę do sklep."),
    Turn(role="assistant", text="Prawie dobrze. Idę do sklepu."),
)


def test_build_messages_puts_persona_then_brief_then_turns_then_the_message():
    messages = build_messages(
        persona="PERSONA",
        brief="MATERIAL BRIEF",
        turns=TURNS,
        text="A jak powiedzieć 'sklep'?",
    )

    assert messages == [
        {"role": "system", "content": "PERSONA"},
        {"role": "system", "content": "MATERIAL BRIEF"},
        {"role": "user", "content": "Ja idę do sklep."},
        {"role": "assistant", "content": "Prawie dobrze. Idę do sklepu."},
        {"role": "user", "content": "A jak powiedzieć 'sklep'?"},
    ]


def test_build_messages_without_a_material_has_no_brief_message():
    """Free chat is persona plus turns; the free-chat issue reuses this path."""
    messages = build_messages(persona="PERSONA", brief=None, turns=(), text="Cześć")

    assert [message["role"] for message in messages] == ["system", "user"]


def test_reply_sends_the_composed_context_through_the_coach_job():
    client = FakeClient()

    answer = reply(
        client,
        coach_language="uk",
        brief="MATERIAL BRIEF",
        turns=TURNS,
        text="Dlaczego 'do sklepu'?",
    )

    assert answer == client.answer
    job, messages = client.calls[0]
    assert job == "coach"
    assert messages[0]["role"] == "system" and "Ukrainian" in messages[0]["content"]
    assert messages[1] == {"role": "system", "content": "MATERIAL BRIEF"}
    assert messages[-1] == {"role": "user", "content": "Dlaczego 'do sklepu'?"}


def test_reply_adds_the_exam_countdown_only_when_a_date_is_configured():
    with_exam = FakeClient()
    reply(
        with_exam,
        coach_language="uk",
        exam_days=12,
        turns=(),
        text="Ile dni?",
    )
    assert any("12 days" in message["content"] for message in with_exam.calls[0][1])

    without_exam = FakeClient()
    reply(without_exam, coach_language="uk", exam_days=None, turns=(), text="Cześć")
    assert not any(
        message["content"].startswith("The learner's telc B1 exam")
        for message in without_exam.calls[0][1]
    )


def test_every_reply_is_written_to_the_llm_calls_log(tmp_config: Any, tmp_path) -> None:
    """The done-when: every call is logged in llm_calls, success and failure alike."""
    log = LlmCallsLog(tmp_path / "llm.db")

    class _Completions:
        def create(self, model: str, messages: list[dict[str, str]]) -> Any:
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Odpowiedź."))],
                usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2, total_tokens=5),
            )

    client = LLMClient(
        dataclasses.replace(tmp_config, models={"default": "fake-model"}),
        client=SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
        log=log,
    )
    try:
        reply(client, coach_language="uk", turns=(), text="Cześć")
    finally:
        client.close()

    with LlmCallsLog(tmp_path / "llm.db") as reopened:
        rows = reopened.recent(limit=1)
    assert len(rows) == 1
    assert rows[0]["job"] == "coach"
    assert rows[0]["status"] == "ok"
