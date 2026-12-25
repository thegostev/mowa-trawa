# Scheduling a mode with launchd

Modes run from outside the bot (ADR 0001). The run times live in `config.toml`: one
launchd calendar job per enabled, scheduled mode and group runs `bin/run-mode`, whose
exit code is the run's result (0 = ran or disabled, 1 = failure). The wrapper finds the
repo from its own location, activates `.venv` and `exec`s the Python runner, so launchd
needs no `cd` and no shell profile.

## Before you start

- `.venv` exists (`make setup` once).
- `config.toml` has the group, e.g. `[groups.ania-piotr] chat_id = ...`.
- The Gemini key is in the macOS Keychain item `gemini-api-key`. Mode runs resolve it
  there automatically (env/.env first, Keychain second), so no `export` is needed.
- The bot service is running if you expect DMs/Work buttons to work
  (`launchctl kickstart -k gui/$(id -u)/com.babciobot.bot`).

## 1. Set the schedule in config.toml

A mode gets a job when its table is enabled and has a `schedule`. Two forms, 24-hour
local time of the Mac:

```toml
[modes.flashcards]
enabled = true
schedule = "daily 07:30"          # every day at 07:30

[modes.heartbeat]
enabled = true
schedule = "weekly sun 19:00"     # one weekday (mon..sun), once a week
```

A group may override the time or `enabled` in `[groups.<slug>.modes.<name>]`; anything
not set there falls back to `[modes.<name>]`. A malformed value fails config load with
an error naming the key. Disabled modes and modes without a `schedule` are skipped.

## 2. Render and install the jobs

`scripts/render_mode_plists.py` turns the config into one plist per job, with
`StartCalendarInterval` (Hour, Minute, and Weekday for weekly), no `KeepAlive` and no
`RunAtLoad`: a job fires at its calendar time only. Labels are
`com.babciobot.<mode>.<group>`; a legacy single-group config without `[groups]` uses
`com.babciobot.<mode>` with group `main`. Each job runs
`<repo>/bin/run-mode <mode> --group <slug>` from the repo root with `/opt/homebrew/bin`
on PATH (ffmpeg).

```bash
make schedule-plists          # print the plists; installs nothing
make schedule-install-help    # print the install commands for config.toml; runs none
```

One-time install on the Mac (a human step):

```bash
mkdir -p logs ~/Library/LaunchAgents
.venv/bin/python scripts/render_mode_plists.py --config config.toml \
  --output-dir ~/Library/LaunchAgents          # --dry-run lists the files, writes nothing
plutil -lint ~/Library/LaunchAgents/com.babciobot.flashcards.ania-piotr.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.babciobot.flashcards.ania-piotr.plist
```

Repeat `plutil -lint` and `launchctl bootstrap` for each label printed by
`make schedule-install-help`. These are LaunchAgents in the `gui` domain, so the Mac
must auto-login the user for them to load after a reboot (same as the bot service; see
`docs/launchd-service.md`).

## Change a time, mute or remove a job

`launchctl kickstart` alone keeps the old plist. After editing `config.toml`, render
again and reload the job:

```bash
.venv/bin/python scripts/render_mode_plists.py --config config.toml --output-dir ~/Library/LaunchAgents
launchctl bootout gui/$(id -u)/com.babciobot.flashcards.ania-piotr 2>/dev/null || true
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.babciobot.flashcards.ania-piotr.plist
```

A bootstrap right after bootout can fail with "5: Input/output error" — re-run the
bootstrap. A mode made `enabled = false` or left without `schedule` is not rendered: its
stale plist stays in `~/Library/LaunchAgents`, so bootout its label and delete the file.
A mode switched off in config also exits 0 and does nothing if it is started later, so
muting never turns into an error.

## Verify

```bash
bin/run-mode picture --group ania-piotr --dry-run
bin/run-mode flashcards --group ania-piotr --dry-run
tail -f logs/run-mode.log       # every run writes timestamped lines here (LAG-1222)
launchctl print gui/$(id -u)/com.babciobot.flashcards.ania-piotr   # state, last exit code
```

`bin/run-mode <mode> --group <slug> --dry-run` builds and previews the material without
storing or sending it.

## How a failure shows up

- A failed run exits 1, logs `mode=<mode> FAILED: ...` with the traceback to
  `logs/run-mode.log`, and tries to post one short failure line (`mode <mode> failed:
  ...`) to the group, so a broken schedule is visible.
- launchd's `logs/<label>.out.log` and `logs/<label>.err.log` catch what happened before
  the run-mode logger was configured, plus startup errors such as a missing `.venv`
  (the wrapper writes to stderr and exits 1). They are not rotated; read
  `logs/run-mode.log` first, then these.
- A config or plist launch failure shows in `launchctl print gui/$(id -u)/<label>`
  (last exit code) and `logs/<label>.err.log`.
- `make service-status` covers the bot job only; mode jobs have their own labels.

## Picture mode

- Mode name: `picture`; set `[modes.picture] schedule = "daily 18:00"` (or a time the
  group will see it).
- One run = one picture from `[modes.picture] source` + three telc questions + Work
  button. `source = "generated"` writes the scene prompt (LLM) and draws the picture —
  Gemini charges roughly $0.04 per picture, logged as `llm_calls` job `image`;
  `source = "folder"` posts a stored picture from `pictures/`, no LLM, no cost.
- No dedupe by default (off live 2026-12-12): every run posts. To make a second trigger
  inside a window (a manual test plus the calendar job) exit 0 without posting, set
  `min_minutes_between_runs = <minutes>` in `[modes.picture]`.
- `--dry-run` prints the scene prompt and questions without buying an image; the guard
  never blocks a dry run.

## Flashcards (three-sentence) mode

- Mode name: `flashcards`; set `[modes.flashcards] schedule = "daily 07:30"`.
- One run = one material with three sentences, posted one message per sentence; the
  Work button is on the last message.
- Knobs: `[modes.flashcards] count`, `min_words`, `max_words`, plus the two model ids
  (writer and checker must differ). `--dry-run` shows the sentences and spends nothing.
- `min_minutes_between_runs = 60` in `[modes.flashcards]` prevents a duplicate run from
  posting a second set of sentences inside the window.

## Heartbeat

- Mode name: `heartbeat`; set `[modes.heartbeat] schedule = "weekly sun 19:00"` (once a
  week).
- Posts the number of materials in the last 7 days, the time of the last one (UTC) and
  each learner's streak. Stores no material, no Work button.
