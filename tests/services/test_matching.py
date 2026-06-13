"""Canonical matcher tests — known-duplicate, known-distinct, and idempotency.

Runs against the real ephemeral migrated DB (``session_factory`` from conftest).
Encodes the two failure modes the matcher must avoid: false merges (distinct
products collapsed) and misses (one product split). Phase-1 deterministic rules:
merge only when normalized title AND category agree; otherwise create new.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from src.ingest.normalized import (
    NormalizedListing,
    NormalizedProduct,
    NormalizedStore,
)
from src.ingest.persistence import persist_batch
from src.models.enums import SourcePlatform
from src.services.matching_service import match_or_create

NOW = datetime(2026, 6, 13, 12, 0, tzinfo=timezone.utc)


def _prod(
    title: str,
    *,
    native_id: str,
    category: str | None = "Shoes",
    source: SourcePlatform = SourcePlatform.shopify,
) -> NormalizedProduct:
    return NormalizedProduct(
        source=source,
        source_native_id=native_id,
        canonical_title=title,
        canonical_image_url="https://img.example/x.jpg",
        category=category,
        supplier_country="US",
    )


def _product_count(session: Session) -> int:
    return session.execute(text("SELECT count(*) FROM products")).scalar_one()


def test_distinct_titles_create_separate_products(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as s:
        a = match_or_create(s, _prod("Wool Runner", native_id="1"))
        b = match_or_create(s, _prod("Tree Dasher", native_id="2"))
        s.commit()
        assert a != b
        assert _product_count(s) == 2


def test_same_title_and_category_merge_across_sources(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as s:
        a = match_or_create(
            s, _prod("Wool Runner", native_id="1", source=SourcePlatform.shopify)
        )
        # Different source + native id; same normalized title + category -> merge.
        b = match_or_create(
            s, _prod("WOOL RUNNER", native_id="999", source=SourcePlatform.amazon)
        )
        s.commit()
        assert a == b  # linked, not duplicated
        assert _product_count(s) == 1


def test_same_title_different_category_does_not_merge(
    session_factory: sessionmaker[Session],
) -> None:
    # Conservative: a single agreeing signal (title) is not enough to merge.
    with session_factory() as s:
        a = match_or_create(s, _prod("Wool Runner", native_id="1", category="Shoes"))
        b = match_or_create(s, _prod("Wool Runner", native_id="2", category="Socks"))
        s.commit()
        assert a != b
        assert _product_count(s) == 2


def test_existing_listing_reuses_its_product(
    session_factory: sessionmaker[Session],
) -> None:
    """Idempotency: a listing already linked keeps its product, even if a later
    candidate for the same (source, native_id) carries a different title."""
    store = NormalizedStore(domain="s.com", country="US", last_crawled_at=NOW)
    listing = NormalizedListing(
        source=SourcePlatform.shopify,
        source_native_id="1",
        source_url="https://s.com/products/x",
        price=Decimal("10.00"),
        currency="USD",
        store_domain="s.com",
        last_checked_at=NOW,
    )
    with session_factory() as s:
        persist_batch(s, store, [(_prod("Wool Runner", native_id="1"), listing)])
        s.commit()

    with session_factory() as s:
        original = s.execute(
            text("SELECT product_id FROM product_listings WHERE source_native_id='1'")
        ).scalar_one()
        # Same listing key, deliberately different title -> must reuse via step 1.
        reused = match_or_create(s, _prod("Totally Different Name", native_id="1"))
        s.commit()
        assert str(reused) == str(original)
        assert _product_count(s) == 1  # no new canonical product created
