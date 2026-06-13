"""Canonical products (deduplicated across sources) and their per-source listings."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, Index, Numeric, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db import Base
from src.models.enums import SourcePlatform


class Product(Base):
    __tablename__ = "products"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    canonical_image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    canonical_title: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    niche: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), nullable=False
    )
    # Denormalized for fast feed sort; recomputed by the trend-score service.
    current_trend_score: Mapped[float] = mapped_column(
        index=True, nullable=False, server_default="0"
    )
    current_estimated_margin: Mapped[float | None] = mapped_column(nullable=True)
    supplier_country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    estimated_shipping_days: Mapped[int | None] = mapped_column(nullable=True)
    # Reference into Qdrant (Phase 3). Nullable until embeddings exist.
    embedding_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    listings: Mapped[list["ProductListing"]] = relationship(
        back_populates="product", cascade="all, delete-orphan"
    )


class ProductListing(Base):
    __tablename__ = "product_listings"

    # Idempotency guard, mirrored from migration 0001: one listing per
    # (source, native id). Partial so sources without a native id aren't forced
    # to collide on NULL (a NULL never conflicts in a UNIQUE index anyway).
    __table_args__ = (
        Index(
            "uq_listing_source_native",
            "source",
            "source_native_id",
            unique=True,
            postgresql_where=text("source_native_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    # Nullable: a freshly-ingested listing is UNLINKED until the matcher assigns
    # a canonical product (see src.services.matching_service). Was NOT NULL pre-0002.
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True, nullable=True
    )
    source: Mapped[SourcePlatform] = mapped_column(
        SAEnum(SourcePlatform, name="source_platform"), nullable=False
    )
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    source_native_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Shopify-only; nullable for amazon/aliexpress.
    store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="SET NULL"), nullable=True
    )
    price: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), nullable=False
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(nullable=True)

    product: Mapped[Product] = relationship(back_populates="listings")
