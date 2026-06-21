"""Amazon Best-Sellers crawler — fetch stage only.

Amazon exposes no public catalog JSON (unlike Shopify's ``/products.json``), so we
fetch the Best-Sellers HTML pages through the Bright Data proxy and parse the DOM
downstream. This module is deliberately *fetch-only*: it returns raw HTML and never
parses, keeping fetch / validate / normalize / persist as four separately testable
stages (mirroring the Shopify pipeline).

Politeness / anti-block lives in :mod:`src.crawlers.base` (``polite_get``): rotating
UA, residential proxy, per-domain delay, robots, and CAPTCHA/block detection that
raises ``CrawlerBlocked`` so the Celery task backs off and retries. With no proxy
configured ``polite_get`` returns empty text (DRY mode), so this returns ``[]`` and
the task no-ops — local dev never hammers Amazon.

Keepa remains the documented week-2 fallback for historical BSR (not integrated).
"""

from __future__ import annotations

from src.core.config import settings
from src.core.logging import get_logger
from src.crawlers.base import polite_get

logger = get_logger(__name__)

_BESTSELLER_URL = "https://www.amazon.com/gp/bestsellers/{category}?pg={page}"


def build_bestseller_url(category: str, page: int = 1) -> str:
    return _BESTSELLER_URL.format(category=category, page=page)


def fetch_bestseller_pages(category: str, *, max_pages: int | None = None) -> list[str]:
    """Fetch up to ``max_pages`` Best-Sellers pages of HTML for one category.

    Best-Sellers paginates ``?pg=N`` with ~50 ranked items per page. We stop early
    on the first page that returns no HTML (DRY mode / robots-disallow / end of
    list). May raise ``CrawlerBlocked`` / ``httpx.HTTPError`` -> the task retries.
    Returns raw HTML strings; an empty list is a valid no-op.
    """
    page_cap = max_pages or settings.amazon_max_pages
    pages: list[str] = []
    for page in range(1, page_cap + 1):
        result = polite_get(build_bestseller_url(category, page))
        if not result.text:
            break  # DRY mode / robots-disallow / nothing served
        pages.append(result.text)
    logger.info("amazon_pages_fetched", category=category, pages=len(pages))
    return pages
