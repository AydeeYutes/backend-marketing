"""Create the test database if it doesn't exist (idempotent).

Run before pytest by the ``tests`` compose service so integration tests have an
isolated database to build their schema in — separate from dev/prod data. The
Shopify contract test additionally spins up its own per-run ephemeral databases;
this just guarantees the base test DB named in ``SYNC_DATABASE_URL`` exists.
"""

from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from src.core.config import settings


def main() -> None:
    url = make_url(settings.sync_database_url)
    dbname = url.database
    if not dbname:
        raise SystemExit("SYNC_DATABASE_URL has no database name")

    # Connect to the always-present maintenance DB to issue CREATE DATABASE.
    admin = create_engine(
        url.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": dbname}
        ).scalar()
        if exists:
            print(f"test database {dbname!r} already exists")
        else:
            conn.execute(text(f'CREATE DATABASE "{dbname}"'))
            print(f"created test database {dbname!r}")
    admin.dispose()


if __name__ == "__main__":
    main()
