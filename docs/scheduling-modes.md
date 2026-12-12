# Scheduling a mode with Apple Shortcuts

Modes run from outside the bot (ADR 0001). One Shortcut per mode, one automation per
schedule. The script is the stable command: it finds the repo, activates the venv and
`exec`s the runner, whose exit code is the Shortcut's result (0 = ran or disabled,
1 = failure).

## Before you start

- `.venv` exists (`make setup` once).
- `config.toml` has the group, e.g. `[groups.ania-piotr] chat_id = ...`, and the mode's
  `[modes.<name>]` table is enabled.
- The Gemini key is in the macOS Keychain item `gemini-api-key`. Mode runs resolve it
  there automatically (env/.env first, Keychain second), so no `export` is needed.
- The bot service is running if you expect DMs/Work buttons to work
  (`launchctl kickstart -k gui/$(id -u)/com.babciobot.bot`).

## 1. Create the Shortcut

1. Open **Shortcuts** on the Mac mini.
2. **+** (new shortcut). Name it, e.g. `Mowa - picture`.
3. Add the action **Run Shell Script**.
   - Shell: `/bin/zsh`
   - Pass input: **nothing** (or "as arguments" with no input; either works)
   - Script:

     ```bash
     "<repo>/bin/run-mode" picture --group ania-piotr
     ```

     `<repo>` is the absolute path of the clone the launchd bot runs from on the Mac mini
     (after LAG-1215: the deploy clone outside the vault, not the vault copy).
     Quote the path if it contains spaces. The wrapper needs no `cd` and no venv
     activation.
4. Close the editor. Run it once with the ▶ button to test.

## 2. Create the schedule

1. Shortcuts → **Automation** tab → **+**.
2. **Time of Day** → choose the time and **Repeat daily** (or weekdays only).
3. **Run Shortcut** → pick the shortcut from step 1.
4. Turn **Ask Before Running** off, so it runs unattended.
5. Save.

## Picture mode

- Mode name: `picture`
- Script: `".../bin/run-mode" picture --group ania-piotr`
- Suggested cadence: once a day, at a time the group will see it (e.g. 18:00).
- One run = one picture from `[modes.picture] source` + three telc questions + Work
  button. `source = "generated"` writes the scene prompt (LLM) and draws the picture —
  Gemini charges roughly $0.04 per picture, logged as `llm_calls` job `image`;
  `source = "folder"` posts a stored picture from `pictures/`, no LLM, no cost.
- No dedupe by default (off live 2026-12-12): every run posts. To make a second trigger
  inside a window (a manual test plus the automation) exit 0 without posting, set
  `min_minutes_between_runs = <minutes>` in `[modes.picture]`.
- `--dry-run` prints the scene prompt and questions without buying an image; the guard
  never blocks a dry run.

## Flashcards (three-sentence) mode

- Mode name: `flashcards`
- Script: `".../bin/run-mode" flashcards --group ania-piotr`
- Suggested cadence: once a day, at a different time (e.g. 08:00). One run = one
  material with three sentences, posted one message per sentence; the Work button is on
  the last message.
- Knobs: `[modes.flashcards] count`, `min_words`, `max_words`, plus the two model ids
  (writer and checker must differ). `--dry-run` shows the sentences and spends nothing.
- `min_minutes_between_runs = 60` in `[modes.flashcards]` prevents a duplicate run from
  posting a second set of sentences inside the window.

## Verify

```bash
bin/run-mode picture --group ania-piotr --dry-run
bin/run-mode flashcards --group ania-piotr --dry-run
tail -f logs/run-mode.log       # every run writes timestamped lines here (LAG-1222)
```

A failed run exits 1 and posts one short failure line to the group, so a broken schedule
is visible. A mode switched off in config exits 0 and does nothing, so a Shortcut can
stay installed while muted.

## Heartbeat

- Mode name: `heartbeat`. Script: `"<repo>/bin/run-mode" heartbeat --group ania-piotr`
- Cadence: once a week (e.g. Monday 09:00). Posts the number of materials in the last 7
  days and the time of the last one (UTC). Stores no material, no Work button.

## Next: launchd instead of Shortcuts (LAG-1220)

Shortcuts schedules are not in git and need the logged-in GUI session. LAG-1220 moves
the schedule into `config.toml` and renders one launchd calendar job per mode. Until it
lands, use the steps above.

## If Shortcuts automations are unreliable

Add a LaunchAgent with `StartCalendarInterval` that runs the same `bin/run-mode` command
(absolute path, `WorkingDirectory` = the repo, PATH must include `/opt/homebrew/bin` for
ffmpeg). The bot's own plist is the pattern: `docs/launchd-service.md`.
