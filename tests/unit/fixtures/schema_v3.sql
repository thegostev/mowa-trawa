-- Frozen schema v3: the database as LAG-1168 shipped it (before error_reports and
-- materials.group_slug). Never edit: it is the starting point the migration test
-- replays MIGRATIONS[3:] on. A new version adds no file here; it adds a migration step.

CREATE TABLE learners (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    telegram_user_id INTEGER UNIQUE,
    dm_chat_id INTEGER UNIQUE,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,
    content_json TEXT NOT NULL,
    answer_key_json TEXT,
    group_message_id INTEGER,
    status TEXT NOT NULL DEFAULT 'created'
        CHECK (status IN ('created', 'posted', 'failed')),
    created_at TEXT NOT NULL,
    posted_at TEXT
);

CREATE TABLE talks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learner_id INTEGER NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    last_active_at TEXT NOT NULL,
    closed_at TEXT
);

CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    learner_id INTEGER REFERENCES learners(id) ON DELETE SET NULL,
    talk_id INTEGER REFERENCES talks(id) ON DELETE SET NULL,
    chat_id INTEGER NOT NULL,
    telegram_message_id INTEGER,
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    kind TEXT NOT NULL DEFAULT 'text',
    text TEXT,
    payload_json TEXT
);

CREATE TABLE llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    job TEXT NOT NULL,
    model TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    status TEXT NOT NULL,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    latency_ms INTEGER,
    error TEXT,
    response_preview TEXT
);

CREATE TABLE config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX ix_learners_active ON learners(active);

CREATE INDEX ix_materials_created ON materials(created_at);

CREATE INDEX ix_materials_mode_status ON materials(mode, status);

CREATE UNIQUE INDEX ux_talks_open ON talks(learner_id, material_id) WHERE closed_at IS NULL;

CREATE INDEX ix_talks_learner_activity ON talks(learner_id, last_active_at DESC);

CREATE INDEX ix_messages_talk ON messages(talk_id, id);

CREATE INDEX ix_messages_learner_created ON messages(learner_id, created_at);

CREATE UNIQUE INDEX ux_messages_telegram_id ON messages(chat_id, telegram_message_id) WHERE telegram_message_id IS NOT NULL;

CREATE INDEX ix_llm_calls_created ON llm_calls(created_at);

CREATE INDEX ix_llm_calls_job_status ON llm_calls(job, status);
