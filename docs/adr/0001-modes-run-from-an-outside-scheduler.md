# 0001 - Modes run from an outside scheduler, not from the bot

Date: 2026-12-10. Status: accepted. Proposed amendment: LAG-1220 keeps the outside
scheduler but moves it from Apple Shortcuts to launchd calendar jobs rendered from
`config.toml`, so schedules live in git.

## Context

Each learning mode (flashcards, picture description, presentation, teach) delivers
training material at set times. The first design had the bot schedule its own work
with python-telegram-bot's JobQueue: anchor jobs per learner, catch-up after a
restart, and a sweep for missed slots. That meant the always-on bot process owned
time, state for missed runs, and a restart story.

The bot runs on an always-on Mac where Apple Shortcuts can already run a shell
command at a given time.

## Decision

Every mode has one entry point, e.g. `python -m babciobot.modes.flashcards`, run
through a one-line wrapper. Apple Shortcuts ("Run Shell Script") starts it at the
chosen times. One run makes and delivers one training material, then exits. Exit 0
means success; anything else is a failure that is logged and, where possible,
posted to the group.

The long-running bot process only answers learners. It never decides when to send.

## Consequences

- Times live in Shortcuts, not in `config.toml`. Changing a time needs no restart.
- A mode can be run by hand from a terminal, with `--dry-run`, which makes testing
  simple.
- No catch-up logic: a run missed while the Mac was asleep is simply missed.
  Accepted - the Mac runs 24/7 and a missed daily item is cheap.
- Mode scripts and the bot share one SQLite file, so writes must be short and
  WAL mode stays on.
- Scheduling is outside the repo, so the README must show the exact Shortcut line
  for each mode.

## Alternatives considered

- JobQueue inside the bot: one process, but the bot owns time and restart recovery.
- launchd timers: robust, but plist editing is slower to change than a Shortcut.
- Rex CLI (`rex send` into a terminal session): works, but adds a running session
  as a moving part. Plain "Run Shell Script" is simpler and more stable.
