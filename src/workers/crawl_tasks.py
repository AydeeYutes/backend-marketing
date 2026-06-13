"""Crawl tasks. Sync DB sessions only.

The Amazon task is:
* idempotent — re-running never duplicates products/listings (dedup by ASIN via
  the unique (source, source_native_id) index); signals are append-only by design.
* resilient — ``CrawlerBlocked`` / transport errors trigger exponential backoff +
  jitter up to ``settings.crawler_max_retries``. We back off and retry later; we
  never try to solve a CAPTCHA.
* cost-aware — DRY mode (no proxy) short-circuits so retries can't multiply proxy
  spend during local dev.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from src.core.config import settings
from src.core.db import sync_session_scope
from src.core.logging import get_logger
from src.crawlers.amazon import ScrapedAmazonProduct, crawl_category
from src.crawlers.base import CrawlerBlocked, PermanentScrapeError
from src.crawlers.shopify import fetch_products_json, fetch_store_meta
from src.ingest.persistence import persist_batch
from src.ingest.shopify import normalize_batch, parse_store_meta
from src.models.enums import SignalType, SourcePlatform
from src.models.product import Product, ProductListing
from src.models.signal import ProductSignal
from src.schemas.raw.shopify import parse_products
from src.services.revenue_service import seed_initial_revenue
from src.workers.celery_app import celery_app

logger = get_logger(__name__)


def _upsert_amazon_product(session: object, row: ScrapedAmazonProduct) -> uuid.UUID:
    """Idempotent upsert keyed on the Amazon ASIN. Returns the product id."""
    # `session` is a sync SQLAlchemy Session (typed loosely to avoid importing
    # the generic at call sites).
    existing = session.execute(  # type: ignore[attr-defined]
        select(ProductListing).where(
            ProductListing.source == SourcePlatform.amazon,
            ProductListing.source_native_id == row.asin,
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.price = row.price
        existing.currency = row.currency
        return existing.product_id

    product = Product(
        canonical_title=row.title,
        canonical_image_url=row.image_url,
        category=row.category,
        niche=row.category,
        supplier_country=None,
    )
    session.add(product)  # type: ignore[attr-defined]
    session.flush()  # type: ignore[attr-defined]  # assign product.id

    listing = ProductListing(
        product_id=product.id,
        source=SourcePlatform.amazon,
        source_url=row.url,
        source_native_id=row.asin,
        price=row.price,
        currency=row.currency,
    )
    session.add(listing)  # type: ignore[attr-defined]
    return product.id


@celery_app.task(
    name="src.workers.crawl_tasks.crawl_amazon_bestsellers",
    bind=True,
    autoretry_for=(CrawlerBlocked, httpx.HTTPError),
    retry_backoff=True,          # exponential
    retry_backoff_max=600,
    retry_jitter=True,           # randomized to avoid thundering herd
    max_retries=settings.crawler_max_retries,
    acks_late=True,
)
def crawl_amazon_bestsellers(self: object) -> dict[str, int]:
    """Crawl configured Amazon best-seller categories and ingest signals."""
    ingested = 0
    product_ids: set[uuid.UUID] = set()

    for category in settings.amazon_bestseller_categories:
        rows = crawl_category(category)  # may raise -> autoretry
        if not rows:
            continue
        with sync_session_scope() as session:
            for row in rows:
                product_id = _upsert_amazon_product(session, row)
                product_ids.add(product_id)
                session.add(
                    ProductSignal(
                        product_id=product_id,
                        signal_type=SignalType.amazon_bsr,
                        source_platform=SourcePlatform.amazon,
                        value=float(row.bsr),
                    )
                )
                ingested += 1

    logger.info(
        "amazon_crawl_done", ingested=ingested, products=len(product_ids)
    )

    # Recompute scores for everything we just touched (decoupled task).
    if product_ids:
        celery_app.send_task(
            "src.workers.score_tasks.recompute_product_scores",
            args=[[str(pid) for pid in product_ids]],
        )

    return {"ingested": ingested, "products": len(product_ids)}


# --------------------------------------------------------------------------- #
# Shopify: public /products.json -> gates -> matcher -> canonical tables.
# --------------------------------------------------------------------------- #
def ingest_shopify_store(domain: str) -> dict[str, int]:
    """Fetch one Shopify store and run it through the full gate pipeline.

    fetch (/products.json + /meta.json) -> validate (ShopifyProductRaw,
    validate-or-drop) -> normalize -> match-or-create canonical products ->
    idempotent upsert. Plain function so it's callable directly (seed script) or
    wrapped by the Celery task below. Raises CrawlerBlocked/httpx.HTTPError
    (transient) or PermanentScrapeError (do not retry).
    """
    raw_products = fetch_products_json(domain)
    meta = parse_store_meta(fetch_store_meta(domain))
    products = parse_products(raw_products, store_domain=domain)
    now = datetime.now(timezone.utc)
    store, pairs = normalize_batch(products, domain=domain, meta=meta, now=now)
    with sync_session_scope() as session:
        result = persist_batch(session, store, pairs)
        # Seed an initial weekly revenue estimate per product (idempotent).
        revenue_points = 0
        for product_id, price in result.product_prices:
            revenue_points += seed_initial_revenue(
                session, product_id, price, now=now
            )

    logger.info(
        "shopify_store_ingested",
        domain=domain,
        fetched=len(raw_products.get("products", [])),
        validated=len(products),
        listings=result.listings_upserted,
        revenue_points=revenue_points,
    )
    return {
        "fetched": len(raw_products.get("products", [])),
        "validated": len(products),
        "listings": result.listings_upserted,
        "revenue_points": revenue_points,
    }


@celery_app.task(
    name="src.workers.crawl_tasks.crawl_shopify_store",
    bind=True,
    autoretry_for=(CrawlerBlocked, httpx.HTTPError),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=settings.crawler_max_retries,
    acks_late=True,
)
def crawl_shopify_store(  # type: ignore[misc]  # celery task decorator is untyped
    self: object, domain: str
) -> dict[str, int | str]:
    """Crawl a single Shopify store. Permanent parse errors are quarantined
    (logged + skipped), not retried."""
    try:
        return dict(ingest_shopify_store(domain))
    except PermanentScrapeError as exc:
        # No scrape_quarantine table yet -> structured log is the quarantine path.
        logger.warning("shopify_quarantine_skip", domain=domain, reason=str(exc))
        return {"skipped": domain, "reason": str(exc)}


@celery_app.task(
    name="src.workers.crawl_tasks.crawl_shopify_stores",
    bind=True,
    acks_late=True,
)
def crawl_shopify_stores(self: object) -> dict[str, int]:  # type: ignore[misc]
    """Fan out one crawl task per configured store domain."""
    for domain in settings.shopify_store_domains:
        crawl_shopify_store.delay(domain)
    return {"dispatched": len(settings.shopify_store_domains)}
