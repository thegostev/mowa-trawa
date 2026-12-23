"""Tests for babciobot.db (the pedagogy-agnostic core schema).

The interesting risks are not "does CREATE TABLE work" but: does a second call to
``init_db`` stay harmless, do the foreign keys actually bite, and do ``init_db`` and
``LlmCallsLog`` still agree about ``llm_calls`` no matter which one creates the file
first — the failure ``CREATE TABLE IF NOT EXISTS`` hides by design.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from babciobot.db import SCHEMA_VERSION, TABLES, SchemaError, connect, init_db, schema_version
from babciobot.db.migrations import MIGRATIONS
from babciobot.db.schema import CREATE_LLM_CALLS_SQL, utc_now_iso
from babciobot.llm.logging import LlmCallsLog

CORE_TABLES = {
    "learners",
    "materials",
    "talks",
    "error_reports",
    "streak_days",
    "messages",
    "llm_calls",
    "config",
}
PEDAGOGY_TABLES = {"cards", "card_reviews", "decks", "reviews", "leitner_boxes"}
V3_SNAPSHOT = Path(__file__).parent / "fixtures" / "schema_v3.sql"


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {row["name"] for row in rows}


def _new_learner(conn: sqlite3.Connection, slug: str = "ania") -> int:
    now = utc_now_iso()
    cur = conn.execute(
        "INSERT INTO learners (slug, display_name, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (slug, slug.title(), now, now),
    )
    return int(cur.lastrowid)


def _new_material(conn: sqlite3.Connection, mode: str = "flashcards") -> int:
    cur = conn.execute(
        "INSERT INTO materials (mode, content_json, created_at) VALUES (?, '{}', ?)",
        (mode, utc_now_iso()),
    )
    return int(cur.lastrowid)


# --- creation ---------------------------------------------------------------------


def test_init_db_creates_core_tables(tmp_path):
    db = tmp_path / "bot.db"
    assert init_db(db) == db
    assert db.exists()
    with connect(db) as conn:
        assert _table_names(conn) == CORE_TABLES


def test_init_db_creates_parent_directories(tmp_path):
    db = tmp_path / "nested" / "deeper" / "bot.db"
    init_db(db)
    assert db.exists()


def test_no_pedagogy_tables(tmp_path):
    """T-09 owns cards/Leitner. Their absence here is the point of the ticket."""
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        assert _table_names(conn) & PEDAGOGY_TABLES == set()


def test_indexes_created(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    expected = {
        name.split(" ON ")[0].split()[-1]
        for table in TABLES
        for name in (sql.replace("IF NOT EXISTS ", "") for sql in table.indexes)
    }
    with connect(db) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    assert expected <= {row["name"] for row in rows}


# --- idempotency and versioning ---------------------------------------------------


def test_init_db_is_idempotent(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        conn.commit()

    init_db(db)  # second run must neither raise nor wipe anything

    with connect(db) as conn:
        assert _table_names(conn) == CORE_TABLES
        rows = conn.execute("SELECT id FROM learners").fetchall()
    assert [row["id"] for row in rows] == [learner_id]


def test_schema_version_stamped(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        assert schema_version(conn) == SCHEMA_VERSION


def test_refuses_older_schema_version_with_no_migration_path(tmp_path):
    """CREATE TABLE IF NOT EXISTS ignores a changed definition — say so instead of hiding it.
    Versions before the first migration step have no path forward."""
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        conn.execute("PRAGMA user_version = 1;")
        conn.commit()
    with pytest.raises(SchemaError, match="no migration"):
        init_db(db)
    with connect(db) as conn:
        assert schema_version(conn) == 1  # refused, not half-upgraded


def _make_v3_database(path) -> None:
    """A database exactly as schema v3 left it: every table, minus error_reports, no group key."""
    with connect(path) as conn:
        for table in TABLES:
            if table.name == "error_reports":
                continue
            conn.execute(table.ddl)
            for index_sql in table.indexes:
                conn.execute(index_sql)
        # v3 materials had no group key; the current DDL does (LAG-1201).
        conn.execute("ALTER TABLE materials DROP COLUMN group_slug;")
        conn.execute("PRAGMA user_version = 3;")
        conn.commit()


def _make_v4_database(path) -> None:
    """A database exactly as schema v4 left it: every table, materials without the group key."""
    with connect(path) as conn:
        for table in TABLES:
            conn.execute(table.ddl)
            for index_sql in table.indexes:
                conn.execute(index_sql)
        conn.execute("ALTER TABLE materials DROP COLUMN group_slug;")
        conn.execute("PRAGMA user_version = 4;")
        conn.commit()


def _make_v6_database(path) -> None:
    """A database exactly as schema v6 left it: talks still require a material."""
    with connect(path) as conn:
        conn.executescript(V3_SNAPSHOT.read_text(encoding="utf-8"))
        for version in range(3, 6):
            for sql in MIGRATIONS[version]:
                conn.execute(sql)
        conn.execute("PRAGMA user_version = 6;")
        conn.commit()


def test_migrates_v6_database_and_keeps_talk_links(tmp_path):
    """Rebuilding talks for a nullable material_id keeps rows and child links intact."""
    db = tmp_path / "bot.db"
    _make_v6_database(db)
    now = utc_now_iso()
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        material_id = _new_material(conn)
        cur = conn.execute(
            "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
            "VALUES (?, ?, ?, ?)",
            (learner_id, material_id, now, now),
        )
        talk_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO messages (created_at, learner_id, talk_id, chat_id, direction, text) "
            "VALUES (?, ?, ?, 4242, 'in', 'czesc')",
            (now, learner_id, talk_id),
        )
        conn.execute(
            "INSERT INTO error_reports (learner_slug, talk_id, material_id, reason, created_at) "
            "VALUES ('ania', ?, ?, 'zle', ?)",
            (talk_id, material_id, now),
        )
        conn.commit()

    init_db(db)

    with connect(db) as conn:
        assert schema_version(conn) == SCHEMA_VERSION
        talk = conn.execute("SELECT id, material_id FROM talks").fetchone()
        assert (talk["id"], talk["material_id"]) == (talk_id, material_id)
        assert conn.execute("SELECT talk_id FROM messages").fetchone()["talk_id"] == talk_id
        assert conn.execute("SELECT talk_id FROM error_reports").fetchone()["talk_id"] == talk_id
        assert conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1


def test_every_version_bump_has_a_migration_step():
    """Bumping SCHEMA_VERSION without a step would strand the live database."""
    assert set(range(3, SCHEMA_VERSION)) <= set(MIGRATIONS)


def test_migrates_v3_database_to_current_and_keeps_data(tmp_path):
    """The live bot's file is v3 with posted materials; flashcards read them back."""
    db = tmp_path / "bot.db"
    _make_v3_database(db)
    with connect(db) as conn:
        material_id = _new_material(conn)
        conn.commit()

    init_db(db)

    with connect(db) as conn:
        assert schema_version(conn) == SCHEMA_VERSION
        assert _table_names(conn) == CORE_TABLES
        indexes = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        }
        assert {"ix_error_reports_created", "ix_error_reports_learner"} <= indexes
        assert conn.execute("SELECT id FROM materials").fetchone()["id"] == material_id
    init_db(db)  # and stays idempotent afterwards


