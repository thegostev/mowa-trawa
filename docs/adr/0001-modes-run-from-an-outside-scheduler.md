# 0001 - Modes run from an outside scheduler, not from the bot

Date: 2026-12-10. Amended: 2026-12-26 (LAG-1220). Status: accepted.

Amendment (LAG-1220): the outside scheduler is launchd calendar jobs rendered from
`config.toml`, so run times live in git. Modes still never schedule themselves; only the
mechanism that starts them changed.

## Context

Each learning mode (flashcards, picture description, presentation, teach) delivers
training material at set times. The first design had the bot schedule its own work
with python-telegram-bot's JobQueue: anchor jobs per learner, catch-up after a
restart, and a sweep for missed slots. That meant the always-on bot process owned
time, state for missed runs, and a restart story.

The bot runs on an always-on Mac where launchd can start a process at a given calendar
time.

## Decision

Every mode has one entry point, e.g. `python -m babciobot.modes.flashcards`, run
through the one-line `bin/run-mode` wrapper. launchd starts it at the times declared in
`config.toml`: `schedule = "daily HH:MM"` or `"weekly <mon..sun> HH:MM"` under
`[modes.<name>]`, overridable per group (LAG-1430). `scripts/render_mode_plists.py`
renders one calendar plist per enabled, scheduled mode and group; a human installs the
plists under `~/Library/LaunchAgents` (`docs/scheduling-modes.md`). One run makes and
delivers one training material, then exits. Exit 0 means success; anything else is a
failure that is logged and, where possible, posted to the group.

The long-running bot process only answers learners. It never decides when to send, and
modes never schedule themselves.

## Consequences

- Run times live in `config.toml`; rendered plists are installed outside the repo.
  Changing a time means editing config, re-rendering and reloading the job — no bot
  restart.
- A mode can be run by hand from a terminal, with `--dry-run`, which makes testing
  simple.
- No catch-up logic: a run missed while the Mac was asleep is simply missed.
  Accepted - the Mac runs 24/7 and a missed daily item is cheap.
- Mode scripts and the bot share one SQLite file, so writes must be short and
  WAL mode stays on.
- The docs show the rendered command and the install/verify steps for each mode.

## Alternatives considered

- JobQueue inside the bot: one process, but the bot owns time and restart recovery.
- GUI automation macros (the original 2026-12-10 choice): schedules were not in git,
  needed the logged-in GUI session, and were awkward to review. Replaced by the
  amendment.
- Rex CLI (`rex send` into a terminal session): works, but adds a running session
  as a moving part. launchd starts `bin/run-mode` directly.
