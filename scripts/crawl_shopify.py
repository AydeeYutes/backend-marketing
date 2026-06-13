"""Run the Shopify crawl synchronously to populate the dev DB with REAL data.

Fetches each store's public /products.json (live), runs it through the gates +
matcher, and upserts canonical products + listings. Use this to populate the
dashboard without standing up Celery/beat.

Usage:
    python -m scripts.crawl_shopify                 # uses SHOPIFY_STORE_DOMAINS
    python -m scripts.crawl_shopify mystore.com ... # explicit domains

Idempotent: re-running does not create duplicates.
"""

from __future__ import annotations

import sys

from src.core.config import settings
from src.core.logging import configure_logging, get_logger
from src.crawlers.base import CrawlerBlocked, PermanentScrapeError
from src.workers.crawl_tasks import ingest_shopify_store


def main(argv: list[str]) -> int:
    configure_logging()
    log = get_logger("crawl_shopify")

    domains = argv[1:] or settings.shopify_store_domains
    if not domains:
        log.error("no_domains", hint="pass domains as args or set SHOPIFY_STORE_DOMAINS")
        return 1

    total_listings = 0
    for domain in domains:
        try:
            stats = ingest_shopify_store(domain)
            total_listings += stats["listings"]
            log.info("store_done", domain=domain, **stats)
        except (CrawlerBlocked, PermanentScrapeError) as exc:
            log.warning("store_skipped", domain=domain, reason=str(exc))
        except Exception as exc:  # noqa: BLE001 - seed script: report, don't crash the batch
            log.error("store_failed", domain=domain, error=str(exc))

    log.info("crawl_complete", stores=len(domains), listings=total_listings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
