"""Trend-score recomputation tasks (sync DB).

* ``recompute_product_scores`` — recompute a specific set of products (called by
  the crawler after ingest, and on-demand from the API for viewed products).
* ``recompute_active_trend_scores`` — beat job every 6h: recompute any product
  with a signal change in the last 24h.

Scoring math itself is in services.trend_score_service (pure + unit-tested).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from src.core.db import sync_session_scope
from src.core.logging import get_logger
from src.models.product import Product
from src.models.signal import ProductSignal
from src.services.trend_score_service import (
    SignalPoint,
    compute_trend_score,
)
from src.workers.celery_app import celery_app

logger = get_logger(__name__)

_SCORE_WINDOW_DAYS = 7


def _recompute_one(session: object, product_id: uuid.UUID, now: datetime) -> float:
    cutoff = now - timedelta(days=_SCORE_WINDOW_DAYS)
    rows = session.execute(  # type: ignore[attr-defined]
        select(ProductSignal).where(
            ProductSignal.product_id == product_id,
            ProductSignal.time >= cutoff,
        )
    ).scalars().all()

    signals = [
        SignalPoint(time=r.time, signal_type=r.signal_type, value=r.value)
        for r in rows
    ]
    active_sources = {r.source_platform for r in rows if r.source_platform}
    result = compute_trend_score(
        signals, now, active_source_count=len(active_sources)
    )

    product = session.get(Product, product_id)  # type: ignore[attr-defined]
    if product is not None:
        product.current_trend_score = result.trend_score
    return result.trend_score


@celery_app.task(name="src.workers.score_tasks.recompute_product_scores")
def recompute_product_scores(product_ids: list[str]) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    updated = 0
    with sync_session_scope() as session:
        for pid in product_ids:
            _recompute_one(session, uuid.UUID(pid), now)
            updated += 1
    logger.info("scores_recomputed", count=updated)
    return {"updated": updated}


@celery_app.task(name="src.workers.score_tasks.recompute_active_trend_scores")
def recompute_active_trend_scores() -> dict[str, int]:
    """Beat job: recompute products with any signal change in the last 24h."""
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=24)
    with sync_session_scope() as session:
        active_ids = (
            session.execute(  # type: ignore[attr-defined]
                select(ProductSignal.product_id)
                .where(ProductSignal.time >= since)
                .distinct()
            )
            .scalars()
            .all()
        )
        for pid in active_ids:
            _recompute_one(session, pid, now)
    logger.info("active_scores_recomputed", count=len(active_ids))
    return {"updated": len(active_ids)}
