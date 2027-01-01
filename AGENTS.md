# AGENTS.md

Telegram coach bot for Polish. Python 3.12 (overrides the workspace 3.13 default). LLM
backend: Ollama Cloud.

## Read order

Linear issue first (team **Lag**, project **P-LAG-3**), then this file, then `CONTEXT.md`,
then the doc the issue names. One issue per session; its "Done when" is the spec. Plan
before editing: name the files and the reason.

## Commands

```bash
make setup                                    # venv + requirements.lock + hooks
make check                                    # ruff + mypy + offline tests: THE gate
make test                                     # offline tests only, for quick loops
make live                                     # needs OLLAMA_API_KEY + network
make upgrade                                  # refresh the lock, reinstall, then make check
.venv/bin/python scripts/run_bot.py --check   # validate config + token
```

`make check` must pass before every commit. Never commit with `--no-verify`: a committed
pre-commit hook (`.githooks/pre-commit`) runs `make check`, and `make setup` installs it
via `git config core.hooksPath .githooks`.
Commits: conventional style (`feat(scope): ...`, `fix:`, `docs:`, `chore:`), one concern
per commit. Branch `main`, remote on GitHub.

## Module map (target)

```
babciobot/
  core/       config, db (connect, schema), clock, logging   no Telegram, no LLM
  llm/        LLM client + async wrapper, llm_calls log
  images/     ImageProvider protocol + gemini.py
  speech/     Transcriber protocol + superwhisper.py, mlx_whisper.py
  materials/  training material + coaching talk: dataclasses + repository
  delivery/   send text / photo / spoiler / Work button
  coach/      persona, context builder, reply()
  modes/      base.py (Mode protocol + registry) + one subpackage per mode
  bot/        long-polling app; handlers parse and route to coach/
  cli/        run_mode.py
prompts/      coach.md, flashcards_generate.md, ...
```

**Dependency rule, one direction.** Layers, top to bottom; a module may import only
layers below it, never above or sideways unless listed:

| Layer | May import |
|---|---|
| `bot`, `cli` | `modes`, `coach`, and everything below |
| `modes` | `coach`, `materials`, `delivery`, `llm`, `images`, `speech`, `core` |
| `coach` | `materials`, `llm`, `core` |
| `materials`, `delivery`, `llm`, `images`, `speech` | `core` only |
| `core` | nothing in the package |

`tests/unit/test_layers.py` enforces it.

**Exists today (2026-12-12):** `babciobot/` has `bot/`, `db/`, `llm/`, `materials/`,
`coach/`, `modes/` (flashcards, picture, heartbeat, template), `cli/`, `images/`,
`delivery/`, `speech/` (Superwhisper transcriber, speech numbers, Gemini hint; ADR 0004),
plus `config.py`, `golden.py`, `healthcheck.py`, `logmask.py` and `streaks.py` at package
root. `core/` does not exist yet: `config.py` and `db/` play its part and import nothing
above them.
The bot's dead-man ping lives in `bot/healthcheck.py` (LAG-1216): a repeating task pings
healthchecks.io while polling works, and `run-mode` pings its mode's check on exit codes.
`scripts/benchmark/` is the model benchmark (golden set + telc rubric);
`scripts/correct.py` holds the production correction prompt that the benchmark imports;
`scripts/rating_sheet_merge.py` merges Alex's filled telc rating sheet into the six
synthetic writing samples (LAG-1199, agreement mode needs human scores);
`scripts/spike/voice_smoke.py` re-checks the Superwhisper `Mowa` mode
(`docs/superwhisper-mowa-mode.md`); `scripts/spike/correction_smoke.py` sends one Polish
correction through each shortlisted model and records its latency (LAG-256).
`prompts/` holds the coach persona and the mode prompts.
Built learner commands: `/start` (also `/start f` for free chat), `/status`, `/zglos`,
`/dalej`, `/koniec`, `/pomoc`, and the hidden `/zart` easter egg (formerly `/chuj`; not in
`/pomoc` or the Telegram command menu). The four visible commands (`/dalej`, `/zglos`,
`/koniec`, `/pomoc`) are registered as the Telegram command menu at startup
(`bot/commands.py`); `/chuj` (`/zart`) stays hidden from it.
Ask on return with two buttons is built (LAG-1436): a plain DM with no open talk and a
previous material talk keeps the message in the `config` table (`db/pending.py`) until
the learner taps a button.

