"""Discovery feed query logic (async — used by the API layer).

Builds the filterable, paginated, ranked product feed. Sorting defaults to
``current_trend_score`` (denormalized on products for exactly this fast path).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.product import Product


@dataclass
class FeedFilters:
    niches: list[str] | None = None
    min_price: float | None = None
    max_price: float | None = None
    supplier_countries: list[str] | None = None
    max_shipping_days: int | None = None
    min_trend_score: float | None = None
    sources: list[str] | None = None
    time_window: str | None = None
    max_competitors: int | None = None
    sort_by: str = "trendScore"
    page: int = 1
    page_size: int = 20


_SORT_COLUMNS = {
    "trendScore": Product.current_trend_score,
    "firstSeen": Product.first_seen_at,
    "margin": Product.current_estimated_margin,
}


def _apply_filters(stmt: Select[tuple[Product]], f: FeedFilters) -> Select[tuple[Product]]:
    if f.niches:
        stmt = stmt.where(Product.niche.in_(f.niches))
    if f.supplier_countries:
        stmt = stmt.where(Product.supplier_country.in_(f.supplier_countries))
    if f.max_shipping_days is not None:
        stmt = stmt.where(Product.estimated_shipping_days <= f.max_shipping_days)
    if f.min_trend_score is not None:
        stmt = stmt.where(Product.current_trend_score >= f.min_trend_score)
    return stmt


async def query_feed(
    db: AsyncSession, f: FeedFilters
) -> tuple[list[Product], int]:
    """Return (page_of_products, total_count)."""
    base = _apply_filters(select(Product), f)

    total = await db.scalar(
        _apply_filters(select(func.count()).select_from(Product), f)
    )

    sort_col = _SORT_COLUMNS.get(f.sort_by, Product.current_trend_score)
    page = max(1, f.page)
    page_size = max(1, min(100, f.page_size))

    stmt = (
        base.order_by(sort_col.desc().nulls_last())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all()), int(total or 0)


async def get_product(db: AsyncSession, product_id: uuid.UUID) -> Product | None:
    return await db.get(Product, product_id)
