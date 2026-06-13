"""Watchlist request/response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from src.schemas.common import CamelModel
from src.schemas.product import ProductSummary


class WatchlistCreate(CamelModel):
    product_id: uuid.UUID
    alert_config: dict[str, Any] = Field(default_factory=dict)


class WatchlistUpdate(CamelModel):
    alert_config: dict[str, Any]


class WatchlistItemOut(CamelModel):
    id: uuid.UUID
    product_id: uuid.UUID
    created_at: datetime
    alert_config: dict[str, Any]
    product: ProductSummary | None = None