## Style

- New or changed files under ~250 lines, functions under ~40; split before growing.
  Existing big files (`scripts/benchmark/*`, `tests/unit/test_benchmark.py`) are not split
  unless the issue asks.
- Frozen dataclasses for domain data - no dicts across module boundaries. Pydantic only
  at the JSON edge: LLM responses and file formats (`llm/schemas.py`, `golden.py`,
  `scripts/benchmark/schemas.py`). Type hints and a one-line docstring on every new
  function.
- `pathlib.Path`, `argparse`, `--dry-run` on anything that posts or writes. Output:
  scripts and mode runs use timestamped `print()`; the long-running bot uses `logging`
  (`bot/logging_setup.py`).
- One Python package (folder under `babciobot/`) per change unless the issue says otherwise.
- New prompts are files in `prompts/` (create the folder with the first one), never
  strings in code. Existing benchmark prompts in `scripts/benchmark/prompts.py` stay
  until an issue moves them.

## Modes

Each mode is a folder: `mode.py` with `name`, `build(ctx) -> MaterialDraft` (pure, no
sending), `on_reply(talk, material, text) -> str | None` and `coach_brief(material) -> str`;
a `[modes.<name>]` config section; a `tests/unit/modes/test_<name>.py` with fake clients.
Mode runs start from an outside scheduler (ADR 0001). `cli/run_mode.py` does the side
effects the same way for every mode: load config → exit 0 if disabled → `build` → store
(gets `material_id`) → `delivery.post` (the Work button needs the id) → mark posted → exit
code.

Each group post carries a Work button (Заряджай); tapping it opens or reopens the talk for
that material, history included (ADR 0003). A material posted as a series (flashcards, one
message per sentence) carries one button, on its last message. A learner has at most one
open talk: the button
on another material closes the current one. The talk is sticky - plain DMs go to it, a new
group post does not move it - and it closes lazily after `[coach] talk_idle_minutes` (60)
with no messages: the bot notices on her next message, never on a timer. A plain DM with no
open talk asks on return when a previous material talk exists, otherwise it starts a free
chat. Learner commands in the DM go to the bot first: `/dalej` and `/zglos` are forwarded to
the mode, `/koniec` closes the talk, `/pomoc` lists them; `/zart` is a hidden easter egg
with its own LLM job.

Replies in a coaching talk (ADR 0002): every LLM answer goes through `coach.reply()`; modes
never call the LLM in a talk. A DM is handled in this order: bot commands → the mode's
`on_reply` (only while a material talk is open) → `coach.reply()`. `on_reply` returns an
answer for what needs no LLM; `None` defers to the coach. `coach_brief(material)` tells the
coach how the material and its answer key are shown; learner data (coach language, exam
date, streak) stays in `coach/`. Context for a material talk is the persona plus
`coach_brief(material)` plus that talk's turns; free chat has no material.

LLM, ImageProvider, Transcriber, Telegram sender and Clock sit behind `Protocol`s, each
with a fake. Fakes live in `tests/unit/conftest.py` today; move them to `tests/fakes.py`
when a second test folder needs them. Unit tests never hit the network.

## Privacy

Git holds no personal data. Fake learners everywhere in code, tests and docs: **Ania** and
**Piotr**. Real names, chat ids, dates, places and keys live only in `config.toml` and
`.env` (both gitignored). The repo sits in a synced vault, so every committed file is public.

## Traps

- `LLMClient` is sync: call it with `asyncio.to_thread` from handlers.
- Mode scripts use a plain `Bot`; only `bot/` runs the long-polling `Application`. One
  SQLite file in WAL mode, keep writes short.
- Spoilers: HTML parse mode, `<tg-spoiler>`. Work button URL: see `CONTEXT.md`.
- Schema change: bump `SCHEMA_VERSION` **and** add a frozen step in `db/migrations.py`; the
  live DB holds learner data and is never recreated. `tests/unit/test_schema_drift.py`
  fails when `schema.py` and the migrations disagree. Re-run the benchmark when the
  coach prompt or model changes: the golden set is the drift check.
