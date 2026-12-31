from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
import pytest

from app.core.schema_migrations import run_startup_schema_migrations


def test_petty_cash_legacy_table_is_upgraded_and_existing_requests_survive():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(text(
                "CREATE TABLE petty_cash_requests (id INTEGER PRIMARY KEY, "
                "created_at DATETIME NOT NULL, amount_paise INTEGER NOT NULL, status VARCHAR(24))"
            ))
            connection.execute(text(
                "INSERT INTO petty_cash_requests VALUES "
                "(7, '2025-01-01 10:00:00', 12345, 'approved'), "
                "(123456, '2026-12-30 15:00:00', 67890, 'released')"
            ))
        run_startup_schema_migrations(engine)
        run_startup_schema_migrations(engine)

        with engine.begin() as connection:
            rows = connection.execute(text(
                "SELECT id, request_number, amount_paise, status "
                "FROM petty_cash_requests ORDER BY id"
            )).all()
            assert rows == [
                (7, "PCR-2025-00007", 12345, "approved"),
                (123456, "PCR-2026-123456", 67890, "released"),
            ]
            column = next(c for c in inspect(connection).get_columns("petty_cash_requests")
                          if c["name"] == "request_number")
            assert column["nullable"] is True

        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(text(
                    "INSERT INTO petty_cash_requests "
                    "(id, created_at, amount_paise, status, request_number) "
                    "VALUES (8, '2026-12-30 15:00:00', 100, 'pending_approval', 'PCR-2025-00007')"
                ))
    finally:
        engine.dispose()


def test_petty_cash_current_schema_retains_existing_request_numbers():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(text(
                "CREATE TABLE petty_cash_requests (id INTEGER PRIMARY KEY, "
                "created_at DATETIME NOT NULL, request_number VARCHAR(24) UNIQUE)"
            ))
            connection.execute(text(
                "INSERT INTO petty_cash_requests VALUES "
                "(1, '2026-12-30 15:00:00', 'PCR-existing'), "
                "(2, '2026-12-30 15:00:00', NULL)"
            ))
        run_startup_schema_migrations(engine)
        run_startup_schema_migrations(engine)
        with engine.begin() as connection:
            assert connection.execute(text(
                "SELECT id, request_number FROM petty_cash_requests ORDER BY id"
            )).all() == [(1, "PCR-existing"), (2, "PCR-2026-00002")]
    finally:
        engine.dispose()
