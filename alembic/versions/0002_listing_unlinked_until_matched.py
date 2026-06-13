"""product_listings.product_id nullable (listing unlinked until matched)

Revision ID: 0002
Revises: 0001
Create Date: 2026-06-13

The data-quality gates ingest a listing FIRST and link it to a canonical
``products`` row LATER (the matcher's job). A freshly-ingested listing must
therefore be allowed to exist unlinked, so ``product_id`` becomes nullable.

The ``(source, source_native_id)`` partial unique index already exists from
0001, so it is unchanged here — that index is what makes the listing upsert
idempotent.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "product_listings",
        "product_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=True,
    )


def downgrade() -> None:
    # Will fail if any unlinked (NULL product_id) listings exist — link or delete
    # them before downgrading.
    op.alter_column(
        "product_listings",
        "product_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
