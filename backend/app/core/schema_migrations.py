"""Small, repeatable, non-destructive ERP schema migrations.

The FastAPI and cPanel/Passenger startup paths both use initialize_application().
This runner applies compatible schema upgrades before the production checks.
Existing ownership and workflow history are preserved.
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

QUANTITY_MIGRATION_ID = "20261125_work_package_quantity_numeric_20_9"
_TABLE = "work_package_item_activities"
_COLUMN = "quantity_completed"
_EXPECTED = (20, 9)
_LEGACY = (18, 6)
_MAX_INTEGER_ABS_EXCLUSIVE = 100_000_000_000  # NUMERIC(20,9) has 11 integer digits.


def _classify_precision(precision: int | None, scale: int | None) -> str:
    if (precision, scale) == _EXPECTED:
        return "current"
    if (precision, scale) == _LEGACY:
        return "legacy"
    raise RuntimeError(
        "Unsupported schema for work_package_item_activities.quantity_completed: "
        f"NUMERIC({precision},{scale}); expected NUMERIC(18,6) or NUMERIC(20,9). "
        "No database values were changed."
    )


def _migrate_login_security(connection) -> None:
    # raiseerr=False: contract fakes for other migrations are not inspectable.
    inspector = inspect(connection, raiseerr=False)
    if inspector is None or not inspector.has_table("users"):
        return
    columns = {column["name"] for column in inspector.get_columns("users")}
    for name, sql_type in (
        ("failed_login_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("locked_until", "TIMESTAMP"),
        ("password_locked_at", "TIMESTAMP"),
    ):
        if name not in columns:
            connection.execute(text(f"ALTER TABLE users ADD COLUMN {name} {sql_type}"))


def _migrate_petty_cash_request_number(connection) -> None:
    """Upgrade the experimental request table without replacing its records."""
    inspector = inspect(connection, raiseerr=False)
    table = "petty_cash_requests"
    if inspector is None or not inspector.has_table(table):
        return

    columns = {column["name"]: column for column in inspector.get_columns(table)}
    column = columns.get("request_number")
    if column is None:
        connection.execute(text(
            "ALTER TABLE petty_cash_requests ADD COLUMN request_number VARCHAR(24)"
        ))
        logger.info("Added petty_cash_requests.request_number")
    elif not column["nullable"]:
        # New request numbers are derived from the generated primary key after
        # the insert, within the same transaction.
        if connection.dialect.name != "postgresql":
            raise RuntimeError("Legacy petty cash request_number is NOT NULL; contact the DBA before proceeding")
        connection.execute(text(
            "ALTER TABLE petty_cash_requests ALTER COLUMN request_number DROP NOT NULL"
        ))

    # Backfill only missing numbers; do not change any existing identifiers,
    # request amounts, approvals, releases, or ledger records.
    rows = connection.execute(text(
        "SELECT id, created_at FROM petty_cash_requests WHERE request_number IS NULL ORDER BY id"
    )).mappings().all()
    for row in rows:
        created_at = row["created_at"]
        if created_at is None:
            raise RuntimeError("Petty cash request has no creation date; migration cannot assign its number")
        year = created_at.year if hasattr(created_at, "year") else int(str(created_at)[:4])
        request_number = f"PCR-{year}-{row['id']:05d}"
        connection.execute(text(
            "UPDATE petty_cash_requests SET request_number = :number "
            "WHERE id = :id AND request_number IS NULL"
        ), {"number": request_number, "id": row["id"]})

    # Fresh installations already have the ORM's unique index. Only add one
    # to legacy installations which do not have an equivalent unique rule.
    inspector = inspect(connection)
    index_exists = any(
        index.get("unique") and index.get("column_names") == ["request_number"]
        and (index.get("dialect_options") or {}).get("postgresql_where") is None
        and (index.get("dialect_options") or {}).get("sqlite_where") is None
        for index in inspector.get_indexes(table)
    )
    constraint_exists = any(
        constraint.get("column_names") == ["request_number"]
        for constraint in inspector.get_unique_constraints(table)
    )
    if not (index_exists or constraint_exists):
        connection.execute(text(
            "CREATE UNIQUE INDEX uq_petty_cash_requests_request_number_compat "
            "ON petty_cash_requests (request_number)"
        ))
    if rows:
        logger.info("Backfilled %s missing petty cash request numbers", len(rows))


def run_startup_schema_migrations(engine: Engine) -> None:
    """Migrate a supported PostgreSQL schema once; safe to call per process.

    PostgreSQL advisory transaction lock serializes simultaneous startup workers.
    The engine.begin() transaction rolls back the change if *any* check fails.
    """
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            _migrate_login_security(connection)
            _migrate_petty_cash_request_number(connection)
            if inspect(connection).has_table("prj_business_projections"):
                columns = {c["name"] for c in inspect(connection).get_columns("prj_business_projections")}
                for name, sql_type in (
                    ("origin_role", "VARCHAR(30)"),
                    ("fx_rate_to_inr", "NUMERIC(28,12)"),
                    ("fx_updated_at", "DATETIME"),
                    ("fx_locked", "BOOLEAN NOT NULL DEFAULT FALSE"),
                    ("pm_estimation_completed_at", "DATETIME"),
                ):
                    if name not in columns:
                        connection.execute(text(f"ALTER TABLE prj_business_projections ADD COLUMN {name} {sql_type}"))
        return
    if engine.dialect.name != "postgresql":
        return

    with engine.begin() as connection:
        # Avoid blocking live transactions forever during deployment.
        connection.execute(text("SET LOCAL lock_timeout = '15s'"))
        connection.execute(text("SET LOCAL statement_timeout = '120s'"))
        connection.execute(text("SELECT pg_advisory_xact_lock(20261125, 209)"))
        _migrate_login_security(connection)
        _migrate_petty_cash_request_number(connection)

        if connection.execute(text("SELECT to_regclass('bd_employee_prospects')")).scalar_one() is not None:
            connection.execute(text("LOCK TABLE bd_employee_prospects IN SHARE ROW EXCLUSIVE MODE"))
            duplicate_groups = connection.execute(text("""
                SELECT count(*) FROM (
                    SELECT lower(trim(contact_email)) FROM bd_employee_prospects
                    WHERE contact_email IS NOT NULL AND trim(contact_email) <> ''
                    GROUP BY lower(trim(contact_email)) HAVING count(*) > 1
                ) duplicates
            """)).scalar_one()
            if duplicate_groups:
                logger.warning("Prospect email audit: %s duplicate groups; unique index deferred. Existing records preserved; registration checks remain active.", duplicate_groups)
            else:
                connection.execute(text("""
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_bd_prospect_normalized_email
                    ON bd_employee_prospects (lower(trim(contact_email)))
                    WHERE contact_email IS NOT NULL AND trim(contact_email) <> ''
                """))

        if connection.execute(text("SELECT to_regclass('management_client_intakes')")).scalar_one() is not None:
            connection.execute(text("ALTER TABLE management_client_intakes ADD COLUMN IF NOT EXISTS assigned_bd_user_id INTEGER REFERENCES users(id) ON DELETE RESTRICT"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_management_client_intakes_assigned_bd_user_id ON management_client_intakes (assigned_bd_user_id)"))
        if connection.execute(text("SELECT to_regclass('management_project_links')")).scalar_one() is not None:
            connection.execute(text("ALTER TABLE management_project_links ADD COLUMN IF NOT EXISTS bd_managed BOOLEAN NOT NULL DEFAULT FALSE"))

        if connection.execute(text("SELECT to_regclass('prj_business_projections')")).scalar_one() is not None:
            connection.execute(text("ALTER TABLE prj_business_projections ADD COLUMN IF NOT EXISTS origin_role VARCHAR(30)"))
            connection.execute(text("ALTER TABLE prj_business_projections ADD COLUMN IF NOT EXISTS fx_rate_to_inr NUMERIC(28,12)"))
            connection.execute(text("ALTER TABLE prj_business_projections ADD COLUMN IF NOT EXISTS fx_updated_at TIMESTAMP"))
            connection.execute(text("ALTER TABLE prj_business_projections ADD COLUMN IF NOT EXISTS fx_locked BOOLEAN NOT NULL DEFAULT FALSE"))
            connection.execute(text("ALTER TABLE prj_business_projections ADD COLUMN IF NOT EXISTS pm_estimation_completed_at TIMESTAMP"))

        column = connection.execute(
            text(
                """
                SELECT numeric_precision, numeric_scale
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'work_package_item_activities'
                  AND column_name = 'quantity_completed'
                """
            )
        ).mappings().one_or_none()

        if column is None:
            # The existing compatibility checks remain responsible for missing
            # tables/columns. Do not try to fabricate a table here.
            logger.warning("Skipping %s: column not found in current schema", QUANTITY_MIGRATION_ID)
            return

        state = _classify_precision(column["numeric_precision"], column["numeric_scale"])

        if state == "legacy":
            # NUMERIC(18,6) supports 12 integer digits, but NUMERIC(20,9)
            # supports only 11. Abort rather than truncate or lose data.
            overflow = connection.execute(
                text(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM work_package_item_activities
                        WHERE quantity_completed >= 100000000000
                           OR quantity_completed <= -100000000000
                    )
                    """
                )
            ).scalar_one()
            if overflow:
                raise RuntimeError(
                    "Unsafe precision migration: existing quantity_completed values "
                    "do not fit NUMERIC(20,9). Database unchanged; contact the DBA."
                )

            connection.execute(
                text(
                    """
                    ALTER TABLE work_package_item_activities
                    ALTER COLUMN quantity_completed TYPE NUMERIC(20,9)
                    USING quantity_completed::NUMERIC(20,9)
                    """
                )
            )
            logger.info("Safely migrated %s.%s to NUMERIC(20,9)", _TABLE, _COLUMN)
        else:
            logger.info("%s.%s is already NUMERIC(20,9)", _TABLE, _COLUMN)

        # Re-read actual database metadata rather than trusting the ALTER statement.
        verified = connection.execute(
            text(
                """
                SELECT numeric_precision, numeric_scale
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'work_package_item_activities'
                  AND column_name = 'quantity_completed'
                """
            )
        ).mappings().one_or_none()
        if verified is None or (
            verified["numeric_precision"], verified["numeric_scale"]
        ) != _EXPECTED:
            raise RuntimeError("Quantity precision verification failed; transaction rolled back")

        # A lightweight audit trail, committed together with the migration.
        connection.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS naksha_schema_migrations (
                    migration_id VARCHAR(160) PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO naksha_schema_migrations (migration_id)
                VALUES (:migration_id)
                ON CONFLICT (migration_id) DO NOTHING
                """
            ),
            {"migration_id": QUANTITY_MIGRATION_ID},
        )