def test_migrates_v4_database_and_defaults_the_group_key(tmp_path):
    """The live v4 file gains group_slug; old rows keep an empty key, nothing is lost."""
    db = tmp_path / "bot.db"
    _make_v4_database(db)
    with connect(db) as conn:
        material_id = _new_material(conn)
        conn.commit()

    init_db(db)

    with connect(db) as conn:
        assert schema_version(conn) == SCHEMA_VERSION
        row = conn.execute(
            "SELECT id, group_slug FROM materials WHERE id = ?", (material_id,)
        ).fetchone()
    assert row["id"] == material_id
    assert row["group_slug"] == ""


def test_migration_and_stamp_land_in_one_transaction(tmp_path, monkeypatch):
    """A kill at the stamp leaves the file at v3, untouched, and a retry still migrates."""
    from babciobot.db import schema as schema_module

    db = tmp_path / "bot.db"
    _make_v3_database(db)

    class KilledAtTheStamp:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args, **kwargs):
            if "user_version =" in sql:
                raise KeyboardInterrupt("SIGKILL between the migration and the stamp")
            return self._conn.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    real_connect = schema_module.connect
    monkeypatch.setattr(
        schema_module, "connect", lambda path: KilledAtTheStamp(real_connect(path))
    )
    with pytest.raises(KeyboardInterrupt):
        init_db(db)
    monkeypatch.undo()

    with connect(db) as conn:
        assert schema_version(conn) == 3
        assert "error_reports" not in _table_names(conn)

    init_db(db)
    with connect(db) as conn:
        assert schema_version(conn) == SCHEMA_VERSION


def test_materials_store_the_delivery_facts(tmp_path):
    """One delivered item: what it is, what the answer should be, where it landed, when."""
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(materials);")}
    assert {
        "mode",
        "group_slug",
        "content_json",
        "answer_key_json",
        "group_message_id",
        "status",
        "created_at",
        "posted_at",
    } <= columns


