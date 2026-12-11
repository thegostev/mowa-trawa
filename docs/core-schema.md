# Core SQLite schema

The bot's database is created by `babciobot/db/schema.py` via `init_db(path)`. It holds
six tables and nothing else:

| Table | What it is |
| --- | --- |
| `learners` | Who the bot coaches |
| `materials` | One delivered training item per mode run |
| `talks` | One learner discussing one material in a private chat |
| `messages` | Append-only event log of Telegram traffic |
| `llm_calls` | Every LLM call attempt (folded in from FYR-187) |
| `config` | Runtime key/value state that outlives a restart |

**There are deliberately no card, deck, review, or Leitner tables.** Those encode a
pedagogy choice that belongs to a mode, not the foundation. A mode that needs extra
structure adds its own tables later, next to these, referencing `materials` and `talks` by
id.

`init_db` is idempotent — every statement is `CREATE ... IF NOT EXISTS`, so it is safe to
call on every boot. `connect(path)` is the only sanctioned way to open the file: it turns
on foreign keys (SQLite defaults them **off**, per connection, so `REFERENCES` is
decoration without it) and puts the journal in WAL mode, which suits a long-running bot
that a maintenance script may poke from another process.

The bot calls `init_db` at start-up (`babciobot/bot/app.py::init_database`) before any
read or write; `/status` reports whether the file is reachable.

All `*_at` columns store ISO8601 UTC strings (`datetime.now(timezone.utc).isoformat()`),
the convention `babciobot/llm/logging.py` established.

## Schema versioning: `PRAGMA user_version`, no migration runner

The version is stamped in `PRAGMA user_version` (currently `3` — the session table was
replaced by `materials` and `talks`) and `init_db` **refuses to open a database stamped
with a different version**: higher, because continuing would corrupt what newer code
wrote; lower, because `CREATE TABLE IF NOT EXISTS` ignores the changed definition rather
than applying it, so the file would silently keep its stale columns. An *unstamped* file
(version `0`, e.g. one `LlmCallsLog` created first) is not that case and is completed
normally. The fix for a stale file is to delete it — there is no production data behind
it.

- For this runway the database has no production data worth preserving. A destructive
  schema change is answered by deleting the file, not by writing a migration.
