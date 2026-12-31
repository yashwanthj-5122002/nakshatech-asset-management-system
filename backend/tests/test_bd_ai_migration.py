"""Upgrade + rollback verification for the additive BD AI workspace migration.

The dated SQL files follow the repository convention (``BEGIN`` /
``pg_advisory_xact_lock`` / ``COMMIT``, ``public.`` schema prefix, Postgres
``SERIAL`` and ``::json`` literals). This test executes the real files:

* always against an isolated in-memory SQLite database (PostgreSQL-only
  syntax is normalised first, nothing else is changed),
* additionally against a real PostgreSQL database when ``TEST_POSTGRES_URL``
  is configured, inside a throw-away schema.
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

os.environ.setdefault(
    "TOTP_ENCRYPTION_KEY",
    "bd-ai-migration-totp-secret-32-char",
)

MIGRATIONS_DIR = BACKEND_ROOT / "migrations"
UPGRADE_SQL = MIGRATIONS_DIR / "20261223_bd_ai_workspace.sql"
ROLLBACK_SQL = MIGRATIONS_DIR / "20261223_bd_ai_workspace_rollback.sql"

NEW_TABLES = (
    "bd_ai_workspaces",
    "bd_ai_workspace_participants",
    "bd_ai_recommendation_versions",
    "bd_ai_messages",
    "bd_ai_documents",
    "bd_ai_document_extractions",
    "bd_department_capabilities",
)

# Tables the new schema references. They must survive the rollback intact.
STUB_TABLES = (
    "users",
    "finance_clients",
    "finance_projects",
    "bd_ai_submissions",
)

STUB_DDL = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    email TEXT,
    full_name TEXT,
    role TEXT
);
CREATE TABLE finance_clients (
    id INTEGER PRIMARY KEY,
    name TEXT
);
CREATE TABLE finance_projects (
    id INTEGER PRIMARY KEY,
    name TEXT
);
CREATE TABLE bd_ai_submissions (
    id INTEGER PRIMARY KEY,
    status TEXT
);
"""

STUB_DATA = [
    "INSERT INTO users (id, email, full_name, role) "
    "VALUES (1, 'bd@nakshatech.com', 'BD', 'bd')",
    "INSERT INTO finance_clients (id, name) VALUES (3, 'Acme Infra')",
    "INSERT INTO finance_projects (id, name) VALUES (4, 'ACM-2026-014')",
    "INSERT INTO bd_ai_submissions (id, status) VALUES (7, 'approved')",
]

WORKSPACE_COLUMNS = {
    "id",
    "title",
    "client_name",
    "project_reference",
    "department_code",
    "requirements_text",
    "client_id",
    "project_id",
    "owner_user_id",
    "submission_id",
    "ai_consent",
    "current_version",
    "created_at",
    "updated_at",
}

VERSION_COLUMNS = {
    "id",
    "workspace_id",
    "version_number",
    "source",
    "analysis",
    "remarks",
    "parent_version_id",
    "created_by_id",
    "created_at",
}

EXTRACTION_COLUMNS = {
    "document_id",
    "status",
    "extracted_text",
    "structure",
    "warnings",
    "char_count",
    "error",
    "extracted_at",
}

