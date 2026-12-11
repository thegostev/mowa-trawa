# 0002 - The coach owns every LLM answer

Date: 2026-12-11. Status: accepted.

## Context

A learner's DM reaches both the mode that made the open material and the coach persona.
Someone has to own the LLM call: the coach, the mode, or both in turn. The modes differ:
flashcards has answers that need no model ("next card", "flag this card"), while picture
mode and presentation practice need the model to compare the learner's text with the
answer key.

Four options were on the table:

- A - the coach calls the LLM, and the mode's hint is pasted into the coach prompt.
- B - the mode answers first; the coach answers when the mode returns `None`.
- C - only the coach answers.
- D - B and C together.

## Decision

Take D. Every LLM answer goes through `coach.reply()`, and modes never call the LLM in a
talk. The mode keeps `on_reply(talk, material, text) -> str | None` for answers that need
no model; `None` defers to the coach. The mode gains `coach_brief(material) -> str`, which
says how its material and answer key are shown to the coach. Material only - learner data
(coach language, exam date, streak) stays in `coach/`.

Order for a DM: bot commands → the mode's `on_reply` (only while a material talk is open) →
`coach.reply()`.

## Consequences

- One owner means one place for the persona, the coach language and the `llm_calls` log.
- The coach can do picture mode's job because `coach_brief` hands it the answer key; no
  mode-specific prompt logic leaks into `coach/`.
- The `Mode` protocol grows by one method and `on_reply` gains a `material` argument.
- A mode that wants the model writes a brief instead of a call; `/zglos` and `/dalej` stay
  instant and free.
- Free chat (a talk with no material) is just the coach path: persona plus turns.

## Alternatives considered

- A alone: the coach still owns the call, but each mode's needs become an ad-hoc hint in
  one shared prompt, and the prompt grows with every mode.
- B alone: a mode with no answer returns `None`, so every ordinary question still takes a
  detour through the mode first, and the mode must know how to say "not mine".
- C alone: flashcards loses the no-LLM path for "next item" and "flag this card", and
  picture mode cannot compare against its answer key.
