# mowa-trawa

A Telegram coach bot for learning Polish, with an LLM backend (Ollama Cloud).

The bot posts training material to a shared group chat. Learners then talk it
through with the coach in private chats. Learning modes (flashcards, picture
description, presentation practice, teach mode) are switched on in config and
started by small entry-point scripts that an outside scheduler runs.

Built so far: LLM client with a call log, config skeleton, long-polling Telegram app
with echo + `/status`, SQLite core schema, training-material and coaching-talk storage,
three-sentence flashcards with spoilers and a second-model check, `/zglos` error reports,
a verified golden set of Polish corrections, and a model benchmark harness.

## Config and privacy

`config.example.toml` is the committed template with fake values. Copy it to
`config.toml` (gitignored) and put real learner names, chat ids and dates there.
Secrets (bot token, API keys) live in a `.env` file outside the repo. Nothing
personal goes into git. The SQLite database also lives outside the repo and vault
(`~/Projects/babciobot/data/` by default): WAL files change on every write, and a
notes sync can corrupt them.

## Repo layout

```
babciobot/
├── config.example.toml    # template; copy to config.toml (gitignored). Every changeable number lives here — see the knob table below
├── .env.example           # names of the secrets; the real .env lives outside the repo
├── babciobot/
│   ├── config.py          # TOML -> typed frozen dataclasses; secret resolution
│   ├── cli/               # one-shot entry points: run_mode.py is the mode runner
│   ├── modes/             # Mode contract + registry + one folder per mode (ADR 0001)
│   ├── bot/               # Telegram layer (FYR-183)
│   │   ├── app.py         # build the Application, run long-polling
│   │   ├── handlers.py    # /start, /status, echo — thin async callbacks over pure logic
│   │   ├── status.py      # the /status report, built as data so it is testable offline
│   │   └── logging_setup.py  # rotating log files for an unattended service
│   ├── db/                # the SQLite core schema, pedagogy-agnostic (FYR-182)
│   ├── materials/         # training material + coaching talk: dataclasses and repository
│   └── llm/               # LLM client, llm_calls log, per-job schemas (FYR-187)
├── scripts/
│   ├── run_bot.py         # run the bot (one command; launchd calls this — LAG-261)
│   ├── correct.py         # Polish correction smoke test (FYR-187)
│   └── benchmark/         # model benchmark: correction + telc grading (FYR-194)
│       └── data/          # committed telc rubric, prompts, model list, provenance
├── packaging/launchd/     # plist template for the long-running bot (LAG-261)
├── bin/
│   └── run-mode           # one-line mode wrapper; Apple Shortcuts calls this (ADR 0001)
├── data/
│   └── golden/            # the verified golden set (FYR-193) — committed source data
│                          # (the live DB is outside the vault; benchmark I/O also lands here)
├── logs/                  # rotating bot logs (gitignored)
├── docs/                  # core-schema.md, llm-calls-schema.md, launchd-service.md
└── tests/unit/            # offline tests: no network, no token, Telegram mocked
```

## Setup

```bash
# Homebrew python@3.13 is currently broken; use 3.12.
/opt/homebrew/bin/python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# secrets stay outside the repo/vault (chmod 600). See .env.example.
cp .env.example ~/Projects/babciobot/.env   # then edit in OLLAMA_API_KEY + TELEGRAM_BOT_TOKEN
chmod 600 ~/Projects/babciobot/.env
```

## Run the bot

```bash
.venv/bin/python scripts/run_bot.py --check   # validate config + token, print /status, exit
.venv/bin/python scripts/run_bot.py           # long-polling, until Ctrl-C
```

Then, in Telegram: `/status` in any chat the bot can see, or any text in a DM (it echoes).

**Transport:** long-polling (`getUpdates`). No public IP, no webhook, no inbound port on
the Mac — that is a deliberate choice, not a stopgap.

## Run a mode (Apple Shortcuts — ADR 0001)

A mode is one learning activity (template and three-sentence flashcards today; picture
and presentation later). Each run is one command: it reads `config.toml`, makes one
training material, delivers it, and exits. **The bot never schedules anything itself**;
Apple Shortcuts does, through its "Run Shell Script" action. See
`docs/adr/0001-modes-run-from-an-outside-scheduler.md`.

In the Shortcut, add **Run Shell Script**, set Shell to `/bin/bash`, and paste one line:

```bash
# absolute path to this clone's bin/run-mode (the wrapper finds the repo itself)
"/Users/harald/Documents/Obsidian/Utvikling/1 - Code/MowaTrawa/mowa-trawa/bin/run-mode" template
```

