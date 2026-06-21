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

from src.core.config import settings
from src.core.db import sync_session_scope
from src.core.logging import get_logger
from src.crawlers.amazon import fetch_bestseller_pages
from src.crawlers.base import CrawlerBlocked, PermanentScrapeError
from src.crawlers.shopify import fetch_products_json, fetch_store_meta
from src.ingest.amazon import normalize_batch as normalize_amazon_batch
from src.ingest.persistence import persist_batch, persist_listings
from src.ingest.shopify import normalize_batch as normalize_shopify_batch
from src.ingest.shopify import parse_store_meta
from src.models.enums import SignalType, SourcePlatform
from src.models.signal import ProductSignal
from src.schemas.raw.amazon import parse_bestseller_pages
from src.schemas.raw.shopify import parse_products
from src.services.revenue_service import seed_initial_revenue
from src.workers.celery_app import celery_app

logger = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Amazon: Best-Sellers HTML -> gates (parse/validate -> normalize -> matcher ->
# idempotent upsert) -> append-only amazon_bsr signals.
# --------------------------------------------------------------------------- #
def ingest_amazon_category(category: str) -> set[uuid.UUID]:
    """Fetch one Best-Sellers category and run it through the full gate pipeline.

    fetch (HTML pages) -> validate (AmazonBestsellerRaw, validate-or-drop) ->
    normalize -> match-or-create canonical products -> idempotent listing upsert
    -> append one ``amazon_bsr`` signal per product (keyed on the matched product).
    Plain function so it's callable directly or wrapped by the Celery task. Raises
    CrawlerBlocked/httpx.HTTPError (transient) on a block. Returns the set of
    canonical product ids touched, so the caller can recompute their scores.
    """
    pages = fetch_bestseller_pages(category)  # may raise -> autoretry
    products = parse_bestseller_pages(pages, category=category)
    if not products:
        return set()

    now = datetime.now(timezone.utc)
    rows = normalize_amazon_batch(products, category=category, now=now)
    pairs = [(product, listing) for product, listing, _ in rows]

    with sync_session_scope() as session:
        product_prices = persist_listings(session, pairs, store_id=None)
        for (product_id, _price), (_product, _listing, rank) in zip(
            product_prices, rows
        ):
            session.add(
                ProductSignal(
                    product_id=product_id,
                    signal_type=SignalType.amazon_bsr,
                    source_platform=SourcePlatform.amazon,
                    value=float(rank),
                )
            )

    product_ids = {pid for pid, _ in product_prices}
    logger.info(
        "amazon_category_ingested",
        category=category,
        validated=len(products),
        products=len(product_ids),
    )
    return product_ids


@celery_app.task(
    name="src.workers.crawl_tasks.crawl_amazon_bestsellers",
    bind=True,
    autoretry_for=(CrawlerBlocked, httpx.HTTPError),
    retry_backoff=True,  # exponential
    retry_backoff_max=600,
    retry_jitter=True,  # randomized to avoid thundering herd
    max_retries=settings.crawler_max_retries,
    acks_late=True,
)
def crawl_amazon_bestsellers(self: object) -> dict[str, int]:
    """Crawl configured Amazon best-seller categories and ingest signals."""
    product_ids: set[uuid.UUID] = set()
    for category in settings.amazon_bestseller_categories:
        product_ids |= ingest_amazon_category(category)

    logger.info("amazon_crawl_done", products=len(product_ids))

    # Recompute scores for everything we just touched (decoupled task). A product
    # seen across multiple categories is deduped by the set, so recomputed once.
    if product_ids:
        celery_app.send_task(
            "src.workers.score_tasks.recompute_product_scores",
            args=[[str(pid) for pid in product_ids]],
        )

    return {"products": len(product_ids)}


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
    store, pairs = normalize_shopify_batch(products, domain=domain, meta=meta, now=now)
    with sync_session_scope() as session:
        result = persist_batch(session, store, pairs)
        # Seed an initial weekly revenue estimate per product (idempotent).
        revenue_points = 0
        for product_id, price in result.product_prices:
            revenue_points += seed_initial_revenue(session, product_id, price, now=now)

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
