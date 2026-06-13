"""Shared test config + fixtures.

Sets required env BEFORE any ``src`` import so Settings validates, then exposes
the ephemeral-migrated-database fixtures used by the DB-backed tests (the Shopify
contract test and the matching test). Both run against a REAL Postgres created +
migrated per session and dropped at teardown — never mocks — so idempotency and
matching assertions are meaningful. They skip when no Postgres is reachable.
"""

from __future__ import annotations

import os

# Provide required settings so importing src.core.config never fails in CI/local.
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://ecom:ecom@localhost:5432/ecom_test"
)
os.environ.setdefault(
    "SYNC_DATABASE_URL", "postgresql+psycopg://ecom:ecom@localhost:5432/ecom_test"
)
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("CLERK_AUTHORIZED_PARTIES", "http://localhost:3000")

import uuid  # noqa: E402
from collections.abc import Iterator  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from src.core.config import settings  # noqa: E402


def _server_reachable() -> bool:
    try:
        engine = create_engine(settings.sync_database_url)
        with engine.connect():
            pass
        engine.dispose()
        return True
    except Exception:  # noqa: BLE001 - reachability probe must never hard-fail
        return False


@pytest.fixture(scope="session")
def migrated_db_url() -> Iterator[str]:
    """Create a throwaway DB, run ``alembic upgrade head``, drop it at teardown."""
    if not _server_reachable():
        pytest.skip("No Postgres reachable for DB-backed test.")

    base = make_url(settings.sync_database_url)
    dbname = f"ecom_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(
        base.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{dbname}"'))

    test_url = base.set(database=dbname)
    original = settings.sync_database_url
    # alembic/env.py reads settings.sync_database_url; point it at the temp DB.
    settings.sync_database_url = test_url.render_as_string(hide_password=False)
    try:
        command.upgrade(Config("alembic.ini"), "head")
        yield settings.sync_database_url
    finally:
        settings.sync_database_url = original
        with admin.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :d AND pid <> pg_backend_pid()"
                ),
                {"d": dbname},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{dbname}"'))
        admin.dispose()


@pytest.fixture
def session_factory(migrated_db_url: str) -> Iterator[sessionmaker[Session]]:
    """A sessionmaker on the migrated DB, with canonical tables truncated first."""
    engine = create_engine(migrated_db_url)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    with maker() as session:
        session.execute(
            text(
                "TRUNCATE product_listings, products, stores "
                "RESTART IDENTITY CASCADE"
            )
        )
        session.commit()
    yield maker
    engine.dispose()
