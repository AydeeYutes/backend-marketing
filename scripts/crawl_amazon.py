"""Run the Amazon Best-Sellers crawl synchronously to populate the dev DB.

Mirrors ``scripts.crawl_shopify``: fetches Best-Sellers pages through the
configured fetch backend (scraper API / Bright Data — see ``src.crawlers.base``),
runs them through the gates + matcher, and upserts canonical products + listings
plus one ``amazon_bsr`` signal per product. Use this to populate the inspection
dashboard without standing up Celery/beat.

Usage:
    python -m scripts.crawl_amazon                  # uses AMAZON_BESTSELLER_CATEGORIES
    python -m scripts.crawl_amazon electronics ...  # explicit categories (live)
    python -m scripts.crawl_amazon --demo           # seed from bundled fixture HTML

``--demo`` requires no scraper key / proxy and no network: it parses the
``tests/fixtures/amazon/bestsellers_*.html`` pages through the SAME
parse -> normalize -> persist pipeline, so the dashboard shows real-shaped Amazon
rows immediately. Live mode in DRY config (no backend) ingests nothing by design.

Idempotent for products/listings (dedup by ASIN); BSR signals are append-only.
"""

from __future__ import annotations

import pathlib
import sys
from datetime import datetime, timezone

from src.core.config import settings
from src.core.db import sync_session_scope
from src.core.logging import configure_logging, get_logger
from src.crawlers.base import CrawlerBlocked, PermanentScrapeError
from src.ingest.amazon import normalize_batch
from src.ingest.persistence import persist_listings
from src.models.enums import SignalType, SourcePlatform
from src.models.signal import ProductSignal
from src.schemas.raw.amazon import parse_bestseller_pages
from src.workers.crawl_tasks import ingest_amazon_category

_FIXTURE_DIR = pathlib.Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "amazon"


def _persist_products(products: list, category: str) -> int:
    """Normalize validated products and upsert listings + BSR signals. Returns count."""
    if not products:
        return 0
    now = datetime.now(timezone.utc)
    rows = normalize_batch(products, category=category, now=now)
    pairs = [(product, listing) for product, listing, _ in rows]
    with sync_session_scope() as session:
        product_prices = persist_listings(session, pairs, store_id=None)
        for (product_id, _price), (_p, _listing, rank) in zip(product_prices, rows):
            session.add(
                ProductSignal(
                    product_id=product_id,
                    signal_type=SignalType.amazon_bsr,
                    source_platform=SourcePlatform.amazon,
                    value=float(rank),
                )
            )
    return len({pid for pid, _ in product_prices})


def seed_from_fixtures(log) -> int:
    """Parse bundled Best-Sellers fixture HTML through the real pipeline."""
    fixtures = sorted(_FIXTURE_DIR.glob("bestsellers_*.html"))
    if not fixtures:
        log.error("no_fixtures", dir=str(_FIXTURE_DIR))
        return 0
    total = 0
    for path in fixtures:
        category = path.stem.removeprefix("bestsellers_")
        products = parse_bestseller_pages([path.read_text()], category=category)
        ingested = _persist_products(products, category)
        total += ingested
        log.info("fixture_seeded", category=category, products=ingested)
    return total


def main(argv: list[str]) -> int:
    configure_logging()
    log = get_logger("crawl_amazon")

    args = argv[1:]
    if "--demo" in args:
        total = seed_from_fixtures(log)
        log.info("crawl_complete", mode="demo", products=total)
        return 0

    categories = args or settings.amazon_bestseller_categories
    if not categories:
        log.error("no_categories", hint="pass categories or set AMAZON_BESTSELLER_CATEGORIES")
        return 1

    if not settings.scraper_api_key and not settings.brightdata_proxy_url:
        log.warning(
            "dry_mode",
            hint="no fetch backend configured -> nothing ingested; "
            "set SCRAPER_API_KEY or run with --demo to seed fixtures",
        )

    total = 0
    for category in categories:
        try:
            product_ids = ingest_amazon_category(category)
            total += len(product_ids)
            log.info("category_done", category=category, products=len(product_ids))
        except (CrawlerBlocked, PermanentScrapeError) as exc:
            log.warning("category_skipped", category=category, reason=str(exc))
        except Exception as exc:  # noqa: BLE001 - seed script: report, don't crash batch
            log.error("category_failed", category=category, error=str(exc))

    log.info("crawl_complete", mode="live", categories=len(categories), products=total)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
