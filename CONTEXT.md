# CONTEXT.md - glossary

Plain definitions of the words this repo uses. Code, tests and prompts use these words,
and only these. Fake learners in every example: Ania and Piotr.

## People and chats

**Learner** - one person the coach teaches. Stored in `learners`, keyed by slug. Two rows
today: `ania`, `piotr`.

**Group** - a shared Telegram chat where training material is posted and streaks live.
There can be many groups; each has its own **group settings** on top of defaults. Every
training material belongs to one group. Today one group runs (Ania + Piotr). Ordinary
chatter does not reach the bot (privacy mode).

**Group settings** - which training plugins a group gets, with their params. Defaults apply
where a group sets nothing. `[groups.<slug>]` in `config.toml` carries the group's chat id
and per-plugin overrides over `[modes.<name>]`; the slug is the key stored on every
training material, and `bin/run-mode <mode> --group <slug>` picks it. Set by the human;
run times live in the same file (`schedule` under `[modes.<name>]` or a group override)
and the scheduler reads them.

**Catalog** - (future) the group's chosen set of training plugins and day parts, picked by
the user with buttons, like filling a cart. Reconfigurable. Not built; see the PRD.

**DM** - a private chat between one learner and the bot. Where coaching talk happens.

**Streak** - per learner, the count of days in a row with at least one finished item: a
learner's own turn in a coaching talk about a material (a drill, or any talk turn on it).
Stored one row per finished day in `streak_days` (`streaks.py`); shown in the weekly
heartbeat (LAG-1209).

## Core objects

**Training material** (`material`) - the content a mode produces for one run: a set of
flashcards, a picture plus scene prompt, a presentation topic. Has an id. Never a
conversation.

**Material draft** (`MaterialDraft`) - what a mode's `build` returns before storage: the
mode name, the text and the answer key. Stored, it becomes a training material with an id.

**Coaching talk** (`talk`) - the private conversation about one training material, or a
free chat when it has no material. Replaces the old word "session". A talk has turns. Each
group post has a Work button; tapping it opens a talk about that material with no questions
asked. A learner has at most one open talk: the Work button on another material closes the
current one and opens a talk for the new material. A talk is sticky - plain DMs go to it,
and a new group post does not move it. It closes lazily after `talk_idle_minutes` of
silence: nothing happens at the mark, the bot sees the talk is stale on her next message
and closes it then, and never sends on its own. Tapping the Work button on an old
material again reopens that talk with its full history. There is no "latest material"
fallback.

**Free chat** - a coaching talk with no material (`material_id` NULL). A plain DM with no
open talk and no previous material talk opens or reopens the learner's free chat; `/start f`
opens or reopens it directly. The coach answers with the persona and that talk's turns; the
idle and reopen rules are the same as for any talk, and it records no streak day.

**Ask on return** - a plain DM with no open talk, when a previous material talk exists,
gets two buttons: "Продовжити: <material>" (reopen the latest talk) and "Поговорити з
тренером" (free chat). Her message is kept in the `config` table and answered in the
chosen path once she taps. With no previous material talk, the DM goes straight to free
chat.

**Mode** / **Training plugin** - same thing: "training plugin" is the product word, "mode"
is the code word. A learning activity with its own script, config section and folder under
`babciobot/modes/`. Every mode gives `build` (make a material), `on_reply` (answer without
the LLM) and `coach_brief` (how the coach shows its material and answer key). Shipped:
flashcards, picture (describe a generated or stored scene; voice or text answers), heartbeat, and
`template` (a stand-in for new modes). Next: presentation (oral 2, LAG-1178), then
discussion (oral 3). Teach mode is parked (not in PRD 0001).

**Mode run** - one execution of a mode script, started by the outside scheduler. Produces
one training material, posts it, exits. Exception: heartbeat makes no training material.

**Answer key** - what the learner should have said, stored with the training material so
the coach can compare. For picture mode it is the scene prompt itself, or, with the folder
source, the picture's same-name `.txt` description.

**Picture source** - where picture mode gets its picture: `generated` (LLM scene prompt
plus image provider) or `folder` (a stored picture from `pictures/`). One config toggle,
`[modes.picture] source`. A stored picture is used once per group: the material's
elements carry `picture:<file name>`, so the materials table is the used-list.

**Three-sentence flashcards** - one training material with three short sentences, 2-6
words each, shown in Ukrainian; the Polish translation of each is spoiler-hidden. Each
sentence is posted as its own message, so one tap reveals only that answer. The learner
says the Polish out loud, then taps to reveal. Polish written by the LLM, checked
by a second model, never repeated. Has a Work button on the last message: tapping it opens
a talk where the coach answers doubts ("was I right?", "why this form?"). Replaces the old
"flashcard" (Polish shown first).

