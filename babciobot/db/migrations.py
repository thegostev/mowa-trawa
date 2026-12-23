"""Ordered schema migrations: one step per version bump, applied by ``init_db``.

``MIGRATIONS[n]`` holds the statements that take a database from version ``n`` to
``n + 1``. Each step is frozen SQL, copied rather than imported from
:mod:`babciobot.db.schema`: a migration records what that version added, so a later edit
to a table's definition must arrive as a new step, never by changing an old one.

``init_db`` runs the steps above the stamped version and the new stamp in one
transaction, so a kill half-way leaves the file at its old version, untouched.
"""

from __future__ import annotations

# v3 -> v4: the flagged set (LAG-1175). Purely additive.
_V3_TO_V4: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS error_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        learner_slug TEXT NOT NULL,
        learner_id INTEGER REFERENCES learners(id) ON DELETE SET NULL,
        talk_id INTEGER REFERENCES talks(id) ON DELETE SET NULL,
        material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
        reason TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS ix_error_reports_created ON error_reports(created_at);",
    "CREATE INDEX IF NOT EXISTS ix_error_reports_learner "
    "ON error_reports(learner_slug, created_at);",
)

# v4 -> v5: every material carries its group key (LAG-1201). Old rows keep an empty
# slug; the next mode run writes a real one.
_V4_TO_V5: tuple[str, ...] = (
    "ALTER TABLE materials ADD COLUMN group_slug TEXT NOT NULL DEFAULT '';",
)

# v5 -> v6: the daily streak, one row per learner per finished day (LAG-1209). Additive:
# nothing is backfilled, because a turn before this version was never counted as a drill.
_V5_TO_V6: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS streak_days (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        learner_id INTEGER NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
        day TEXT NOT NULL CHECK (day = date(day) AND date(day) IS NOT NULL),
        created_at TEXT NOT NULL,
        UNIQUE (learner_id, day)
    );
    """,
)

# v6 -> v7: a talk may have no material - free chat (LAG-1195, ADR 0003). SQLite cannot
# drop NOT NULL in place, so ``talks`` is rebuilt and its rows are copied with their ids
# and links. ``init_db`` turns foreign keys off around migration steps: with them on,
# DROP TABLE would run ON DELETE SET NULL on messages and error_reports pointing at talks.
_V6_TO_V7: tuple[str, ...] = (
    """
    CREATE TABLE talks_v7 (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        learner_id INTEGER NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
        material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE,
        started_at TEXT NOT NULL,
        last_active_at TEXT NOT NULL,
        closed_at TEXT
    );
    """,
    "INSERT INTO talks_v7 (id, learner_id, material_id, started_at, last_active_at, closed_at) "
    "SELECT id, learner_id, material_id, started_at, last_active_at, closed_at FROM talks;",
    "DROP TABLE talks;",
    "ALTER TABLE talks_v7 RENAME TO talks;",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_talks_open "
    "ON talks(learner_id, material_id) WHERE closed_at IS NULL;",
    "CREATE INDEX IF NOT EXISTS ix_talks_learner_activity "
    "ON talks(learner_id, last_active_at DESC);",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_talks_open_free "
    "ON talks(learner_id) WHERE closed_at IS NULL AND material_id IS NULL;",
)

MIGRATIONS: dict[int, tuple[str, ...]] = {
    3: _V3_TO_V4,
    4: _V4_TO_V5,
    5: _V5_TO_V6,
    6: _V6_TO_V7,
}


def missing_steps(found: int, target: int) -> list[int]:
    """Return the from-versions between ``found`` and ``target`` that have no step.

    Args:
        found: The version stamped in the database.
        target: The version the code needs.

    Returns:
        The from-versions with no entry in :data:`MIGRATIONS`, in order; empty when the
        whole path exists.
    """
    return [version for version in range(found, target) if version not in MIGRATIONS]


def steps_between(found: int, target: int) -> list[str]:
    """Return every statement that takes a database from ``found`` to ``target``, in order."""
    return [sql for version in range(found, target) for sql in MIGRATIONS[version]]