CAPABILITY_LIST_FIELDS = (
    "services",
    "technical_expertise",
    "supported_input_data",
    "supported_output_formats",
    "software_capabilities",
    "equipment_capabilities",
    "processing_capabilities",
    "deliverables",
    "technical_limitations",
    "dependencies",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _to_sqlite(sql: str) -> str:
    """Normalise PostgreSQL-only syntax without altering the schema."""

    sql = re.sub(
        r"^\s*SELECT\s+pg_advisory_xact_lock\([^;]*\);\s*$",
        "",
        sql,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    sql = re.sub(
        r"^\s*SET\s+LOCAL\s+lock_timeout\s*=\s*'[^']*';\s*$",
        "",
        sql,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    sql = sql.replace("public.", "")
    sql = sql.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    sql = sql.replace("'[]'::json", "'[]'")
    return sql


def _to_schema(sql: str, schema: str) -> str:
    """Re-point every ``public.`` reference at a throw-away schema."""

    return sql.replace("public.", f'"{schema}".')


def _statements(sql: str) -> list[str]:
    """Split a script into executable statements (comment lines removed)."""

    kept = [
        line
        for line in sql.splitlines()
        if not line.strip().startswith("--")
    ]
    return [
        chunk.strip()
        for chunk in "\n".join(kept).split(";")
        if chunk.strip()
    ]


# --------------------------------------------------
# SQLite: upgrade + rollback
# --------------------------------------------------

def _verify_sqlite() -> None:
    connection = sqlite3.connect(":memory:")
    connection.executescript(STUB_DDL)

    for statement in STUB_DATA:
        connection.execute(statement)
    connection.commit()

    upgrade_sql = _read(UPGRADE_SQL)
    rollback_sql = _read(ROLLBACK_SQL)

    # The upgrade must be purely additive: no destructive statements.
    upgrade_upper = upgrade_sql.upper()
    assert "ALTER TABLE" not in upgrade_upper
    assert "DROP TABLE" not in upgrade_upper
    assert "TRUNCATE" not in upgrade_upper
    assert "DELETE FROM" not in upgrade_upper
    assert "UPDATE " not in upgrade_upper

    # Running the upgrade twice must stay harmless (IF NOT EXISTS).
    for _ in range(2):
        connection.executescript(_to_sqlite(upgrade_sql))

    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }

    for table in NEW_TABLES:
        assert table in tables, f"{table} was not created by the migration"

    for table in STUB_TABLES:
        assert table in tables

    def columns(table: str) -> set[str]:
        return {
            row[1]
            for row in connection.execute(f"PRAGMA table_info({table})")
        }

    def schema_sql(table: str) -> str:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = ?", (table,)
        ).fetchone()
        return row[0] if row else ""

    assert WORKSPACE_COLUMNS <= columns("bd_ai_workspaces")
    assert VERSION_COLUMNS <= columns("bd_ai_recommendation_versions")
    assert EXTRACTION_COLUMNS <= columns("bd_ai_document_extractions")

    capability_columns = columns("bd_department_capabilities")
    for field in CAPABILITY_LIST_FIELDS:
        assert field in capability_columns, f"{field} column is missing"

    # Constraints and indexes come from the SQL file itself.
    assert "ck_bd_ai_workspace_current_version" in schema_sql(
        "bd_ai_workspaces"
    )

    version_ddl = schema_sql("bd_ai_recommendation_versions")
    assert "ck_bd_ai_recommendation_source" in version_ddl
    assert "uq_bd_ai_workspace_recommendation_version" in version_ddl

    message_ddl = schema_sql("bd_ai_messages")
    assert "ck_bd_ai_message_sender_type" in message_ddl
    assert "ck_bd_ai_message_kind" in message_ddl

    assert "ck_bd_ai_document_status" in schema_sql("bd_ai_documents")
    assert "ck_bd_ai_extraction_status" in schema_sql(
        "bd_ai_document_extractions"
    )
    assert "ck_bd_ai_workspace_participant_role" in schema_sql(
        "bd_ai_workspace_participants"
    )

    indexes = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        )
    }
    assert "ix_bd_ai_messages_workspace_order" in indexes
    assert "ix_bd_ai_workspaces_owner_updated" in indexes
    assert "ix_bd_department_capabilities_is_active" in indexes

    # Business constraints are enforced, not merely declared.
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO bd_ai_workspaces "
            "(title, client_name, project_reference, requirements_text,"
            " owner_user_id, ai_consent, current_version,"
            " created_at, updated_at) "
            "VALUES ('t', 'c', 'p', 'r', 1, 1, -1, "
            "'2026-01-01', '2026-01-01')"
        )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO bd_ai_recommendation_versions "
            "(workspace_id, version_number, source, analysis, created_at) "
            "VALUES (1, 1, 'consultant', '{}', '2026-01-01')"
        )

    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO bd_ai_messages "
            "(workspace_id, sender_type, kind, content, created_at) "
            "VALUES (1, 'employee', 'gossip', 'x', '2026-01-01')"
        )

    # Foreign keys point at the real tables.
    connection.execute(
        "INSERT INTO bd_ai_workspaces "
        "(title, client_name, project_reference, requirements_text,"
        " owner_user_id, ai_consent, current_version,"
        " created_at, updated_at) "
        "VALUES ('t', 'c', 'p', 'r', 1, 1, 0, '2026-01-01', '2026-01-01')"
    )
    connection.commit()

    # --- rollback ---
    connection.executescript(_to_sqlite(rollback_sql))

    remaining = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }

    for table in NEW_TABLES:
        assert table not in remaining, f"{table} survived the rollback"

    for table in STUB_TABLES:
        assert table in remaining, f"{table} was dropped by the rollback"

    assert connection.execute(
        "SELECT email, role FROM users WHERE id = 1"
    ).fetchone() == ("bd@nakshatech.com", "bd")
    assert connection.execute(
        "SELECT name FROM finance_clients WHERE id = 3"
    ).fetchone() == ("Acme Infra",)
    assert connection.execute(
        "SELECT name FROM finance_projects WHERE id = 4"
    ).fetchone() == ("ACM-2026-014",)
    assert connection.execute(
        "SELECT status FROM bd_ai_submissions WHERE id = 7"
    ).fetchone() == ("approved",)

    # The rollback must only drop the seven additive tables.
    rollback_source = _read(ROLLBACK_SQL).upper()
    assert "ALTER TABLE" not in rollback_source
    assert "TRUNCATE" not in rollback_source
    for table in STUB_TABLES:
        assert f"DROP TABLE IF EXISTS {table}" not in rollback_source

    connection.close()


