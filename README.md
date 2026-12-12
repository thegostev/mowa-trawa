# mowa-trawa

A Telegram coach bot that trains two learners for the telc Polish exam (Język polski
B1·B2 Szkoła). LLM backend: Ollama Cloud. Images and the pronunciation hint: Gemini.
Voice transcription: Superwhisper.

Product shape (PRD 0001, `docs/prd/0001-telc-training-marketplace.md`):

- A **group** is a shelf of training materials. Each **training plugin** (code word:
  mode) trains one telc **task format** (`docs/prd/telc-areas.md`). Every post has a
  **Work button** (Заряджай) that opens a private **coaching talk** about it.
- **Voice first.** Learners answer by Telegram voice note (max 3 min) or text. The coach
  gets the transcript, speech numbers and a pronunciation hint (ADR 0004).
- **Bad Polish is the top risk.** `/zglos <reason>` in the DM stores a report in the
  flagged set.

Words used here are defined in `CONTEXT.md`. Agent rules: `AGENTS.md`.

## What works today

| Area | State | Where |
| --- | --- | --- |
| Three-sentence flashcards (language criteria) | live | `babciobot/modes/flashcards/` |
| Picture (oral 1): generated scene + telc questions | live | `babciobot/modes/picture/` |
| Heartbeat: weekly "alive" post (materials in 7 days, last post) | live | `babciobot/modes/heartbeat/` |
| Work button opens / reopens a talk; coach replies with the material in context | live | `materials/opening.py`, `coach/`, `bot/coaching.py` |
| Voice answers: Superwhisper transcript, speech numbers, Gemini hint | live | `babciobot/speech/`, `bot/handlers.py` |
| `/zglos <reason>` into `error_reports` | live | `db/error_reports.py` |
| Group key on every material (`[groups.<slug>]`, `--group`) | live | `config.py`, `cli/run_mode.py` |
| Presentation (oral 2) | next - LAG-1178 grilling | - |
| `/dalej`, `/koniec`, `/pomoc`, free chat, ask on return | planned - LAG-1195, LAG-1196 | - |
| Streak in the heartbeat | planned - LAG-1209 | - |
| Discussion (oral 3) | planned - LAG-1202 | - |

Roadmap and priorities: Linear project P-LAG-3 (team Lag).

## Config, secrets and data

| What | Where | In git |
| --- | --- | --- |
| Settings template (fake values) | `config.example.toml` | yes |
| Real settings: names, chat ids, models, groups | `config.toml` | no (gitignored) |
| Bot token, Ollama key | `.env` at `[secrets] env_path` (default `~/Projects/babciobot/.env`, chmod 600) | no |
| Gemini key | macOS Keychain item `gemini-api-key` (env/.env first, Keychain second) | no |
| SQLite database | `[storage] db_path` (default `~/Projects/babciobot/data/babciobot.db`) | no |
| Logs | `[logs] dir` (default `logs/`, gitignored) | no |

The DB lives outside the synced vault: WAL files change on every write and a notes sync
can corrupt them. The repo sits in a synced vault, so every committed file counts as
public: fake learners only (Ania, Piotr).

## Repo layout

```
babciobot/
  config.py      TOML -> frozen dataclasses; secret lookup (.env, Keychain)
  logmask.py     masks tokens in logs
  golden.py      golden set loader (verified Polish corrections)
  bot/           long-polling app; handlers for /start, /status, /zglos, text, voice
  coach/         persona, exam countdown, talk idle rule, coach.reply()
  materials/     training material + coaching talk: dataclasses, repository, opening
  modes/         Mode contract + registry; flashcards/, picture/, heartbeat/, template/
  delivery/      send text / photo / spoiler series / Work button to the group
  speech/        Superwhisper transcriber, ffmpeg, speech numbers, pronunciation hint
  images/        ImageProvider protocol + Gemini
  llm/           LLM client (Ollama Cloud), llm_calls log, response schemas
  db/            schema, migrations, learners, messages, error_reports
  cli/           run_mode.py (mode runner), live.py, set_secret.py
prompts/         coach and mode prompts (never strings in code)
scripts/         run_bot.py, render_launchd_plist.py, correct.py (production
                 correction prompt + CLI), benchmark/ (model benchmark), spike/voice_smoke.py
bin/             run-mode, set-secret (wrappers that find the repo and the venv)
packaging/       launchd plist template
data/            golden/ (committed), benchmark/ output, telc/
docs/            prd/, adr/, plugins/idea-bank.md, core-schema, llm-calls-schema,
                 launchd-service, scheduling-modes, superwhisper-mowa-mode
tests/unit/      offline tests: no network, no token, Telegram and LLM faked
```

Import rule (one direction, enforced by `tests/unit/test_layers.py`): see `AGENTS.md`.

## Setup

```bash
make setup                      # .venv with Python 3.12, pip install -e ".[dev]", git hooks
cp config.example.toml config.toml        # then put in real chat ids, names, models
mkdir -p ~/Projects/babciobot && cp .env.example ~/Projects/babciobot/.env
chmod 600 ~/Projects/babciobot/.env       # OLLAMA_API_KEY, TELEGRAM_BOT_TOKEN
bin/set-secret TELEGRAM_BOT_TOKEN         # safe way to add or rotate one secret
```

