"""Shopify storefront crawler.

Primary path is the public ``/products.json`` endpoint — it returns the full
catalog as structured JSON with timestamps, so we never HTML-scrape a store that
exposes JSON. Currency comes from ``/meta.json`` (``/products.json`` omits it).

Politeness / anti-block is built in: rotating user agent, optional residential
proxy (used if configured, not required for these public JSON endpoints),
randomized per-domain delay, and robots.txt respected. On 403/429/503 we raise
``CrawlerBlocked`` (transient -> the Celery task backs off and retries). On 404 /
non-JSON / robots-disallow we raise ``PermanentScrapeError`` (do not retry). We
never attempt to solve a CAPTCHA.
"""

from __future__ import annotations

import random
import time
from typing import Any

import httpx

from src.core.config import settings
from src.core.logging import get_logger
from src.crawlers.base import (
    _USER_AGENTS,
    CrawlerBlocked,
    PermanentScrapeError,
    robots_allows,
)

logger = get_logger(__name__)

_BLOCK_STATUS = (403, 429, 503)


def _host(domain: str) -> str:
    """Strip scheme/trailing slash; keep the host as configured (www or apex)."""
    return (
        domain.strip()
        .lower()
        .removeprefix("https://")
        .removeprefix("http://")
        .rstrip("/")
    )


def _polite_get(url: str, *, timeout: float = 20.0) -> httpx.Response:
    """GET with UA rotation, optional proxy, per-domain delay, robots respected."""
    if not robots_allows(url):
        raise PermanentScrapeError(f"robots.txt disallows {url}")

    time.sleep(
        random.uniform(
            settings.crawler_per_domain_delay_min,
            settings.crawler_per_domain_delay_max,
        )
    )
    headers = {
        "User-Agent": random.choice(_USER_AGENTS),
        "Accept": "application/json",
    }
    proxy = settings.brightdata_proxy_url or None  # public JSON: proxy optional
    with httpx.Client(
        proxy=proxy, timeout=timeout, follow_redirects=True, headers=headers
    ) as client:
        resp = client.get(url)

    if resp.status_code in _BLOCK_STATUS:
        raise CrawlerBlocked(f"Blocked fetching {url} (status {resp.status_code})")
    return resp


def _get_json(url: str, *, what: str) -> Any:
    """Fetch + JSON-decode, mapping failures to the right exception class."""
    resp = _polite_get(url)
    if resp.status_code == 404:
        raise PermanentScrapeError(f"{url} -> 404 (store does not expose {what})")
    if resp.status_code >= 400:
        raise PermanentScrapeError(f"{url} -> HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        # 200 but not JSON usually means the store hides the endpoint / served HTML.
        raise PermanentScrapeError(
            f"{url} did not return JSON (store hides {what})"
        ) from exc


def fetch_products_json(
    domain: str, *, limit: int | None = None, max_pages: int | None = None
) -> dict[str, Any]:
    """Fetch a storefront's full public catalog from ``/products.json``.

    Paginates ``?page=N`` (Shopify caps a page at 250) until a short page or the
    ``max_pages`` cap is hit, so stores with >250 products aren't truncated.
    """
    page_size = limit or settings.shopify_products_per_page
    page_cap = max_pages or settings.shopify_max_pages
    host = _host(domain)

    products: list[Any] = []
    pages_read = 0
    for page in range(1, page_cap + 1):
        url = f"https://{host}/products.json?limit={page_size}&page={page}"
        data = _get_json(url, what="/products.json")
        if not isinstance(data, dict) or "products" not in data:
            raise PermanentScrapeError(f"{url} missing top-level 'products' array")
        batch = data.get("products") or []
        pages_read += 1
        if not batch:
            break
        products.extend(batch)
        if len(batch) < page_size:
            break  # last (partial) page reached

    truncated = pages_read == page_cap and len(products) == page_cap * page_size
    logger.info(
        "shopify_products_fetched",
        domain=domain,
        count=len(products),
        pages=pages_read,
        truncated_at_cap=truncated,
    )
    if truncated:
        logger.warning(
            "shopify_catalog_truncated",
            domain=domain,
            reason=f"hit max_pages={page_cap}; raise SHOPIFY_MAX_PAGES for full catalog",
        )
    return {"products": products}


def fetch_store_meta(domain: str) -> dict[str, Any]:
    """Fetch ``/meta.json`` for currency/country.

    Best-effort: returns ``{}`` on miss so a store without it still ingests
    (currency simply resolves to None).
    """
    url = f"https://{_host(domain)}/meta.json"
    try:
        data = _get_json(url, what="/meta.json")
    except PermanentScrapeError as exc:
        logger.warning("shopify_meta_unavailable", domain=domain, reason=str(exc))
        return {}
    return data if isinstance(data, dict) else {}
