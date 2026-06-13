"""Product / discovery response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import Field

from src.schemas.common import CamelModel, Money


class ProductSummary(CamelModel):
    """Item shape in the discovery feed."""

    id: uuid.UUID
    canonical_title: str
    canonical_image_url: str | None = None
    category: str | None = None
    niche: str | None = None
    trend_score: float
    estimated_margin: float | None = None
    supplier_country: str | None = None
    estimated_shipping_days: int | None = None
    price: Money | None = None
    first_seen_at: datetime


class ProductDetail(ProductSummary):
    """Single-product detail."""

    source_count: int = 0
    sources: list[str] = Field(default_factory=list)


class ScoreComponent(CamelModel):
    key: str
    weight: float
    raw_score: float          # 0-100 normalized component
    weighted_contribution: float


class ScoreBreakdown(CamelModel):
    """Transparency endpoint — explains why a product ranked where it did."""

    product_id: uuid.UUID
    trend_score: float
    components: list[ScoreComponent]
    computed_at: datetime