The wrapper finds the repo from its own path and activates `.venv`, so the line works from
any working directory and needs no running bot. The line is exact for the layout above;
replace `$HOME/Projects/babciobot` if the checkout lives elsewhere. A non-zero exit makes
Shortcuts mark the run as failed.

Run it by hand the same way:

```bash
bin/run-mode template              # one real run; exit 0 = success, non-zero = failure
bin/run-mode template --dry-run    # build and print; stores and sends nothing
bin/run-mode template --config /path/to/config.toml
bin/run-mode flashcards            # 3 Ukrainian sentences, Polish under spoilers
bin/run-mode flashcards --dry-run  # still calls both models, prints the checked pairs
bin/run-mode flashcards --group ania-piotr  # one [groups.<slug>] when several exist
bin/run-mode heartbeat             # weekly liveness post; stores no material
```

With exactly one group in `config.toml`, `--group` may be left out. Every material stores
the group's slug; delivery posts to that group's chat id. A config without `[groups.<slug>]`
still runs: it resolves to one legacy `main` group built from `[chats] group`.

For the heartbeat (LAG-370), add a second Shortcut with the same line but `heartbeat`,
scheduled once a week (e.g. Monday 09:00). It posts a short status line to the group with
the number of materials posted in the last 7 days and the last post time (both in UTC), so
a silent bot is noticed within days. It stores no material and has no Work button.

Exit codes are the contract: **0** for a successful run *and* for a mode with
`enabled = false` in `[modes.<name>]` (it logs `disabled` and does nothing), **1** for any
failure. Failures are written to the rotating log (`logs/babciobot.log`) and, where
delivery is available, a short error line is posted to the group. `--dry-run` still runs
`build`, so a real mode may make its LLM calls, but it never stores, posts, or marks a
material.

The template mode (`babciobot/modes/template/`) is a working stand-in: it builds one
text material and prints it instead of sending, because the delivery module is a later
issue. Replace its folder with a real mode; the runner and the Shortcut line do not change.

### Capturing the three chat ids (blocked on FYR-180 / T-03)

`config.toml` ships `[chats]` with `0` placeholders, not invented numbers. While every id
is `0` the bot runs in **bootstrap mode**: it answers in any chat, and both `/start` and
`/status` print the id of the chat they were called in. So:

1. Start the bot, add it to the group, and have both learners `/start` it in a DM.
2. Run `/status` in the group, in Ania's DM, and in Piotr's DM.
3. Paste the three ids into `config.toml` under `[chats]` (group ids are negative).
4. Restart. The allowlist is now live — any other chat is logged and ignored, never answered.

Asking for a chat id in code before it is set raises a `ConfigError` that says exactly this,
rather than sending a message to chat `0`.

### Privacy mode is ON — and that shapes the behaviour

The bot was created with `can_read_all_group_messages: false` (T-03). In the shared group
Telegram delivers only commands, @mentions of the bot, and replies to the bot's own
messages; ordinary chatter between Ania and Piotr never reaches it. That is the intended
topology: **drills happen in DMs, the group is for commands and announcements.**

Consequences you should not be surprised by:

- In a DM the bot echoes everything.
- In the group the bot answers only when addressed (`@babciobot ...`, or a reply to it) and
  the reply points back to the DM. Silence in the group is correct, not a bug.
- The "was I addressed?" check is re-done in code, so if privacy mode is ever switched off
  in BotFather the bot still does not turn into a group parrot.

## `/status` — the "is it alive" probe

Reports, in one message: uptime and start time; every configured chat id plus the id of the
chat you asked from (and a loud line if none are configured yet); whether the SQLite
database is reachable and how many tables it has; the model ids currently in use; the log
file path.

`/zglos <reason>` in a DM stores a report that the bot's Polish was wrong in the
`error_reports` table (the flagged set), with the open talk and material when there is one.
It works any time, in a talk or not, and makes no LLM call.

## Running as a launchd service (LAG-261)

The long-running bot is kept alive by a launchd **LaunchAgent**: it starts at login (and
at boot when the Mac auto-logs in), restarts after a crash, and logs to files. Mode runs
are **not** scheduled here — Apple Shortcuts starts them (ADR 0001). Full procedure,
logs and troubleshooting: `docs/launchd-service.md`.

One-time install (Alex; stop any hand-run bot first — Telegram allows only one poller per
token):

```bash
mkdir -p logs ~/Library/LaunchAgents
make service-plist > ~/Library/LaunchAgents/com.babciobot.bot.plist
plutil -lint ~/Library/LaunchAgents/com.babciobot.bot.plist   # "...: OK"
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.babciobot.bot.plist
make service-status
```

Update and restart (edit → restart → verify):