## Run

```bash
.venv/bin/python scripts/run_bot.py --check   # config + token + DB check, prints /status
.venv/bin/python scripts/run_bot.py           # long-polling until Ctrl-C
```

In production the bot runs as a launchd LaunchAgent on the Mac mini: start at login,
restart after a crash. Install, restart, token rotation and logs:
`docs/launchd-service.md`. Telegram allows one poller per token, so never run a hand
copy next to the service.

Transport is long-polling (`getUpdates`): no public IP, no webhook, no inbound port.

## Mode runs

Modes never schedule themselves (ADR 0001). An outside scheduler (Apple Shortcuts today)
runs one command per schedule; one run makes one material, posts it, exits.

```bash
bin/run-mode flashcards --group ania-piotr            # real run
bin/run-mode flashcards --group ania-piotr --dry-run  # builds and prints; stores and sends nothing
bin/run-mode picture --group ania-piotr
bin/run-mode heartbeat --group ania-piotr             # weekly; stores no material
```

- `--group` may be left out when `config.toml` has one group. A config without
  `[groups.<slug>]` resolves to a legacy `main` group from `[chats] group`.
- Exit codes: **0** = ran, or the mode is `enabled = false`; **1** = failure (logged and,
  where possible, a short line posted to the group).
- `min_minutes_between_runs` in `[modes.<name>]` makes a second trigger inside the window
  exit 0 without posting. `--dry-run` is never blocked.
- `--dry-run` still runs `build`, so real modes make their LLM calls (picture skips the
  paid image).

Shortcut setup per mode: `docs/scheduling-modes.md`.

## In Telegram

- **Group**: privacy mode is on, so the bot sees only commands, @mentions and replies
  to it. Posts carry the Work button. `/status@<bot>` checks it is alive.
- **DM**: tap the Work button → a talk opens on that material (ADR 0003). Text or voice
  goes to the open talk; `on_reply` of the mode first, then `coach.reply()` (ADR 0002).
  A talk closes lazily after `[coach] talk_idle_minutes` (60). With no open talk the bot
  points to the Work button (free chat is planned).
- `/status` - uptime, chat ids, DB check, models, log path.
- `/zglos <reason>` - report wrong Polish, any time; no LLM call.
- Unknown chats are ignored once `[chats]` holds real ids. With every id at `0` the bot
  runs in bootstrap mode and answers anywhere, so the ids can be read off `/status`.

## Test

```bash
make check      # ruff + mypy + offline tests: the gate before every commit
make test       # offline tests only
make live       # tests marked live: need OLLAMA_API_KEY + network
```

Model choice and drift check: `scripts/benchmark/README.md` (golden set + telc rubric).
Re-run it when the coach prompt or a model changes.

## Config knobs (`config.toml`)

| Section | Keys | What they do |
| --- | --- | --- |
| `[llm]` | `base_url`, `timeout_seconds`, `max_retries`, `retry_backoff_seconds` | OpenAI-compatible endpoint and the one retry policy |
| `[secrets]` | `env_path` | Where `.env` is read from |
| `[storage]` | `db_path` | SQLite file, outside the vault |
| `[models]` | `default`, `correction`, `grading`, `flashcards_generate`, `flashcards_check`, `picture_scene` | Model per LLM job; flashcards writer and checker must differ |
| `[telegram]` | `token_env_var`, `bot_username`, `poll_interval_seconds`, `poll_timeout_seconds`, `drop_pending_updates` | Long-polling and @mention detection |
| `[chats]` | `group`, `ania`, `piotr` | Chat ids; `0` = not captured (bootstrap mode) |
| `[learners.<slug>]` | `display_name`, `coach_language` | How the coach addresses and speaks to each learner (default `uk`) |
| `[groups.<slug>]` | `chat_id`, `[groups.<slug>.modes.<name>]` | One group and its plugin overrides over `[modes.<name>]` |
| `[coach]` | `talk_idle_minutes` | Lazy talk close |
| `[exam]` | `date` | Exam day for the coach's countdown |
| `[images]` | `provider`, `model`, `timeout_seconds` | Picture generation (Gemini) |
| `[speech]` | `backend`, `mode_key`, `restore_mode_key`, `recordings_dir`, `modes_dir`, `lock_path`, `timeout_seconds`, `lock_timeout_seconds`, `max_seconds`, `hint_enabled`, `hint_model`, `hint_timeout_seconds` | Voice pipeline (ADR 0004, `docs/superwhisper-mowa-mode.md`) |
| `[logs]` | `dir`, `level`, `max_bytes`, `backup_count` | Rotating log file |
| `[modes.<name>]` | `enabled`, `min_minutes_between_runs`, plus mode keys (`count`, `min_words`, `max_words` for flashcards) | Switch a mode on/off and tune it |

There is deliberately no word-count knob for the telc writing task: telc publishes none.

## Decisions

- ADR 0001 - modes run from an outside scheduler
- ADR 0002 - the coach owns every LLM answer in a talk
- ADR 0003 - talk routing: sticky, one open talk, lazy idle close
- ADR 0004 - voice answers: Superwhisper, speech numbers, Gemini hint
- PRD 0001 - the group is a marketplace of telc training plugins
