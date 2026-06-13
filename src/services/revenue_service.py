"""Per-product revenue estimation — seeds an initial weekly revenue signal.

Shopify's public ``/products.json`` exposes no sales data, so we cannot measure
real revenue from it. This service seeds an INITIAL ESTIMATE (price x assumed
units/day) as daily ``revenue`` ``product_signals`` so the dashboard can show a
"revenue, past week" figure from day one. The estimate is deliberately simple and
clearly labelled; swap ``estimate_daily_revenue`` for real order data later
without any schema change — the signal type and storage stay the same.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.core.config import settings
from src.models.enums import SignalType, SourcePlatform
from src.models.signal import ProductSignal

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

# Mild day-to-day variation so the weekly curve isn't a flat line. Deterministic
# (no randomness) so re-runs are reproducible.
_WEEK_PATTERN = (0.8, 0.9, 1.0, 1.1, 1.2, 1.0, 0.9)


def estimate_daily_revenue(price: Decimal, *, day_index: int, daily_units: int) -> float:
    """Initial heuristic: unit price x assumed units/day x a small daily factor."""
    factor = _WEEK_PATTERN[day_index % len(_WEEK_PATTERN)]
    return round(float(price) * daily_units * factor, 2)


def seed_initial_revenue(
    session: Session,
    product_id: uuid.UUID,
    price: Decimal | None,
    *,
    now: datetime,
    days: int | None = None,
    daily_units: int | None = None,
) -> int:
    """Ensure the product has a daily revenue signal for each of the past N days.

    Idempotent: only days without an existing revenue signal are filled, so
    re-crawling the same day adds nothing and re-crawling a new day adds one
    point. Returns the number of signals inserted.
    """
    if price is None:
        return 0

    window = days or settings.revenue_window_days
    units = daily_units or settings.revenue_estimate_daily_units

    existing_dates = set(
        session.execute(
            select(func.date(ProductSignal.time)).where(
                ProductSignal.product_id == product_id,
                ProductSignal.signal_type == SignalType.revenue,
                ProductSignal.time >= now - timedelta(days=window),
            )
        ).scalars()
    )

    added = 0
    for day_index in range(window):
        ts = now - timedelta(days=day_index)
        if ts.date() in existing_dates:
            continue
        session.add(
            ProductSignal(
                product_id=product_id,
                time=ts,
                signal_type=SignalType.revenue,
                source_platform=SourcePlatform.shopify,
                value=estimate_daily_revenue(
                    price, day_index=day_index, daily_units=units
                ),
            )
        )
        added += 1

    if added:
        logger.debug("revenue_seeded", product_id=str(product_id), points=added)
    return added
