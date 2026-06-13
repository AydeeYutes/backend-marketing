"""Revenue-estimate seeding tests — initial weekly value + idempotency.

The estimate is a placeholder until real sales data is wired in; what must hold
is that seeding is deterministic and idempotent (one signal per day, no
duplicates on re-crawl). Runs against the real ephemeral migrated DB.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from src.models.product import Product
from src.services.revenue_service import estimate_daily_revenue, seed_initial_revenue

NOW = datetime(2026, 6, 13, 12, 0, tzinfo=timezone.utc)


def _make_product(session: Session) -> uuid.UUID:
    product = Product(
        canonical_title="Test Product",
        canonical_image_url=None,
        category="C",
        niche="C",
        supplier_country="US",
    )
    session.add(product)
    session.flush()
    return product.id


def _revenue_count(session: Session, product_id: uuid.UUID) -> int:
    return session.execute(
        text(
            "SELECT count(*) FROM product_signals "
            "WHERE product_id = :p AND signal_type = 'revenue'"
        ),
        {"p": str(product_id)},
    ).scalar_one()


def test_estimate_uses_price_units_and_daily_pattern() -> None:
    # pattern[2] == 1.0 -> 10.00 * 5 * 1.0
    assert estimate_daily_revenue(Decimal("10.00"), day_index=2, daily_units=5) == 50.0


def test_seed_creates_one_signal_per_day(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as s:
        pid = _make_product(s)
        added = seed_initial_revenue(s, pid, Decimal("10.00"), now=NOW, days=7)
        s.commit()
        assert added == 7
        assert _revenue_count(s, pid) == 7


def test_seed_is_idempotent_for_the_same_window(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as s:
        pid = _make_product(s)
        seed_initial_revenue(s, pid, Decimal("10.00"), now=NOW, days=7)
        s.commit()
    with session_factory() as s:
        again = seed_initial_revenue(s, pid, Decimal("10.00"), now=NOW, days=7)
        s.commit()
        assert again == 0  # every day already has a signal
        assert _revenue_count(s, pid) == 7


def test_seed_noop_without_price(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as s:
        pid = _make_product(s)
        assert seed_initial_revenue(s, pid, None, now=NOW) == 0
        s.commit()
        assert _revenue_count(s, pid) == 0
