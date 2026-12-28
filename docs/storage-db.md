# Where the database lives (LAG-1453, LAG-1454)

The live SQLite database lives **outside** the repository and the synced vault:

```
~/Projects/babciobot/babciobot.db
```

next to `.env`, in the same folder as the daily backups (`~/Projects/babciobot/backups/`).
The path is the `[storage] db_path` setting in `config.toml`; the default in
`babciobot/config.py` is the same, so a new config works without an explicit line.

## Why it moved out of the vault

The repository sits in an Obsidian vault that is synced to other machines. SQLite in WAL
mode writes `babciobot.db-wal` and `babciobot.db-shm` next to the database on every
transaction. A notes sync can copy, merge or replace those files while the bot is
writing, which corrupts the database. So the DB now sits in `~/Projects/babciobot/`, and
the config loader refuses a `[storage] db_path` inside a synced folder (Obsidian or
iCloud markers) with an error naming the fix.

The old location was `data/babciobot.db` inside the vault clone (the repo's `data/`
folder, gitignored). Only one process may write the DB: the bot and every mode run read
`[storage] db_path` from the config they were started with.

## One-time move — Alex only, on the Mac mini

Run these in order from the vault clone. Do not skip the dry run, and do not run the bot
or a mode while moving.

1. Stop the bot so nothing writes the old DB:

   ```bash
   launchctl bootout gui/$(id -u)/com.babciobot.bot
   make service-status                 # must show the job is no longer loaded
   ```

2. Preview the move (copies nothing, deletes nothing):

   ```bash
   .venv/bin/python scripts/move_db.py --source data/babciobot.db --dry-run
   ```

   The destination defaults to `~/Projects/babciobot/babciobot.db`, and the script
   refuses a synced destination or an existing file.

3. Do the move. `scripts/move_db.py` copies with SQLite's online backup API (rows still
   in `-wal` are included), checks `PRAGMA integrity_check` and per-table row counts,
   then deletes the old `.db`, `-wal` and `-shm`:

   ```bash
   .venv/bin/python scripts/move_db.py --source data/babciobot.db
   ```

   It prints the table and row counts it verified. If it fails, it exits 1 and leaves the
   source in place.

4. Point `[storage] db_path` at the new file in the vault clone's `config.toml`:

   ```toml
   [storage]
   db_path = "~/Projects/babciobot/babciobot.db"
   ```

   `config.example.toml` already carries this value; the deploy clone copies it.

5. Re-run the deploy-clone config so the clone's `config.toml` gets the new path too:

   ```bash
   bin/install-deploy-clone --dry-run
   bin/install-deploy-clone
   ```

   This re-runs `scripts/prepare_deploy_config.py` against `~/Services/mowa-trawa` and
   refuses any DB, log or `.env` path inside a synced folder.

6. Start the bot again:

   ```bash
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.babciobot.bot.plist
   make service-status                 # state = running, new pid
   ```

7. Check `/status` in the Telegram group: it answers with a fresh uptime, the DB is
   reported ok, and the DB path it prints is `~/Projects/babciobot/babciobot.db` (not
   the old `data/` path). A mode run (`bin/run-mode flashcards --group <slug> --dry-run`)
   also loads the config without a synced-path error.

Backups and restore now use the new path: `scripts/backup_db.py` reads `[storage]
db_path` and writes to `~/Projects/babciobot/backups/`. The restore steps are in
[`launchd-service.md`](launchd-service.md#daily-db-backup-lag-1221).
