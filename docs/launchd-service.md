# launchd service — keep the bot alive (LAG-261)

The long-running Telegram bot (`scripts/run_bot.py`) runs under launchd on the Mac
mini: it starts when the job is loaded, restarts after a crash, and writes logs to
`logs/`. This page covers that process only. **Mode runs are not scheduled here** —
they have their own launchd calendar jobs rendered from `config.toml`
(`docs/scheduling-modes.md`, ADR 0001).

Files:

- `packaging/launchd/com.babciobot.bot.plist.template` — the plist, with
  `__REPO_ROOT__` where launchd needs absolute paths (it expands neither `~` nor
  environment variables).
- `scripts/render_launchd_plist.py` — substitutes this checkout's absolute paths and
  prints the plist. Print-only unless `--output` is given; `--dry-run` supports the
  write path.
- `make service-plist`, `make service-status`, `make service-install-help`,
  `make service-restart-help` — print or inspect, never install or start.

The plist holds no secrets. The bot token and API keys are resolved at run time from the
file named by `[secrets] env_path` in `config.toml` (the `.env` file), exactly as they
are when the bot is run by hand.

## One-time install — Alex only

Stop any bot started by hand first: **Telegram allows one long-poller per token**, so a
manual copy and the service would fight over `getUpdates`. Then:

```bash
cd "/path/to/mowa-trawa"                       # the real checkout, absolute path
mkdir -p logs ~/Library/LaunchAgents

# If an earlier install exists, unload it first (ignore "no such process"):
launchctl bootout gui/$(id -u)/com.babciobot.bot 2>/dev/null || true

make service-plist > ~/Library/LaunchAgents/com.babciobot.bot.plist
plutil -lint ~/Library/LaunchAgents/com.babciobot.bot.plist   # must print "...: OK"
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.babciobot.bot.plist
# A bootstrap seconds after bootout can fail with "5: Input/output error" —
# the job was unloaded too recently. Re-run the same bootstrap; it then loads.

make service-status                            # launchd's view: state, pid, last exit
tail -n 30 logs/bot.log                        # "starting @babciobot — long-polling ..."
```

`make service-install-help` prints these commands without running them.

### First start: macOS privacy prompt for `~/Documents`

The checkout lives under `~/Documents`, which macOS protects. The first time launchd starts
the bot, macOS may hold the process at a "python wants to access files in your Documents
folder" prompt: `make service-status` says `running`, but nothing reaches any log and
`/status` is silent. Click **Allow** on the Mac mini's screen. If no prompt shows, add the
real interpreter (`realpath .venv/bin/python`) under System Settings → Privacy & Security →
Full Disk Access, then `launchctl kickstart -k gui/$(id -u)/com.babciobot.bot`.

## Rotate the bot token

After `/revoke` in BotFather (or any time the token may have leaked):

```bash
bin/set-secret TELEGRAM_BOT_TOKEN       # paste the new token; input hidden, one line kept
.venv/bin/python scripts/run_bot.py --check   # asks Telegram: must say "Telegram accepts"
launchctl kickstart -k gui/$(id -u)/com.babciobot.bot
```

Do not hand-edit `.env` to add a second `TELEGRAM_BOT_TOKEN=` line: the loader keeps the
**first** one, so the old token silently wins. A rejected token makes the service exit 3
with `Telegram rejected the bot token` in `logs/launchd.err.log`, and launchd retries every
30 s until the token is fixed. Log files mask every bot token as `<bot id>:<first 4>…`.

## Update / restart (edit → restart → verify)

```bash
cd "/path/to/mowa-trawa"
git pull
.venv/bin/pip install -e ".[dev]"                                    # only if deps changed
launchctl kickstart -k gui/$(id -u)/com.babciobot.bot                # kill + immediate restart
make service-status                                                  # new pid, state = running
tail -f logs/bot.log                                                 # startup lines, no traceback
```

Then send `/status` in the Telegram group. It reports uptime and start time; after a real
restart both reset, which is the end-to-end proof the procedure worked.

To prove a config edit reaches the bot, change a value that startup logs: set
`[telegram] poll_timeout_seconds = 60` in `config.toml`, `kickstart -k`, and look for
`timeout=60s` in the next `starting @...` line. Revert afterwards.

## Logs

| File | Owner | Rotation |
| --- | --- | --- |
| `logs/bot.log` | the bot (`bot/logging_setup.py`) | 1 MB × 5, from `[logs]` |
| `logs/run-mode.log` | a mode run (`cli/run_mode.py`) | 1 MB × 5, from `[logs]` |
| `logs/launchd.out.log` | launchd | none — early stdout only |
| `logs/launchd.err.log` | launchd | none — WARNING and tracebacks (LAG-1222) |

One log file per process type (LAG-1222): the bot writes `bot.log`, a mode run writes
`run-mode.log` — two processes writing one rotating file can lose lines at rotation. The
rotating file is the one to read for normal operation. The launchd files catch what
happened before logging was configured and the Python traceback after a crash; stderr
(carried by the non-TTY launchd.err.log) holds WARNING and up, never the INFO copy of the
file log. They are
not rotated; truncate them by hand if they grow (`: > logs/launchd.out.log`). launchd's
own view of the job:

