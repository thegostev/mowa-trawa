"""Canonical SQLite schema for babciobot — the pedagogy-agnostic core.

The bot posts one **training material** (a flashcards set, a picture, a presentation
topic) to the group, and a learner opens a **coaching talk** about that material in a
private chat. Those two objects replace the retired "session" concept: there is no
scheduled daily slot any more, because modes run from an outside scheduler (ADR 0001).

The tables here are the ones true regardless of the learning approach: ``learners``,
``materials``, ``talks``, ``messages``, ``llm_calls``, ``config``. There are deliberately
no card, deck, or Leitner tables — adding them now would bake a pedagogy choice into the
foundation. A mode that needs extra structure adds its own tables later, next to these.

The DDL lives here as data (``TABLES``) rather than as one blob of SQL so that ``init_db``
can apply tables and their indexes in dependency order, and so that
``docs/core-schema.md`` has a single source it can be checked against. ``llm_calls`` is
created by :mod:`babciobot.llm.logging` too; that module imports the definition from here,
because two ``CREATE TABLE IF NOT EXISTS`` statements for the same table would silently
diverge instead of failing loudly.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# Bumped only when the DDL below changes in a way an existing database cannot satisfy by
# re-running ``init_db``. Stamped into ``PRAGMA user_version``; see ``docs/core-schema.md``
# for why there is no migration runner yet.
SCHEMA_VERSION = 3


class SchemaError(Exception):
    """Raised when a database cannot be opened or initialised safely."""


@dataclass(frozen=True)
class Table:
    """One core table: its name, its ``CREATE TABLE`` statement, and its indexes.

    Order matters — ``TABLES`` is applied in sequence, so a table referenced by a foreign
    key must appear before the table that references it.
    """

    name: str
    ddl: str
    indexes: tuple[str, ...] = ()
    why: str = ""


# --- learners ---------------------------------------------------------------------
# Identity only. Display names live in config.toml keyed by slug, so the human can change
# how the bot addresses a learner without a database edit. ``slug`` is the join key.
# Chat ids are runtime-discovered (blocked on FYR-180) and therefore nullable; the shared
# group chat is not a learner and lives in the ``config`` table under ``group_chat_id``.
CREATE_LEARNERS_SQL = """
CREATE TABLE IF NOT EXISTS learners (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    telegram_user_id INTEGER UNIQUE,
    dm_chat_id INTEGER UNIQUE,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# --- materials --------------------------------------------------------------------
# One delivered item: the content a mode produced, the answer key the coach compares
# against, and where it landed in the group. Content is opaque JSON text owned by the
# mode; the core only stores it. ``status`` distinguishes a material that crashed before
# the Telegram send (``created``) from one the group actually saw (``posted``).
CREATE_MATERIALS_SQL = """
CREATE TABLE IF NOT EXISTS materials (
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
"""

# --- talks ------------------------------------------------------------------------
# One learner talking about one training material in a private chat. A talk replaces the
# old "session" row: it has a start, a last activity, and an optional close, and nothing
# about the learner's schedule. The partial unique index makes the Discuss button
# idempotent: tapping it twice reuses the open talk, while a closed talk allows a fresh
# one later.
CREATE_TALKS_SQL = """
CREATE TABLE IF NOT EXISTS talks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    learner_id INTEGER NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    material_id INTEGER NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    last_active_at TEXT NOT NULL,
    closed_at TEXT
);
"""

# --- messages ---------------------------------------------------------------------
# Append-only event log of everything that crossed the Telegram boundary, in or out.
# ``talk_id`` links a turn to the coaching talk it belongs to; group chatter and
# announcements belong to no talk, hence nullable.
CREATE_MESSAGES_SQL = """
CREATE TABLE IF NOT EXISTS messages (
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
"""

# --- llm_calls --------------------------------------------------------------------
# Byte-identical to the statement FYR-187 shipped in babciobot/llm/logging.py, which now
# imports this constant. Do not edit without updating docs/llm-calls-schema.md.
CREATE_LLM_CALLS_SQL = """
CREATE TABLE IF NOT EXISTS llm_calls (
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
"""

# --- config -----------------------------------------------------------------------
# Runtime key/value state that must outlive a restart. NOT a replacement for config.toml.
CREATE_CONFIG_SQL = """
CREATE TABLE IF NOT EXISTS config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


TABLES: tuple[Table, ...] = (
    Table(
        name="learners",
        ddl=CREATE_LEARNERS_SQL,
        indexes=(
            "CREATE INDEX IF NOT EXISTS ix_learners_active ON learners(active);",
        ),
        why=(
            "Who the bot coaches. Identity and Telegram addressing only; display names "
            "stay in config.toml, keyed by slug."
        ),
    ),
    Table(
        name="materials",
        ddl=CREATE_MATERIALS_SQL,
        indexes=(
            "CREATE INDEX IF NOT EXISTS ix_materials_created ON materials(created_at);",
            "CREATE INDEX IF NOT EXISTS ix_materials_mode_status ON materials(mode, status);",
        ),
        why=(
            "One delivered item per mode run. Content and answer key are opaque JSON; "
            "status/posted_at/group_message_id make a crashed send retryable."
        ),
    ),
    Table(
        name="talks",
        ddl=CREATE_TALKS_SQL,
        indexes=(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_talks_open "
            "ON talks(learner_id, material_id) WHERE closed_at IS NULL;",
            "CREATE INDEX IF NOT EXISTS ix_talks_learner_activity "
            "ON talks(learner_id, last_active_at DESC);",
        ),
        why=(
            "One learner talking about one training material in a DM. The partial unique "
            "index reuses an open talk when the Discuss button is tapped twice."
        ),
    ),
    Table(
        name="messages",
        ddl=CREATE_MESSAGES_SQL,
        indexes=(
            "CREATE INDEX IF NOT EXISTS ix_messages_talk ON messages(talk_id, id);",
            "CREATE INDEX IF NOT EXISTS ix_messages_learner_created "
            "ON messages(learner_id, created_at);",
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_telegram_id "
            "ON messages(chat_id, telegram_message_id) "
            "WHERE telegram_message_id IS NOT NULL;",
        ),
        why=(
            "Append-only event log of every Telegram message in or out. The unique index "
            "on (chat_id, telegram_message_id) makes replayed updates idempotent."
        ),
    ),
    Table(
        name="llm_calls",
        ddl=CREATE_LLM_CALLS_SQL,
        indexes=(
            "CREATE INDEX IF NOT EXISTS ix_llm_calls_created ON llm_calls(created_at);",
            "CREATE INDEX IF NOT EXISTS ix_llm_calls_job_status ON llm_calls(job, status);",
        ),
        why=(
            "Every LLM call attempt, success or failure, so cost and slowness stay "
            "visible after the fact. Owned by babciobot.llm.logging."
        ),
    ),
    Table(
        name="config",
        ddl=CREATE_CONFIG_SQL,
        indexes=(),
        why=(
            "Runtime key/value state that must survive a restart (last-seen update id, "
            "registration-watch state, group_chat_id). Not tunable knobs — those are "
            "config.toml."
        ),
    ),
)


def utc_now_iso() -> str:
    """Return the current instant as an ISO8601 UTC string.

    Every ``*_at`` column in this schema stores this format, matching the convention
    :mod:`babciobot.llm.logging` established for ``llm_calls``.
    """
    return datetime.now(UTC).isoformat()


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a connection to the bot database with the project's pragmas applied.

    Foreign keys are OFF by default in SQLite and are per-connection, not per-database, so
    every connection must turn them on or the ``REFERENCES`` clauses above are decoration.
    WAL suits a long-running bot that occasionally gets poked by a script from another
    process.

    Args:
        path: Path to the SQLite file. ``~`` is expanded; parent directories are created.

    Returns:
        An open connection with ``row_factory`` set to :class:`sqlite3.Row`.

    Raises:
        SchemaError: if the file cannot be opened.
    """
    db_path = Path(path).expanduser()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(db_path)
    except sqlite3.Error as exc:  # unreadable path, locked file, ...
        raise SchemaError(f"Cannot open database {db_path}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    """Return the schema version stamped in ``PRAGMA user_version`` (0 if never set)."""
    return int(conn.execute("PRAGMA user_version;").fetchone()[0])


def init_db(path: str | Path) -> Path:
    """Create the core schema if it is not already there, and stamp the version.

    Idempotent: safe to call on every boot, on an empty file, on a database this function
    already created, and on one that :class:`babciobot.llm.logging.LlmCallsLog` created
    first (``llm_calls`` is the same statement in both places).

    Args:
        path: Path to the SQLite file. Created, with parent directories, if absent.

    Returns:
        The resolved path to the database file.

    Raises:
        SchemaError: if the file cannot be opened, if it was written by a *newer* schema
            version than this code knows about (continuing would corrupt data written by
            the newer code), or if it was written by an *older* one (``CREATE TABLE IF NOT
            EXISTS`` silently ignores the changed definition, so the file would keep its
            stale columns while the code assumes the new ones).
    """
    db_path = Path(path).expanduser()
    conn = connect(db_path)
    try:
        found = schema_version(conn)
        if found > SCHEMA_VERSION:
            raise SchemaError(
                f"Database {db_path} is at schema version {found}, but this code knows "
                f"version {SCHEMA_VERSION}. Refusing to touch a newer database — update "
                f"the code instead."
            )
        # A stamped-but-older file is the hazard docs/core-schema.md names: the statements
        # below are all IF NOT EXISTS, so a changed column definition is ignored rather
        # than applied, and the mismatch surfaces days later as a baffling error. Version 0
        # is not this case — that is an unstamped file (e.g. one LlmCallsLog created first),
        # which the statements below complete correctly.
        if 0 < found < SCHEMA_VERSION:
            raise SchemaError(
                f"Database {db_path} is at schema version {found}, but this code needs "
                f"version {SCHEMA_VERSION}, and CREATE TABLE IF NOT EXISTS will not alter "
                f"the existing tables. There is no migration runner yet: delete the file "
                f"and let it be recreated, or add babciobot/db/migrations.py."
            )
        # One transaction covering the DDL *and* the version stamp, so a kill in between
        # cannot leave a fully-created database stamped version 0 — which the guard above
        # would then read as "unstamped, complete it", the one case it lets through.
        #
        # The BEGIN is explicit and deliberate. sqlite3's legacy isolation_level ('') only
        # opens an implicit transaction for DML, so a bare `with conn:` around CREATE TABLE
        # and PRAGMA opens no transaction at all and rolls nothing back — verified. Inside
        # an explicit transaction both DDL and `PRAGMA user_version` are transactional
        # (the version lives in the database header, which is written like any other page).
        # `PRAGMA journal_mode` is the one that genuinely cannot run here; connect() has
        # already set it.
        conn.execute("BEGIN IMMEDIATE;")
        try:
            for table in TABLES:
                conn.execute(table.ddl)
                for index_sql in table.indexes:
                    conn.execute(index_sql)
            # user_version cannot be parameterised; SCHEMA_VERSION is an int constant.
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")
        except BaseException:
            conn.rollback()
            raise
        conn.commit()
    finally:
        conn.close()
    return db_path
