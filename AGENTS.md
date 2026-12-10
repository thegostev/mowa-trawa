# AGENTS.md

Telegram coach bot for Polish. Python 3.12 (overrides the workspace 3.13 default). LLM
backend: Ollama Cloud.

## Read order

Linear issue first (team **Lag**, project **P-LAG-3**), then this file, then `CONTEXT.md`,
then the doc the issue names. One issue per session; its "Done when" is the spec. Plan
before editing: name the files and the reason.

## Commands

```bash
make setup                                    # venv + pip install -e ".[dev]"
make check                                    # ruff + mypy + offline tests: THE gate
make test                                     # offline tests only, for quick loops
make live                                     # needs OLLAMA_API_KEY + network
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
  delivery/   send text / photo / spoiler / Discuss button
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

**Exists today:** `babciobot/` has `bot/`, `db/`, `llm/`, `materials/`, `coach/`,
`modes/`, `cli/`, `images/`, plus `config.py`
and `golden.py` at package root. `scripts/benchmark/` is the model benchmark (golden set
+ telc rubric), `scripts/correct.py` a one-off correction CLI. `core/`, `delivery/` and
`speech/` do not exist yet; `prompts/` holds the coach persona (LAG-1172).
`materials/` is the repository for training material and coaching talk; it replaced the
retired `session/` package, which LAG-1168 removed.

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

Each mode is a folder: `mode.py` with `name`, `build(ctx) -> MaterialDraft` (pure, no sending)
and `on_reply(talk, text) -> str | None`; a `[modes.<name>]` config section; a
`tests/unit/modes/test_<name>.py` with fake clients. Mode runs start from an outside
scheduler (ADR 0001). `cli/run_mode.py` does the side effects the same way for every mode:
load config → exit 0 if disabled → `build` → store (gets `material_id`) → `delivery.post`
(the Discuss button needs the id) → mark posted → exit code.

Replies in a coaching talk: `bot/` routes the learner's message to `coach.reply()`.
Open question (LAG-1180): how `coach.reply()` and the mode's `on_reply` split the work
(who answers when `on_reply` returns `None`). Settle it before building `coach/`.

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
- Spoilers: HTML parse mode, `<tg-spoiler>`. Discuss button URL: see `CONTEXT.md`.
- Schema change: bump `SCHEMA_VERSION`; data is disposable. Re-run the benchmark when the
  coach prompt or model changes: the golden set is the drift check.
