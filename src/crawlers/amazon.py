"""Amazon Best-Sellers crawler (Phase 1 — the easiest source).

Parsing only. Persistence (idempotent upsert of products/listings/signals) lives
in the Celery task so it owns the sync DB session. ``crawl_category`` returns
structured rows; an empty list (DRY mode / robots-disallow / block) is valid and
the task treats it as a no-op.

TODO(phase1): selectors below target the current Best-Sellers DOM. Amazon rotates
markup; verify against live HTML through the proxy and adjust. Keepa API is the
documented week-2 fallback for historical BSR (do not integrate yet).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.core.logging import get_logger
from src.crawlers.base import polite_get

logger = get_logger(__name__)

_BESTSELLER_URL = "https://www.amazon.com/gp/bestsellers/{category}"

# Best-effort extractors. Kept deliberately simple/observable.
_ASIN_RE = re.compile(r"/dp/([A-Z0-9]{10})")
_RANK_RE = re.compile(r"#(\d+)")


@dataclass
class ScrapedAmazonProduct:
    asin: str
    title: str
    url: str
    image_url: str | None
    bsr: int  # Best-Sellers Rank (lower = better)
    price: float | None
    currency: str
    category: str


def build_bestseller_url(category: str) -> str:
    return _BESTSELLER_URL.format(category=category)


def parse_bestsellers(html: str, category: str) -> list[ScrapedAmazonProduct]:
    """Parse a best-sellers page into structured rows.

    Implemented defensively: if the structure isn't found we return [] rather
    than raising, so a markup change degrades to "no new data" not a crash.
    """
    if not html:
        return []

    products: list[ScrapedAmazonProduct] = []
    # TODO(phase1): replace the naive ASIN sweep with a proper DOM parse
    # (selectolax/lxml) once selectors are confirmed against live HTML.
    seen: set[str] = set()
    for rank, match in enumerate(_ASIN_RE.finditer(html), start=1):
        asin = match.group(1)
        if asin in seen:
            continue
        seen.add(asin)
        products.append(
            ScrapedAmazonProduct(
                asin=asin,
                title=f"Amazon product {asin}",  # TODO(phase1): extract real title
                url=f"https://www.amazon.com/dp/{asin}",
                image_url=None,
                bsr=rank,
                price=None,
                currency="USD",
                category=category,
            )
        )
    logger.info("amazon_parsed", category=category, count=len(products))
    return products


def crawl_category(category: str) -> list[ScrapedAmazonProduct]:
    """Fetch + parse one best-sellers category. May raise CrawlerBlocked."""
    url = build_bestseller_url(category)
    result = polite_get(url)
    return parse_bestsellers(result.text, category)
