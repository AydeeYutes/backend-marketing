"""Time-series signals — the TimescaleDB hypertable that feeds the trend score.

TimescaleDB constraints baked into this design:
* The partition column (``time``) is part of the primary key — Timescale requires
  it in every unique index.
* ``product_signals`` may hold an FK *to* ``products`` (a plain table) — fine.
* NOTHING may FK *into* this table. Do not add a relationship that other tables
  reference by FK.

The table -> hypertable conversion + compression/retention policies live in the
Alembic migration, not here.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Enum as SAEnum
from sqlalchemy import Float, ForeignKey, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db import Base
from src.models.enums import SignalType, SourcePlatform


class ProductSignal(Base):
    __tablename__ = "product_signals"

    # Composite PK: surrogate id + partition column (time).
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    time: Mapped[datetime] = mapped_column(
        primary_key=True,
        server_default=func.now(),
        index=True,
        nullable=False,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=False
    )
    signal_type: Mapped[SignalType] = mapped_column(
        SAEnum(SignalType, name="signal_type"), nullable=False
    )
    source_platform: Mapped[SourcePlatform | None] = mapped_column(
        SAEnum(SourcePlatform, name="source_platform"), nullable=True
    )
    value: Mapped[float] = mapped_column(Float, nullable=False)