def test_talks_link_one_learner_to_one_material(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(talks);")}
    assert {
        "learner_id",
        "material_id",
        "started_at",
        "last_active_at",
        "closed_at",
    } <= columns


def test_refuses_newer_schema_version(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1};")
        conn.commit()
    with pytest.raises(SchemaError, match="newer database"):
        init_db(db)


# --- foreign keys -----------------------------------------------------------------


def test_connect_enables_foreign_keys(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        assert conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1


def test_talk_requires_existing_learner_and_material(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        material_id = _new_material(conn)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
                "VALUES (?, ?, ?, ?)",
                (999, material_id, now, now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
                "VALUES (?, ?, ?, ?)",
                (learner_id, 999, now, now),
            )


def test_deleting_learner_cascades_to_talks(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        material_id = _new_material(conn)
        conn.execute(
            "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
            "VALUES (?, ?, ?, ?)",
            (learner_id, material_id, now, now),
        )
        conn.execute("DELETE FROM learners WHERE id = ?", (learner_id,))
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM talks").fetchone()[0] == 0


def test_deleting_material_cascades_to_talks(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        material_id = _new_material(conn)
        conn.execute(
            "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
            "VALUES (?, ?, ?, ?)",
            (learner_id, material_id, now, now),
        )
        conn.execute("DELETE FROM materials WHERE id = ?", (material_id,))
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM talks").fetchone()[0] == 0


def test_message_talk_link_is_set_null_on_delete(tmp_path):
    """The event log outlives the talk it belonged to — history is not deleted."""
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        material_id = _new_material(conn)
        cur = conn.execute(
            "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
            "VALUES (?, ?, ?, ?)",
            (learner_id, material_id, now, now),
        )
        talk_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO messages (created_at, learner_id, talk_id, chat_id, direction, text) "
            "VALUES (?, ?, ?, ?, 'in', 'czesc')",
            (now, learner_id, talk_id, 4242),
        )
        conn.execute("DELETE FROM talks WHERE id = ?", (talk_id,))
        conn.commit()
        row = conn.execute("SELECT talk_id, text FROM messages").fetchone()
    assert row["talk_id"] is None
    assert row["text"] == "czesc"


# --- constraints that encode decisions --------------------------------------------


def test_learner_slug_is_unique(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        _new_learner(conn, "piotr")
        with pytest.raises(sqlite3.IntegrityError):
            _new_learner(conn, "piotr")


def test_chat_ids_may_be_unknown(tmp_path):
    """Real chat ids are blocked on FYR-180; both learners must insert without them."""
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        _new_learner(conn, "ania")
        _new_learner(conn, "piotr")
        conn.commit()
        rows = conn.execute("SELECT dm_chat_id FROM learners").fetchall()
    assert [row["dm_chat_id"] for row in rows] == [None, None]


def test_material_status_is_constrained(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO materials (mode, content_json, status, created_at) "
            "VALUES ('flashcards', '{}', 'graduated', ?)",
            (utc_now_iso(),),
        )


def test_one_open_talk_per_learner_and_material(tmp_path):
    """The Work button can be tapped twice; only one open talk may exist."""
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        material_id = _new_material(conn)
        conn.execute(
            "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
            "VALUES (?, ?, ?, ?)",
            (learner_id, material_id, now, now),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
                "VALUES (?, ?, ?, ?)",
                (learner_id, material_id, now, now),
            )


def test_talks_may_have_no_material(tmp_path):
    """A free chat is a talk with material_id NULL; only one may be open per learner."""
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        conn.execute(
            "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
            "VALUES (?, NULL, ?, ?)",
            (learner_id, now, now),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
                "VALUES (?, NULL, ?, ?)",
                (learner_id, now, now),
            )
        conn.execute(
            "INSERT INTO talks "
            "(learner_id, material_id, started_at, last_active_at, closed_at) "
            "VALUES (?, NULL, ?, ?, ?)",
            (learner_id, now, now, now),
        )


def test_a_closed_talk_does_not_block_a_new_one(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        learner_id = _new_learner(conn)
        material_id = _new_material(conn)
        conn.execute(
            "INSERT INTO talks (learner_id, material_id, started_at, last_active_at, closed_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (learner_id, material_id, now, now, now),
        )
        conn.execute(
            "INSERT INTO talks (learner_id, material_id, started_at, last_active_at) "
            "VALUES (?, ?, ?, ?)",
            (learner_id, material_id, now, now),
        )


def test_undelivered_materials_are_findable(tmp_path):
    """A material that was created but crashed before the Telegram send is retryable."""
    db = tmp_path / "bot.db"
    init_db(db)
    with connect(db) as conn:
        _new_material(conn, "flashcards")  # status defaults to 'created'
        rows = conn.execute(
            "SELECT mode FROM materials WHERE status = 'created' AND posted_at IS NULL"
        ).fetchall()
    assert [row["mode"] for row in rows] == ["flashcards"]


def test_telegram_message_ids_deduplicate(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO messages (created_at, chat_id, telegram_message_id, direction) "
            "VALUES (?, 7, 100, 'in')",
            (now,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO messages (created_at, chat_id, telegram_message_id, direction) "
                "VALUES (?, 7, 100, 'in')",
                (now,),
            )
        # ...but rows without a Telegram id (bot-internal events) are not deduplicated.
        conn.execute(
            "INSERT INTO messages (created_at, chat_id, direction, kind) "
            "VALUES (?, 7, 'out', 'system')",
            (now,),
        )
        conn.execute(
            "INSERT INTO messages (created_at, chat_id, direction, kind) "
            "VALUES (?, 7, 'out', 'system')",
            (now,),
        )


def test_config_is_key_value_state(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    now = utc_now_iso()
    with connect(db) as conn:
        conn.execute(
            "INSERT INTO config (key, value, updated_at) VALUES ('last_update_id', '42', ?)",
            (now,),
        )
        conn.execute(
            "INSERT INTO config (key, value, updated_at) VALUES ('last_update_id', '43', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (now,),
        )
        conn.commit()
        row = conn.execute("SELECT value FROM config WHERE key = 'last_update_id'").fetchone()
    assert row["value"] == "43"


# --- the llm_calls fold-in --------------------------------------------------------


def test_llm_calls_ddl_is_shared_not_copied(tmp_path):
    from babciobot.llm import logging as llm_logging

    assert llm_logging._CREATE_SQL is CREATE_LLM_CALLS_SQL


def test_llm_calls_log_works_against_init_db_database(tmp_path):
    db = tmp_path / "bot.db"
    init_db(db)
    with LlmCallsLog(db) as log:
        log.log_call(
            job="correction", model="m", attempt=1, status="ok",
            prompt_tokens=10, completion_tokens=5, total_tokens=15,
            latency_ms=42, error=None, response_preview="ok",
        )
        assert log.count() == 1


def test_init_db_works_against_llm_calls_log_database(tmp_path):
    """Reverse order: the LLM client may create the file before the bot boots."""
    db = tmp_path / "bot.db"
    with LlmCallsLog(db) as log:
        log.log_call(
            job="grading", model="m", attempt=1, status="ok",
            prompt_tokens=None, completion_tokens=None, total_tokens=None,
            latency_ms=1, error=None, response_preview=None,
        )

    init_db(db)

    with connect(db) as conn:
        assert _table_names(conn) == CORE_TABLES
        assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 1


def test_llm_calls_log_uses_the_projects_connection_pragmas(tmp_path):
    """babciobot.db promises one set of pragmas; LlmCallsLog used to open the file raw,
    so foreign keys were off on that connection and a file it created stayed in `delete`
    journal mode until some later init_db happened to flip it."""
    db = tmp_path / "log_first.db"
    with LlmCallsLog(db) as log:
        assert log._conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1
        assert log._conn.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"

    with connect(db) as conn:  # and the file itself is in WAL before init_db ever runs
        assert conn.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"


def test_llm_calls_log_creates_parent_directories(tmp_path):
    """connect() must keep the mkdir LlmCallsLog used to do itself."""
    db = tmp_path / "nested" / "deeper" / "bot.db"
    LlmCallsLog(db).close()
    assert db.exists()


def test_schema_and_version_stamp_land_in_one_transaction(tmp_path, monkeypatch):
    """A kill between the DDL and the stamp used to leave a complete but v0 database —
    exactly the shape the guard in init_db reads as "unstamped, safe to complete"."""
    from babciobot.db import schema as schema_module

    db = tmp_path / "bot.db"

    class KilledAtTheStamp:
        """A connection that dies on the version stamp and nowhere else."""

        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args, **kwargs):
            if "user_version =" in sql:
                raise KeyboardInterrupt("SIGKILL between the DDL and the stamp")
            return self._conn.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    real_connect = schema_module.connect
    monkeypatch.setattr(
        schema_module, "connect", lambda path: KilledAtTheStamp(real_connect(path))
    )
    with pytest.raises(KeyboardInterrupt):
        init_db(db)
    monkeypatch.undo()

    with connect(db) as conn:
        # Neither half landed: no half-built database claiming to be version 0.
        assert schema_version(conn) == 0
        assert _table_names(conn) == set()

    init_db(db)  # and a retry after the crash completes normally
    with connect(db) as conn:
        assert schema_version(conn) == SCHEMA_VERSION
        assert _table_names(conn) == CORE_TABLES


def test_llm_calls_columns_match_after_either_creation_order(tmp_path):
    def columns(path) -> list[tuple[str, str, int]]:
        with connect(path) as conn:
            rows = conn.execute("PRAGMA table_info(llm_calls);").fetchall()
        return [(row["name"], row["type"], row["notnull"]) for row in rows]

    core_first = tmp_path / "core_first.db"
    init_db(core_first)
    LlmCallsLog(core_first).close()

    log_first = tmp_path / "log_first.db"
    LlmCallsLog(log_first).close()
    init_db(log_first)

    assert columns(core_first) == columns(log_first)