- Plain `CREATE TABLE IF NOT EXISTS` silently *ignores* a changed definition rather than
  applying it. `user_version` gives a cheap tripwire: bump `SCHEMA_VERSION` when you
  change the DDL, and the mismatch becomes a question ("this file is version 2, code
  wants 3") instead of a silent divergence.
- The forward guard: a stale copy of the bot (an old launchd job that did not get
  restarted) refuses to write to a database a newer version created.

When there is real history worth keeping, add `babciobot/db/migrations.py` with an ordered
list of `(from_version, sql)` steps and have `init_db` apply the ones above the stamped
version.

## `learners`

```sql
CREATE TABLE IF NOT EXISTS learners (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,          -- "ania" | "piotr"; the join key to config.toml
    display_name TEXT NOT NULL,
    telegram_user_id INTEGER UNIQUE,    -- NULL until registration (FYR-180)
    dm_chat_id INTEGER UNIQUE,          -- NULL until registration (FYR-180)
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,           -- ISO8601 UTC
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_learners_active ON learners(active);
```

Two rows: Ania and Piotr, each with a private DM chat. Identity and Telegram addressing
only. No schedule lives here: modes run from an outside scheduler (ADR 0001), and timing
is not a bot concern.

Chat ids are nullable because they are discovered at runtime when each learner first
messages the bot; **no chat id is hardcoded anywhere in this repo.** The shared group chat
is not a learner and gets no row here — it is a singleton, stored in `config` under the
key `group_chat_id`.

## `materials`

```sql
CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,                 -- "flashcards" | "picture" | "presentation" | ...
    content_json TEXT NOT NULL,         -- opaque JSON owned by the mode
    answer_key_json TEXT,               -- what the learner should have said, or NULL
    group_message_id INTEGER,           -- Telegram message id in the group
    status TEXT NOT NULL DEFAULT 'created'
        CHECK (status IN ('created', 'posted', 'failed')),
    created_at TEXT NOT NULL,           -- ISO8601 UTC
    posted_at TEXT                      -- NULL until Telegram accepted it
);
CREATE INDEX IF NOT EXISTS ix_materials_created ON materials(created_at);
CREATE INDEX IF NOT EXISTS ix_materials_mode_status ON materials(mode, status);
```

One row per mode run: the content the mode produced, the answer key the coach compares a
drill against, and where it landed in the group. `content_json` and `answer_key_json` are
opaque to the core — each mode owns the shape, so no pedagogy leaks into the foundation.

`status` makes a crashed delivery visible. A row in `created` with no `posted_at` is a
material that never reached Telegram; `mark_posted` moves it to `posted` with the group
message id, `mark_failed` records a give-up so it is not retried blindly.

## `talks`

```sql
CREATE TABLE IF NOT EXISTS talks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learner_id INTEGER NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,           -- when the learner opened the talk
    last_active_at TEXT NOT NULL,       -- last turn or Work button tap
    closed_at TEXT                      -- NULL while the talk is active
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_talks_open
    ON talks(learner_id, material_id) WHERE closed_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_talks_learner_activity
    ON talks(learner_id, last_active_at DESC);
```

One learner talking about one training material in a private chat. This is the object the
old `sessions` table was reaching for, cut down to what a conversation needs: who, about
what, when it started, when it was last active, and whether it is closed. There is no
scheduled slot, no timeout sweep, no missed-occurrence state.

The partial unique index makes the Work button idempotent: tapping it twice reuses the
open talk, while a closed talk allows a fresh one later. `ON DELETE CASCADE` means a
deleted learner or material takes its talks with it, which is right — a talk has no
meaning without both.

## `messages`

```sql
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    learner_id INTEGER REFERENCES learners(id) ON DELETE SET NULL,
    talk_id INTEGER REFERENCES talks(id) ON DELETE SET NULL,
    chat_id INTEGER NOT NULL,           -- DM or the shared group
    telegram_message_id INTEGER,        -- NULL for bot-internal events
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    kind TEXT NOT NULL DEFAULT 'text',  -- 'text' | 'command' | 'system' | ...
    text TEXT,
    payload_json TEXT                   -- structured extras, kept out of columns
);
CREATE INDEX IF NOT EXISTS ix_messages_talk ON messages(talk_id, id);
CREATE INDEX IF NOT EXISTS ix_messages_learner_created ON messages(learner_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_telegram_id
    ON messages(chat_id, telegram_message_id) WHERE telegram_message_id IS NOT NULL;
```

An append-only event log, not a mailbox: every message that crossed the Telegram boundary
in either direction. Group messages are logged too, hence `chat_id` rather than only
`learner_id`, and both links are nullable — a `/status` in the group belongs to neither.

`talk_id` is the right link rather than `material_id`: a turn belongs to a conversation,
and the conversation already knows its material (`talks.material_id`). Group announcements
of a material are not turns, so they carry no talk link.

Both foreign keys are `ON DELETE SET NULL` rather than `CASCADE`: history outlives the
talk it belonged to. The partial unique index makes replayed Telegram updates harmless.

## `llm_calls`

Folded in from FYR-187 unchanged. See [`llm-calls-schema.md`](llm-calls-schema.md) for why
every attempt is a row.

```sql
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,          -- ISO8601 UTC
    job TEXT NOT NULL,                 -- "correction", "grading", ...
    model TEXT NOT NULL,
    attempt INTEGER NOT NULL,          -- 1-based; >1 means a retry fired
    status TEXT NOT NULL,              -- "ok" | "error"
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    latency_ms INTEGER,
    error TEXT,                        -- NULL on ok
    response_preview TEXT              -- first ~200 chars, for eyeballing
);
CREATE INDEX IF NOT EXISTS ix_llm_calls_created ON llm_calls(created_at);
CREATE INDEX IF NOT EXISTS ix_llm_calls_job_status ON llm_calls(job, status);
```

The DDL text lives in `babciobot/db/schema.py` as `CREATE_LLM_CALLS_SQL`, and
`babciobot/llm/logging.py` imports it. One string, imported, makes a silent drift between
two `CREATE TABLE IF NOT EXISTS` copies impossible. Either creation order works, and
`tests/unit/test_db.py` asserts the resulting columns are identical both ways.

The table has no `talk_id` on purpose. Linking a call to a conversation would be useful,
but it is the coach's business to know which calls belong to which talk, and adding the
column now would guess at its shape.

## `config`

```sql
CREATE TABLE IF NOT EXISTS config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,               -- stringly typed on purpose; callers parse
    updated_at TEXT NOT NULL
);
```

Runtime state the bot writes to itself and needs back after a restart: the last-seen
Telegram update id, registration-watch state, the discovered `group_chat_id`, the last
weekly-heartbeat timestamp.

**This is not a replacement for `config.toml`, and the two must not be confused.**
`config.toml` is the human's file — model ids, timeouts, chat ids, every number that must
be changeable in 30 seconds. It is read-only to the bot, gitignored, and copied from
`config.example.toml`. This table is
the bot's file — values the *bot* discovers or advances at runtime, which a human never
edits and which would be meaningless in version control. If you find yourself wanting to
tune something by writing a row here, it belongs in `config.toml` instead.
