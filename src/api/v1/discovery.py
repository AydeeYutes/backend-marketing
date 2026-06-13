"""Discovery endpoints — the Phase 1 headline deliverable.

GET /api/v1/discovery/feed
GET /api/v1/discovery/products/{id}
GET /api/v1/discovery/products/{id}/score-breakdown
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from src.api.deps import CurrentUser, DbSession
from src.core.errors import NotFoundError
from src.models.product import ProductListing
from src.models.signal import ProductSignal
from src.schemas.common import Money, Paginated
from src.schemas.product import (
    ProductDetail,
    ProductSummary,
    ScoreBreakdown,
    ScoreComponent,
)
from src.services.discovery_service import FeedFilters, get_product, query_feed
from src.services.trend_score_service import (
    COMPONENT_KEYS,
    SignalPoint,
    compute_trend_score,
)
from src.core.config import settings

router = APIRouter(prefix="/discovery", tags=["discovery"])


def _to_summary(product: object) -> ProductSummary:
    p = product  # SQLAlchemy Product
    price = None
    return ProductSummary(
        id=p.id,  # type: ignore[attr-defined]
        canonical_title=p.canonical_title,  # type: ignore[attr-defined]
        canonical_image_url=p.canonical_image_url,  # type: ignore[attr-defined]
        category=p.category,  # type: ignore[attr-defined]
        niche=p.niche,  # type: ignore[attr-defined]
        trend_score=p.current_trend_score,  # type: ignore[attr-defined]
        estimated_margin=p.current_estimated_margin,  # type: ignore[attr-defined]
        supplier_country=p.supplier_country,  # type: ignore[attr-defined]
        estimated_shipping_days=p.estimated_shipping_days,  # type: ignore[attr-defined]
        price=price,
        first_seen_at=p.first_seen_at,  # type: ignore[attr-defined]
    )


@router.get("/feed", response_model=Paginated[ProductSummary])
async def discovery_feed(
    _user: CurrentUser,
    db: DbSession,
    niches: Annotated[list[str] | None, Query()] = None,
    minPrice: float | None = None,
    maxPrice: float | None = None,
    supplierCountries: Annotated[list[str] | None, Query()] = None,
    maxShippingDays: int | None = None,
    minTrendScore: float | None = None,
    sources: Annotated[list[str] | None, Query()] = None,
    timeWindow: str | None = None,
    maxCompetitors: int | None = None,
    sortBy: str = "trendScore",
    page: int = 1,
) -> Paginated[ProductSummary]:
    filters = FeedFilters(
        niches=niches,
        min_price=minPrice,
        max_price=maxPrice,
        supplier_countries=supplierCountries,
        max_shipping_days=maxShippingDays,
        min_trend_score=minTrendScore,
        sources=sources,
        time_window=timeWindow,
        max_competitors=maxCompetitors,
        sort_by=sortBy,
        page=page,
    )
    products, total = await query_feed(db, filters)
    return Paginated[ProductSummary](
        items=[_to_summary(p) for p in products],
        total=total,
        page=max(1, page),
        page_size=filters.page_size,
    )


@router.get("/products/{product_id}", response_model=ProductDetail)
async def product_detail(
    product_id: uuid.UUID, _user: CurrentUser, db: DbSession
) -> ProductDetail:
    product = await get_product(db, product_id)
    if product is None:
        raise NotFoundError("Product not found.")

    listings = (
        await db.execute(
            select(ProductListing).where(ProductListing.product_id == product_id)
        )
    ).scalars().all()
    sources = sorted({listing.source.value for listing in listings})

    summary = _to_summary(product)
    return ProductDetail(
        **summary.model_dump(),
        source_count=len(sources),
        sources=sources,
    )


@router.get(
    "/products/{product_id}/score-breakdown", response_model=ScoreBreakdown
)
async def score_breakdown(
    product_id: uuid.UUID, _user: CurrentUser, db: DbSession
) -> ScoreBreakdown:
    """Transparency endpoint — recomputes live and returns per-component detail."""
    product = await get_product(db, product_id)
    if product is None:
        raise NotFoundError("Product not found.")

    rows = (
        await db.execute(
            select(ProductSignal).where(ProductSignal.product_id == product_id)
        )
    ).scalars().all()

    now = datetime.now(timezone.utc)
    signals = [
        SignalPoint(time=r.time, signal_type=r.signal_type, value=r.value)
        for r in rows
    ]
    active_sources = {r.source_platform for r in rows if r.source_platform}
    result = compute_trend_score(
        signals, now, active_source_count=len(active_sources)
    )

    weights = settings.trend_weights
    components = [
        ScoreComponent(
            key=key,
            weight=weights.get(key, 0.0),
            raw_score=result.components[key],
            weighted_contribution=result.weighted[key],
        )
        for key in COMPONENT_KEYS
    ]
    return ScoreBreakdown(
        product_id=product_id,
        trend_score=result.trend_score,
        components=components,
        computed_at=now,
    )