# --------------------------------------------------
# Optional PostgreSQL verification (same files, real engine)
# --------------------------------------------------

def _verify_postgres() -> None:
    url = os.environ.get("TEST_POSTGRES_URL", "").strip()
    if not url:
        return

    schema = f"bd_ai_mig_{uuid.uuid4().hex[:12]}"
    engine = create_engine(url)

    def run(script: str) -> None:
        with engine.begin() as connection:
            connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            for statement in _statements(script):
                if statement.upper() in {"BEGIN", "COMMIT"}:
                    continue
                connection.execute(text(statement))

    def tables() -> set[str]:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = :schema"
                ),
                {"schema": schema},
            )
            return {row[0] for row in rows}

    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))

        run(STUB_DDL)
        for statement in STUB_DATA:
            run(statement)

        upgrade_sql = _to_schema(_read(UPGRADE_SQL), schema)
        rollback_sql = _to_schema(_read(ROLLBACK_SQL), schema)

        # The upgrade must be purely additive.
        upgrade_upper = upgrade_sql.upper()
        assert "ALTER TABLE" not in upgrade_upper
        assert "DROP TABLE" not in upgrade_upper
        assert "DELETE FROM" not in upgrade_upper

        run(upgrade_sql)
        run(upgrade_sql)  # idempotent

        created = tables()
        for table in NEW_TABLES:
            assert table in created, f"{table} missing after PostgreSQL upgrade"
        for table in STUB_TABLES:
            assert table in created

        run(rollback_sql)

        after = tables()
        for table in NEW_TABLES:
            assert table not in after, f"{table} survived the rollback"
        for table in STUB_TABLES:
            assert table in after, f"{table} was dropped by the rollback"

        with engine.connect() as connection:
            email = connection.execute(
                text(
                    f'SELECT email FROM "{schema}".users WHERE id = 1'
                )
            ).scalar()
        assert email == "bd@nakshatech.com"

    finally:
        with engine.begin() as connection:
            connection.execute(
                text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            )
        engine.dispose()


def test_migration_upgrade_and_rollback():
    """Execute the dated SQL upgrade and rollback end to end.

    SQLite always runs; PostgreSQL runs too when ``TEST_POSTGRES_URL``
    points at a reachable database.
    """

    _verify_sqlite()
    _verify_postgres()