```bash
log show --predicate 'eventMessage CONTAINS "com.babciobot.bot"' --last 10m
```

## Daily DB backup (LAG-1221)

`scripts/backup_db.py` copies the live DB (`[storage] db_path`) with SQLite's online backup
API, checks the copy with `PRAGMA integrity_check`, and keeps the newest 14 files in
`~/Projects/babciobot/backups/`. The `com.babciobot.backup` job runs it daily at 04:10.

One-time install (Alex):

```bash
make backup                       # one backup now; check the printed path
make backup-plist > ~/Library/LaunchAgents/com.babciobot.backup.plist
plutil -lint ~/Library/LaunchAgents/com.babciobot.backup.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.babciobot.backup.plist
launchctl kickstart gui/$(id -u)/com.babciobot.backup   # test run; see logs/backup.out.log
```

Off-machine copy: add `--offsite-dir <path>` (Time Machine disk or a cloud folder, never the
Obsidian vault) to the plist's `ProgramArguments` and re-bootstrap.

Restore:

1. `launchctl bootout gui/$(id -u)/com.babciobot.bot` (stop the bot).
2. `cp ~/Projects/babciobot/backups/<file>.db ~/Projects/babciobot/babciobot.db` and
   delete the old `babciobot.db-wal` and `babciobot.db-shm` next to it. That is the
   default `[storage] db_path`; if your `config.toml` sets another path, use it
   (`docs/storage-db.md`).
3. `launchctl bootstrap ...` the bot again, then `/status` in the group.

## Boot and crash behaviour

- App Nap (LAG-1223): the job runs under `/usr/bin/caffeinate -i` with
  `ProcessType=Interactive`, so a locked screen does not freeze the bot (the transcriber
  froze this way, LAG-694). A plist change needs `bootout` + `bootstrap`; `kickstart` alone
  keeps the old plist. Test: lock the screen for an hour, DM the bot, expect an answer in 30 s.

- `RunAtLoad` starts the job when it is bootstrapped and whenever the user logs in.
- The plist is a **LaunchAgent** in the `gui` domain, so "comes back after a reboot"
  means the Mac must auto-login the user; on the login screen (or a FileVault unlock
  screen) no agent runs. Enable automatic login on the Mac mini, or log in after the
  reboot. A boot-time LaunchDaemon would need `UserName` and `/Library/LaunchDaemons`
  and is deliberately out of scope here.
- `KeepAlive` = `{SuccessfulExit: false}` plus `ThrottleInterval` 30: a crash (non-zero
  exit) restarts after at most 30 seconds; a clean exit stays stopped.
- To stop it on purpose, unload the job — `launchctl stop` alone would let KeepAlive
  restart it: `launchctl bootout gui/$(id -u)/com.babciobot.bot`.

## Verified statically, still to test live

Offline (CI, this repo): the template parses, the rendered plist passes `plutil -lint`,
the `ProgramArguments` point at `.venv/bin/python scripts/run_bot.py --config
config.toml`, and the log paths sit under `logs/` (see
`tests/unit/test_launchd_plist.py`).

## Host setup, checked on the Mac mini (LAG-1223)

Read on `Haralds-Mac-mini` (macOS 26.5.2) on 2026-12-12. `pmset -g custom`, AC Power:

```
 Sleep On Power Button 1
 autorestartatconnect 0
 standby              0
 ttyskeepawake        1
 powernap             1
 womp                 1
 displaysleep         0
 networkoversleep     0
 sleep                0
 tcpkeepalive         1
 autorestart          1
 disksleep            10
```

| Setting | Value then | Wanted | State |
| --- | --- | --- | --- |
| never sleep | `sleep 0` | `0` | ✅ already right |
| start after power loss | `autorestart 1` | `1` | ✅ already right |
| macOS updates: download | `SoftwareUpdate AutomaticDownload = 1` | on | ✅ |
| macOS updates: install | `SoftwareUpdate AutomaticallyInstallMacOSUpdates = 1` | off | ❌ **installs macOS updates by itself** — change: `sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate AutomaticallyInstallMacOSUpdates -bool false`, install by hand outside learner hours |
| auto-login | `AutoLoginUser` not in `/Library/Preferences/com.apple.loginwindow.plist` | user logged in | ❌ set in System Settings → Users & Groups → Login Options (GUI + password, Alex) |
| Superwhisper starts at login | `com.alex.transcriber` LaunchAgent loaded and running | starts | ✅ LaunchAgent — starts with the login |

Only Alex can test these, once, on the Mac mini:

1. `bootstrap` → `make service-status` shows `state = running`, and `/status` answers in
   the group with a fresh uptime.
2. `kickstart -k` → pid changes, `/status` uptime resets, no traceback in the logs.
3. Reboot the Mac → the bot answers `/status` again without anyone starting it.
4. Crash it (`kill -9 <pid>`) → launchd restarts it within ~30 s. Plain `kill` is **not**
   a crash test: SIGTERM makes python-telegram-bot stop cleanly, `run_bot.py` exits 0,
   and `SuccessfulExit: false` keeps a clean exit stopped.
