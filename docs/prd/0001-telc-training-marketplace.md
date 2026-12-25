# PRD 0001 - The group is a marketplace of telc training plugins

Date: 2026-12-11. Status: accepted. Kind: product decision (ADR-style).
State 2026-12-12: flashcards, picture, heartbeat, voice answers, Work button + coaching
talk and `/zglos` are live; presentation waits for the LAG-1178 grilling.
Changed 2026-12-11: MVP order follows the `telc-areas.md` ranking - presentation (rank 1)
replaces picture (rank 3) in the MVP; picture moves to next.

## Context

The bot started as "a Polish coach with config-switchable modes" for two learners and one
group. The vision has grown, but not by much: the goal is still to pass the telc exam
(Język polski B1·B2 Szkoła), and the bot is still a Telegram coach. What changed is the
shape of the product:

- Learners (Ania, Piotr) each have a **DM** with the coach: free chat, or a talk about one
  material picked from a group (ADR 0003, unchanged).
- A **group** is a shelf of training materials. There can be many groups, each with its
  own settings on top of defaults.
- Every **training plugin** (code word: mode) trains one telc **task format** - the exact
  way telc tests you (a picture talk, a presentation, a discussion, an e-mail), not a
  generic skill.

## Decision

1. **Goal.** Every plugin exists to raise the learner's telc result. Target B1; the coach
   always shows one **B2 line** as the next step up.
2. **Train the task format, not the skill.** Each plugin names the task format it targets
   (see `telc-areas.md`). Generic language plugins (flashcards) are allowed when they feed
   the oral or writing language criteria.
3. **Small and easy.** One item takes 2-10 minutes, on a phone, with one hand.
4. **Voice first.** The voice answer (max 3 min) is the main input: it trains speaking, the
   only hard gate of the exam, and it lets the learner skip hard written grammar. Text is
   accepted too. Pipeline: ADR 0004 (accepted 2026-12-11: Superwhisper `Mowa` mode).
5. **Group = shelf.** A group gets one catalog of plugins; all members see the same posts.
   A different mix means a different group. Each post has a Work button that opens a DM
   talk for that material.
6. **Plugins are executables.** One plugin = one Python entry point (`bin/run-mode <mode>
   --group <slug>`). Times live in `config.toml`; launchd calendar jobs on the Mac start
   them, per ADR 0001.
7. **Model for N groups, run 1.** Materials carry a group key now; one group runs today.
8. **Bad Polish is the top risk.** Learners report it with `/zglos <reason>` in the DM;
   reports go to `error_reports` (the flagged set), kept apart as bad examples.

## MVP

| Plugin | Task format | What the learner does |
| --- | --- | --- |
| Three-sentence flashcards | Language criteria (oral IV/V, elements) | Reads 3 Ukrainian sentences (2-6 words), says the Polish out loud, taps the spoiler to check. Work button for doubts. |
| Presentation | Oral 2 | Gets 2 topics, picks 1, prepares, answers by voice (max 3 min, or text) in the DM; the coach asks 2 examiner follow-ups, then gives feedback, speech numbers and a pronunciation hint. Details: LAG-1178 grilling. |
| Heartbeat | - | Weekly liveness + streak post. |

Group settings in `config.toml` (`[groups.<slug>]`), set by the human. Next: Picture
(oral 1) and Discussion (oral 3), then the rest of `docs/plugins/idea-bank.md`.

Why presentation before picture: it is rank 1 (20 task points, fully preparable), it needs
no image generation, and the exam date leaves room for two oral plugins at most. The
`/zglos` error report ships with the MVP from day 1.

## Later (not in the MVP)

- **Catalog with buttons.** At start, and any time after, the user builds the group's
  catalog like a shopping cart: pick plugins, pick day parts (first / second part of the
  day). Replaces hand-set group settings.
- **Scale.** Many groups, outside users, scheduler inside a hosted service instead of
  launchd on one Mac. A separate decision when it comes.
- Plugin `level` (b1/b2) per group.
- Audio-native feedback on pace and pronunciation beyond hints.

## Non-goals

- Per-learner catalogs inside one group.
- Third parties publishing plugins.
- Pronunciation scores.

## Consequences

- Glossary: Group is no longer a singleton; new terms Task format, Voice answer, Speech
  numbers, Pronunciation hint, B2 line, Flagged set; flashcards are now three-sentence
  flashcards (Ukrainian shown, Polish hidden).
- Schema: `materials` gains a group key; new `error_reports` table.
- `/zglos` changes meaning: a free-text report, usable any time, not tied to a message.
- Every new plugin idea is judged first by "which task format, how many points".

## Alternatives considered

- Skill-based plugins (generic reading, generic grammar): rejected - telc points come from
  task formats, and the oral gate is format-specific.
- Per-learner subscriptions inside one group: rejected - the shared group turns into noise.
- Text-first input: rejected - speaking is the gate, and voice is cheap to add with the
  existing transcription work.