```bash
cd ~/Projects/babciobot                                   # 1. go to the repo
git pull && .venv/bin/pip install -e ".[dev]"             # 2. get the code (skip pip if no dep change)
$EDITOR config.toml && .venv/bin/python -m pytest tests/unit -q   # 3. edit knobs, prove nothing broke
launchctl kickstart -k gui/$(id -u)/com.babciobot.bot     # 4. kill + restart the service
tail -f logs/babciobot.log                                # 5. watch startup, then /status in Telegram
```

`/status` reports uptime and start time, so a reset uptime is the proof the restart
happened. Crash restarts come from `KeepAlive` plus a 30 s `ThrottleInterval`. Logs:
`logs/babciobot.log` (rotating) plus launchd's `logs/launchd.{out,err}.log`.

## Training material and coaching talk

A mode run produces one **training material**: a flashcards set, a picture plus scene
prompt, or a presentation topic, with an answer key the coach can compare against. The
material is posted to the group; a learner opens a **coaching talk** about it from the
Work button and the conversation continues in a private chat. The talk records who,
about what, when it started, and when it was last active. Storage lives in
`babciobot/materials/`; the tables it writes are in `docs/core-schema.md`.

There is no daily slot inside the bot: mode scripts are started by an outside scheduler
(ADR 0001), so config carries no anchor times.

## Benchmark — picking the correction and grading models (FYR-194)

`scripts/benchmark/` runs every shortlisted model over both jobs: correcting the
`data/golden/` sentences (FYR-193, including the controls that must be left untouched)
and grading writing scripts against the telc rubric. The rubric text, the writing
prompts, the criterion I lookup and the model list are committed under
`scripts/benchmark/data/` with `PROVENANCE.md` — grounding the grader in the published
rubric rather than model memory is the whole point, so those files are source, not
runtime, and the `.gitignore` is anchored to the repo root to keep them tracked. Usage:
`scripts/benchmark/README.md`.

## Test

```bash
.venv/bin/python -m pytest tests/unit -q          # offline: no API key, no token, Telegram mocked
.venv/bin/python -m pytest tests -m live -v       # live: needs OLLAMA_API_KEY + network
```

## Config knobs (changeable in ~30s, all in `config.toml`)

| Knob | Section | What it does |
| --- | --- | --- |
| `base_url` | `[llm]` | The OpenAI-compatible endpoint (escape hatch). |
| `timeout_seconds` | `[llm]` | Per-call timeout. |
| `max_retries` | `[llm]` | Retries for transport + JSON-validation failures. |
| `retry_backoff_seconds` | `[llm]` | Sleep between retries. |
| `env_path` | `[secrets]` | Where `OLLAMA_API_KEY` and `TELEGRAM_BOT_TOKEN` are loaded from. |
| `db_path` | `[storage]` | The SQLite database location. Defaults outside the vault (`~/Projects/babciobot/data/`). |
| `correction` / `grading` | `[models]` | Per-job model choice. |
| `flashcards_generate` / `flashcards_check` | `[models]` | Writer and second checker for flashcards; must be different models. |
| `count` / `min_words` / `max_words` | `[modes.flashcards]` | Sentences per material and the Ukrainian word range. |
| `writer_model` / `checker_model` | `[modes.flashcards]` | Optional per-mode override of the two model ids. |
| `token_env_var` | `[telegram]` | Name of the env/`.env` key holding the bot token. |
| `bot_username` | `[telegram]` | Used to detect @mentions in the group. |
| `poll_interval_seconds` / `poll_timeout_seconds` | `[telegram]` | Long-polling cadence. |
| `drop_pending_updates` | `[telegram]` | Discard the backlog on restart (no replayed drills). |
| `group` / `ania` / `piotr` | `[chats]` | The three chat ids. `0` = not captured yet. |
| `display_name` | `[learners.*]` | How the bot addresses each learner. |
| `dir` / `level` / `max_bytes` / `backup_count` | `[logs]` | Rotating log files. |
| `enabled` | `[modes.<name>]` | Switch one mode on/off. `false` = run exits 0 and does nothing. |

There are deliberately **no word-count knobs for the telc writing task**: TELC publishes no
word count for the writing task (T-11), so the state exam's 30-35 / 165-175 numbers are gone
rather than carried over wrong. The flashcards range above is a content knob, not a
writing-task one.

## Repo + secrets layout

- **Code**: `~/Projects/babciobot/` (GitHub-linked, outside the synced notes folder).
- **Secrets**: `~/Projects/babciobot/.env` (chmod 600, gitignored, never in the vault).
- **Logs**: `logs/babciobot.log`, rotating (gitignored).

> Still to come: the mode runner and learning modes (ADR 0001). The launchd service that
> starts the bot on boot and restarts it on crash (LAG-261) is documented in
> `docs/launchd-service.md`.
