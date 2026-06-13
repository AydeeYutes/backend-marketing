"""Shopify (and other) storefronts discovered during crawling."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Integer, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db import Base


class Store(Base):
    __tablename__ = "stores"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    domain: Mapped[str] = mapped_column(
        String(255), unique=True, index=True, nullable=False
    )
    theme: Mapped[str | None] = mapped_column(String(255), nullable=True)
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    estimated_monthly_traffic: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), nullable=False
    )
    last_crawled_at: Mapped[datetime | None] = mapped_column(nullable=True)
