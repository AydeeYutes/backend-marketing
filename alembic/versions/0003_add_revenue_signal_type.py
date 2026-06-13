"""add 'revenue' value to the signal_type enum

Revision ID: 0003
Revises: 0002
Create Date: 2026-06-13

Estimated weekly revenue is stored as daily ``product_signals`` rows of a new
``revenue`` signal type. PostgreSQL enum values are added with ALTER TYPE ...
ADD VALUE (idempotent via IF NOT EXISTS).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TYPE signal_type ADD VALUE IF NOT EXISTS 'revenue'")


def downgrade() -> None:
    # PostgreSQL cannot DROP a value from an enum. Removing it would require
    # recreating the type and rewriting every dependent column — out of scope for
    # a downgrade; the unused value is harmless.
    pass
