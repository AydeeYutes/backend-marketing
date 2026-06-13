"""Test config. Sets required env BEFORE any `src` import so Settings validates."""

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