**Flagged set** - learner reports that the bot's Polish was wrong, sent with `/zglos` and a
free-text reason (an **error report**). Not tied to a message; keeps the open talk id when
there is one. Stored locally in `error_reports`, kept apart as bad examples
for future training. The mirror of the golden set. Learner errors never go here.

**Drill** - what the learner produces for the material (the answer), sent as text or a
voice note. Usually in the DM. A drill arrives as a turn, but most turns are not drills
(questions, chatter).

**Turn** - one learner message plus the coach's reply inside a coaching talk. The unit of
conversation, whatever its content.

## Coaching

**Coach** - the persona that replies in coaching talk. Speaks Ukrainian by default, teaches
Polish, improves what the learner wrote instead of replacing it. Every LLM answer in a talk
goes through `coach.reply()`; modes never call the LLM in a talk. Material data (through
`coach_brief`) and learner data (coach language, exam date, streak) meet only in `coach/`.

**Task format** - one way telc tests the learner: listening, reading, language elements,
writing e-mail, oral 1 picture, oral 2 presentation, oral 3 discussion. Every training
plugin targets one task format (or feeds the language criteria of all of them).

**Voice answer** - a drill sent as a Telegram voice note, at most 3 minutes
(`[speech] max_seconds`). The main input of the product. Pipeline (ADR 0004): ffmpeg to
WAV, transcript and word timestamps from Superwhisper's `Mowa` mode (Scribe, Polish, AI
off), speech numbers in code, pronunciation hint from Gemini, all handed to the coach.

**Speech numbers** - words per minute, pauses over 1 s and filler count, computed from the
word timestamps of a voice answer. Facts, not model opinion.

**Pronunciation hint** - a note on how a voice answer sounds, from Gemini audio input
(`pronunciation` LLM job). Shown as a hint in its own message, never as a score. If it
fails, the feedback goes out without it.

**B2 line** - in the coach's improved version of an answer, one extra line saying the same
idea at B2. Tasks stay at B1.

**Coach language** - the language the coach speaks to a learner. A per-learner setting.

**LLM job** - one named kind of LLM call (`correction`, flashcard generation, ...), with
its own prompt and response schema. Logged in `llm_calls`.

**Correction** - a fix to one Polish sentence, returned by the `correction` LLM job.

**Learner command** - (built: `/zglos`, `/zart`, `/dalej`, `/koniec`, `/pomoc`) a short
Polish slash command, DM only, Latin letters only (Telegram
does not allow `ł`, `ś`): `/dalej` next item, `/zglos <reason>` report that the bot's Polish was wrong (any
time, in a talk or not; goes to the flagged set), `/koniec`
close the open talk now, `/pomoc` list the commands. `/zart` (formerly `/chuj`) is a hidden
easter egg - one modern Polish street-slang joke plus its Ukrainian translation; not in
`/pomoc`, not in Telegram's `/` menu, its own LLM job. The Telegram command menu is
registered at startup with the four visible commands (`/dalej`, `/zglos`, `/koniec`,
`/pomoc`); `/chuj` (`/zart`) stays hidden from it.

**Talk idle time** - `[coach] talk_idle_minutes` in `config.toml`, minutes of silence after
which a talk is closed (60 today). The close is lazy; see "Coaching talk".

**Golden set** - a committed set of verified Polish corrections, with controls that must be
left untouched. The drift check for any prompt or model change.

**telc rubric** - the official telc B1 writing criteria, stored in
`scripts/benchmark/data/`.

**Benchmark** - the harness that scores models against the golden set and the telc rubric.

## Delivery and scheduling

**Delivery** - the module that sends text, photos, spoilers and Work buttons to
Telegram. One-shot `Bot`, no polling.

**Work button** - inline button labelled Заряджай, a deep link
`https://t.me/<bot_username>?start=m<material_id>` that opens or reopens the coaching talk
for one material.

**Scheduler** - whatever starts mode scripts: launchd calendar jobs on the always-on Mac
mini, rendered from `config.toml` by `scripts/render_mode_plists.py` and installed as
LaunchAgents in `~/Library/LaunchAgents` (ADR 0001, LAG-1220; `docs/scheduling-modes.md`).
Always outside the bot.

**Heartbeat** - a weekly mode run that posts liveness to the group: materials posted in
the last 7 days, the time of the last one, and each learner's streak. Stores no material.

## Storage

**`config.toml`** - the human's file. Real names, chat ids, times, model ids, mode
settings. Gitignored, copied from `config.example.toml`.

**`.env`** - secrets only: bot token, Ollama key. Gemini key stays in the macOS Keychain
(`gemini-api-key`). Healthchecks.io ping URLs (LAG-1216) are here too: anyone holding one
can silence the dead-man alert, so they are secrets like the rest.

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
- **"anchor time"** - a per-learner daily slot from the JobQueue design. Dropped with
  LAG-1168: modes run from the outside scheduler and config carries no anchor times.
- **"Discuss button"** - the first label of the Work button. Use Work button (Заряджай).
