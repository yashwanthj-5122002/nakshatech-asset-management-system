"""Add nullable custom response fields without changing existing records."""
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine


def ensure_bd_custom_response_schema(engine: Engine) -> None:
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(text("SET LOCAL lock_timeout = '15s'"))
            connection.execute(text("SELECT pg_advisory_xact_lock(20261125, 209)"))
        for table in ("bd_employee_prospects", "bd_employee_contact_activities"):
            inspector = inspect(connection)
            if inspector.has_table(table) and "custom_response" not in {
                column["name"] for column in inspector.get_columns(table)
            }:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN custom_response VARCHAR(100)"))
        inspector = inspect(connection)
        if inspector.has_table("bd_employee_prospects") and "source_other" not in {
            column["name"] for column in inspector.get_columns("bd_employee_prospects")
        }:
            connection.execute(text("ALTER TABLE bd_employee_prospects ADD COLUMN source_other VARCHAR(100)"))
