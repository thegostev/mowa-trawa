# Core SQLite schema

The bot's database is created by `babciobot/db/schema.py` via `init_db(path)`. It holds
eight tables and nothing else:

| Table | What it is |
| --- | --- |
| `learners` | Who the bot coaches |
| `materials` | One delivered training item per mode run |
| `talks` | One learner discussing one material in a private chat |
| `error_reports` | The flagged set: learner reports of wrong Polish |
| `streak_days` | One learner per UTC day with a finished item (the streak) |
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

## Schema versioning: `PRAGMA user_version` + ordered migrations

The version is stamped in `PRAGMA user_version` (currently `7` — `talks.material_id` became
nullable for free chat, LAG-1195 and ADR 0003). `init_db` **refuses a database stamped higher** than the code knows,
because continuing would corrupt what newer code wrote. A **lower** stamp is upgraded by
`babciobot/db/migrations.py`: `MIGRATIONS[n]` holds the statements from version `n` to
`n + 1`, and `init_db` runs every step above the stamped version, the normal DDL and the
new stamp in **one transaction**, so a kill half-way leaves the file at its old version.
A lower stamp with **no path** (a missing step) is refused, because
`CREATE TABLE IF NOT EXISTS` ignores a changed definition instead of applying it. An
*unstamped* file (version `0`, e.g. one `LlmCallsLog` created first) is completed normally.

- Steps are frozen SQL, not imports from `schema.py`: a step records what that version
  added. Change a table later with a new step, never by editing an old one.
- Every `SCHEMA_VERSION` bump needs its step; `test_every_version_bump_has_a_migration_step`
  fails otherwise.
- Drift guard: `tests/unit/test_schema_drift.py` builds one DB from the frozen v3 DDL
  (`tests/unit/fixtures/schema_v3.sql`) plus every step, and one fresh DB from `schema.py`,
  then compares columns, indexes and foreign keys table by table. Editing a table in
  `schema.py` without a step fails it. Never edit the v3 snapshot.
- Steps that exist: `3 -> 4` (create `error_reports` and its two indexes; additive),
  `4 -> 5` (add `materials.group_slug`, defaulting old rows to `''`; additive),
  `5 -> 6` (create `streak_days`; additive, nothing is backfilled) and `6 -> 7`
  (rebuild `talks` so `material_id` is nullable and add `ux_talks_open_free`; existing
  talk ids, links and columns are copied unchanged).
- The forward guard stays: a stale copy of the bot (an old launchd job that did not get
  restarted) refuses to write to a database a newer version created.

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
    group_slug TEXT NOT NULL DEFAULT '',-- [groups.<slug>] key this material belongs to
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
`group_slug` is the `[groups.<slug>]` key the run served (LAG-1201); it is `''` only for
rows migrated from v4, which ran before groups existed.

`status` makes a crashed delivery visible. A row in `created` with no `posted_at` is a
material that never reached Telegram; `mark_posted` moves it to `posted` with the group
message id, `mark_failed` records a give-up so it is not retried blindly.

## `talks`

```sql
CREATE TABLE IF NOT EXISTS talks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learner_id INTEGER NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE, -- NULL = free chat
    started_at TEXT NOT NULL,           -- when the learner opened the talk
    last_active_at TEXT NOT NULL,       -- last turn or Work button tap
    closed_at TEXT                      -- NULL while the talk is active
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_talks_open
    ON talks(learner_id, material_id) WHERE closed_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_talks_open_free
    ON talks(learner_id) WHERE closed_at IS NULL AND material_id IS NULL;
CREATE INDEX IF NOT EXISTS ix_talks_learner_activity
    ON talks(learner_id, last_active_at DESC);
```

One learner talking about one training material, or a free chat with no material
(`material_id` NULL), in a private chat. This is the object the old `sessions` table was
reaching for, cut down to what a conversation needs: who, about what, when it started,
when it was last active, and whether it is closed. There is no scheduled slot, no timeout
sweep, no missed-occurrence state.

The partial unique index keeps the Work button harmless: a learner/material pair cannot
have two open talks, and `open_talk` reopens the closed one instead of adding a row, so
its history survives (ADR 0003). `ux_talks_open_free` is the matching guard for free
chat: a learner has at most one open talk with `material_id` NULL, and
`open_free_talk` reopens the closed one. `ON DELETE CASCADE` means a deleted learner or
material takes its talks with it, which is right — a material talk has no meaning without
both, and a free chat goes with its learner.

Schema v7 made `material_id` nullable (the 6→7 step rebuilds the table, since SQLite
cannot drop `NOT NULL` in place) and added `ux_talks_open_free`. The waiting DM for ask on
return is not a table: it is one `config` row per learner, under the key
`pending_dm:<slug>` (`babciobot/db/pending.py`).

## `error_reports`

```sql
CREATE TABLE IF NOT EXISTS error_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learner_slug TEXT NOT NULL,         -- config key, so a report survives before learners row
    learner_id INTEGER REFERENCES learners(id) ON DELETE SET NULL,
    talk_id INTEGER REFERENCES talks(id) ON DELETE SET NULL,
    material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
    reason TEXT NOT NULL,               -- the learner's free text from /zglos
    created_at TEXT NOT NULL            -- ISO8601 UTC
);
CREATE INDEX IF NOT EXISTS ix_error_reports_created ON error_reports(created_at);
CREATE INDEX IF NOT EXISTS ix_error_reports_learner ON error_reports(learner_slug, created_at);
```

The **flagged set**: learner reports that the bot's Polish was wrong (`/zglos <reason>`,
PRD 0001 decision 8). It is the mirror of the golden set — bad examples, kept for future
training. Learner mistakes never go here. A report is not tied to a message; it keeps the
learner's open talk and that talk's material when there is one, and both links are
nullable. Written by `babciobot/db/error_reports.py`.

## `streak_days`

```sql
CREATE TABLE IF NOT EXISTS streak_days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learner_id INTEGER NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    day TEXT NOT NULL CHECK (day = date(day) AND date(day) IS NOT NULL),
    created_at TEXT NOT NULL,           -- ISO8601 UTC
    UNIQUE (learner_id, day)
);
```

One row per learner per UTC day on which they finished at least one item — the raw fact
behind the streak (LAG-1209). A finished item is the learner's own turn in a coaching talk
about a training material: a drill, or any talk turn on that material. Written by
`bot/coaching.py` on the first such turn of a day (`babciobot/streaks.py` holds the
inserts and the streak math); read by the weekly heartbeat, never written by it.

`UNIQUE (learner_id, day)` is the whole idempotency: the second drill of a day inserts
nothing, so a replayed update cannot inflate a streak. The streak is computed from the
rows on demand (`current_streak`: a run of consecutive days ending today or yesterday —
the day in progress does not break it), never kept as a counter. The `CHECK` keeps a
malformed `day` out: every comparison downstream is a plain string comparison, and a
timestamp-shaped value would sort wrong forever.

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
