"""Idempotent persistence — the third gate.

Source-agnostic upserts that turn normalized rows into canonical rows using
PostgreSQL ``INSERT ... ON CONFLICT`` (never a blind insert):

* stores      -> conflict on ``domain``
* listings    -> conflict on the partial unique index ``(source, source_native_id)``

Re-running the same batch changes zero row counts: existing rows are UPDATEd
(refreshing price/currency/``last_*`` timestamps) instead of duplicated. This is
the rule that kills duplicates-on-retry.

The matcher seam is wired here but the link is never *overwritten*: once a
listing is linked to a canonical product, re-ingestion preserves that link.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal

import structlog
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.ingest.normalized import (
    NormalizedListing,
    NormalizedProduct,
    NormalizedStore,
)
from src.models.product import ProductListing
from src.models.store import Store
from src.services.matching_service import match_or_create

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class PersistResult:
    store_id: uuid.UUID
    listings_upserted: int
    # (canonical product id, listing price) for downstream steps (e.g. revenue).
    product_prices: list[tuple[uuid.UUID, Decimal | None]] = field(default_factory=list)


def upsert_store(session: Session, store: NormalizedStore) -> uuid.UUID:
    """Insert-or-update a store on ``domain``; return its id.

    ``country`` is COALESCEd so a later crawl that can't read country doesn't wipe
    a value an earlier crawl captured.
    """
    base = pg_insert(Store).values(
        domain=store.domain,
        country=store.country,
        last_crawled_at=store.last_crawled_at,
    )
    stmt = base.on_conflict_do_update(
        index_elements=["domain"],
        set_={
            "country": func.coalesce(base.excluded.country, Store.country),
            "last_crawled_at": base.excluded.last_crawled_at,
        },
    ).returning(Store.id)
    store_id: uuid.UUID = session.execute(stmt).scalar_one()
    return store_id


def upsert_listing(
    session: Session,
    listing: NormalizedListing,
    *,
    store_id: uuid.UUID | None,
    product_id: uuid.UUID | None,
) -> uuid.UUID:
    """Insert-or-update a listing on ``(source, source_native_id)``; return its id.

    On UPDATE we refresh the mutable fields (price/currency/store/last_checked)
    but deliberately do NOT touch ``first_seen_at`` (DB default on first insert)
    and KEEP any existing ``product_id`` link — ``coalesce(existing, new)`` means
    a match, once made, survives re-ingestion.
    """
    base = pg_insert(ProductListing).values(
        product_id=product_id,
        source=listing.source,
        source_url=listing.source_url,
        source_native_id=listing.source_native_id,
        store_id=store_id,
        price=listing.price,
        currency=listing.currency,
        last_checked_at=listing.last_checked_at,
    )
    stmt = base.on_conflict_do_update(
        index_elements=["source", "source_native_id"],
        index_where=ProductListing.source_native_id.isnot(None),
        set_={
            "source_url": base.excluded.source_url,
            "store_id": base.excluded.store_id,
            "price": base.excluded.price,
            "currency": base.excluded.currency,
            "last_checked_at": base.excluded.last_checked_at,
            "product_id": func.coalesce(
                ProductListing.product_id, base.excluded.product_id
            ),
        },
    ).returning(ProductListing.id)
    listing_id: uuid.UUID = session.execute(stmt).scalar_one()
    return listing_id


def persist_listings(
    session: Session,
    pairs: list[tuple[NormalizedProduct, NormalizedListing]],
    *,
    store_id: uuid.UUID | None,
) -> list[tuple[uuid.UUID, Decimal | None]]:
    """Match-or-create each candidate and upsert its listing. Store-agnostic.

    The shared core of every source's persistence: for each pair resolve the
    canonical product via the matcher (link-or-create) and upsert the listing
    against it. Shopify supplies a ``store_id`` FK; storefront-less sources
    (Amazon, AliExpress) pass ``store_id=None``. Returns ``(canonical product id,
    listing price)`` per pair *in input order*, so callers can correlate each
    persisted row back to its source record (e.g. to attach a signal).
    """
    product_prices: list[tuple[uuid.UUID, Decimal | None]] = []
    for product, listing in pairs:
        product_id = match_or_create(session, product)
        upsert_listing(session, listing, store_id=store_id, product_id=product_id)
        product_prices.append((product_id, listing.price))
    return product_prices


def persist_batch(
    session: Session,
    store: NormalizedStore,
    pairs: list[tuple[NormalizedProduct, NormalizedListing]],
) -> PersistResult:
    """Persist a normalized store + its (product, listing) pairs idempotently.

    Order: upsert the store (need its id as the listing FK), then persist the
    pairs against it via :func:`persist_listings`. The whole batch runs in the
    caller's transaction.
    """
    store_id = upsert_store(session, store)
    product_prices = persist_listings(session, pairs, store_id=store_id)
    logger.info(
        "ingest_persisted",
        store_domain=store.domain,
        listings=len(pairs),
    )
    return PersistResult(
        store_id=store_id,
        listings_upserted=len(pairs),
        product_prices=product_prices,
    )
