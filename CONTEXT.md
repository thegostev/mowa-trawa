# CONTEXT.md - glossary

Plain definitions of the words this repo uses. Code, tests and prompts use these words,
and only these. Fake learners in every example: Ania and Piotr.

## People and chats

**Learner** - one person the coach teaches. Stored in `learners`, keyed by slug. Two rows
today: `ania`, `piotr`.

**Group** - the shared Telegram chat where training material is posted and streaks live.
Not a row in `learners`; a singleton. Ordinary chatter does not reach the bot (privacy mode).

**DM** - a private chat between one learner and the bot. Where coaching talk happens.

**Streak** - per learner, the count of days in a row at yellow tier or better. Two
independent streaks, shown in the group. Not stored yet.

**Anchor time** - a learner's daily wall-clock time with an explicit timezone. A config
value, not a database column.

## Core objects

**Training material** (`material`) - the content a mode produces for one run: a set of
flashcards, a picture plus scene prompt, a presentation topic. Has an id. Never a
conversation.

**Material draft** (`MaterialDraft`) - what a mode's `build` returns before storage: the
mode name, the text and the answer key. Stored, it becomes a training material with an id.

**Coaching talk** (`talk`) - the private conversation tied to one training material.
Replaces the old word "session". A talk has turns. The learner opens it with the Discuss
button; a plain DM with no Discuss goes to the latest material (LAG-1169). Open question
(LAG-1180): after Discuss on material X, a new run posts Y - does the next plain DM go to
X or Y?

**Mode** - a learning activity with its own script, config section and folder under
`babciobot/modes/`. Planned: flashcards, picture (describe a generated scene),
presentation (telc oral presentation practice), teach (explain one concept; not defined
yet), heartbeat.

**Mode run** - one execution of a mode script, started by the outside scheduler. Produces
one training material, posts it, exits. Exception: heartbeat makes no training material.

**Answer key** - what the learner should have said, stored with the training material so
the coach can compare. For picture mode it is the scene prompt itself.

**Flashcard** - Polish phrase in 2-6 words plus its Ukrainian meaning. Written by the LLM,
checked by a second model, never repeated, spoiler-hidden in Telegram until tapped.

**Drill** - what the learner produces for the material (the answer), sent as text or a
voice note. Usually in the DM. A drill arrives as a turn, but most turns are not drills
(questions, chatter).

**Turn** - one learner message plus the coach's reply inside a coaching talk. The unit of
conversation, whatever its content.

## Coaching

**Coach** - the persona that replies in coaching talk. Speaks Ukrainian by default, teaches
Polish, improves what the learner wrote instead of replacing it.

**Coach language** - the language the coach speaks to a learner. A per-learner setting.

**LLM job** - one named kind of LLM call (`correction`, flashcard generation, ...), with
its own prompt and response schema. Logged in `llm_calls`.

**Correction** - a fix to one Polish sentence, returned by the `correction` LLM job.

**Golden set** - a committed set of verified Polish corrections, with controls that must be
left untouched. The drift check for any prompt or model change.

**telc rubric** - the official telc B1 writing criteria, stored in
`scripts/benchmark/data/`.

**Benchmark** - the harness that scores models against the golden set and the telc rubric.

## Delivery and scheduling

**Delivery** - the module that sends text, photos, spoilers and Discuss buttons to
Telegram. One-shot `Bot`, no polling.

**Discuss button** - inline deep link `https://t.me/<bot_username>?start=m<material_id>`
that opens coaching talk for one material.

**Scheduler** - whatever starts mode scripts: Apple Shortcuts on the always-on Mac
(ADR 0001). Outside the bot.

**Heartbeat** - a mode run that reports liveness and the week's streak to the group.

## Storage

**`config.toml`** - the human's file. Real names, chat ids, times, model ids, mode
settings. Gitignored, copied from `config.example.toml`.

**`.env`** - secrets only: bot token, Ollama key. Gemini key stays in the macOS Keychain
(`gemini-api-key`).

**`config` table** - runtime state the bot writes itself: discovered chat ids, last update
id, last heartbeat. Never a place for tunable settings.

**`llm_calls`** - one row per LLM attempt, ok or error. How cost and drift are audited.

**`messages`** - append-only log of every message across the Telegram boundary, in and out.

## Retired words

Do not use in new code:

- **"session"** - replaced by training material and coaching talk. The `session/` package,
  `sessions` table, `docs/session-state-machine.md` and `tests/unit/test_session.py` were
  removed by LAG-1168. Do not bring them back.
- **"card loop"**, **"seam"** - old generic hooks; modes replace them.
