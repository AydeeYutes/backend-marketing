"""Shared crawler primitives: polite fetching with rotating UAs + proxy + delay.

Anti-bot policy (Amazon is aggressive). Fetch backend is chosen by config, in
priority order (see ``polite_get``):

1. **Scraping API** (``settings.scraper_api_key``) — cheapest robust option. We
   send the *target* URL to a vendor endpoint (ScraperAPI / ScrapingBee) which
   rotates proxies and clears CAPTCHAs server-side and returns the real target
   HTML. Free tiers (~1k req/mo) make this the default for low-volume crawls.
2. **Residential proxy** (``settings.brightdata_proxy_url``) — raw Bright Data
   fetch with rotated UAs + a randomized 1-3s per-domain delay. Billed per GB.
3. **DRY mode** — neither configured: returns nothing so local dev never hammers
   a real site.

In every real-fetch path we respect robots.txt for politeness and, on a
CAPTCHA / block page, raise ``CrawlerBlocked`` so the Celery task backs off and
retries later. We NEVER attempt to solve a CAPTCHA.
"""

from __future__ import annotations

import random
import time
import urllib.robotparser
from dataclasses import dataclass

import httpx

from src.core.config import settings
from src.core.logging import get_logger

logger = get_logger(__name__)

_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
]

# Markers that indicate Amazon served a block/CAPTCHA page instead of content.
_BLOCK_MARKERS = (
    "Enter the characters you see below",
    "/errors/validateCaptcha",
    "Robot Check",
    "api-services-support@amazon.com",
)


class CrawlerBlocked(Exception):
    """Raised when the target served a CAPTCHA/block page. Transient -> retry."""


class PermanentScrapeError(Exception):
    """Non-recoverable scrape problem (store hides JSON, 404, shape changed).

    Permanent -> the caller must NOT retry; it quarantines/skips the record.
    """


@dataclass
class FetchResult:
    url: str
    status_code: int
    text: str


def _random_delay() -> None:
    time.sleep(
        random.uniform(
            settings.crawler_per_domain_delay_min,
            settings.crawler_per_domain_delay_max,
        )
    )


def robots_allows(url: str, user_agent: str = "*") -> bool:
    """Best-effort robots.txt politeness check; fail-open on parser errors."""
    try:
        parsed = httpx.URL(url)
        robots_url = f"{parsed.scheme}://{parsed.host}/robots.txt"
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(robots_url)
        rp.read()
        return rp.can_fetch(user_agent, url)
    except Exception:  # noqa: BLE001 - politeness check must never hard-fail
        return True


def _scraper_api_request(url: str) -> tuple[str, dict[str, str]]:
    """Build the (endpoint, params) to fetch ``url`` via the configured vendor.

    Both vendors take the target URL as a query param and return its raw HTML, so
    the downstream parser is unchanged regardless of which one is used.
    """
    provider = settings.scraper_api_provider.lower()
    if provider == "scrapingbee":
        return (
            "https://app.scrapingbee.com/api/v1/",
            {
                "api_key": settings.scraper_api_key,
                "url": url,
                "render_js": "true" if settings.scraper_api_render_js else "false",
            },
        )
    # Default: ScraperAPI.
    return (
        "https://api.scraperapi.com/",
        {
            "api_key": settings.scraper_api_key,
            "url": url,
            "render": "true" if settings.scraper_api_render_js else "false",
        },
    )


def _check_block(url: str, resp: httpx.Response) -> FetchResult:
    """Shared block detection -> CrawlerBlocked, else a FetchResult."""
    if resp.status_code in (403, 429, 503) or any(
        marker in resp.text for marker in _BLOCK_MARKERS
    ):
        raise CrawlerBlocked(f"Blocked fetching {url} (status {resp.status_code})")
    return FetchResult(url=url, status_code=resp.status_code, text=resp.text)


def polite_get(url: str, *, timeout: float = 20.0) -> FetchResult:
    """Fetch a URL via the configured backend with block detection.

    Backend priority: scraping API -> residential proxy -> DRY mode (see module
    docstring). robots.txt is honoured before any real fetch.

    Raises:
        CrawlerBlocked: the response looks like a CAPTCHA/block page.
        httpx.HTTPError: transport-level failure (the task will retry).
    """
    if not settings.scraper_api_key and not settings.brightdata_proxy_url:
        logger.warning("crawler_dry_mode", url=url)
        return FetchResult(url=url, status_code=0, text="")

    if not robots_allows(url):
        logger.info("robots_disallow", url=url)
        return FetchResult(url=url, status_code=0, text="")

    # Scraping API: hit the vendor endpoint (it does the proxying + CAPTCHA work).
    # No UA rotation / per-domain delay here — we're calling the vendor, not the
    # target, and these calls can be slow, so allow a longer timeout.
    if settings.scraper_api_key:
        endpoint, params = _scraper_api_request(url)
        with httpx.Client(timeout=max(timeout, 70.0), follow_redirects=True) as client:
            resp = client.get(endpoint, params=params)
        return _check_block(url, resp)

    # Residential proxy (Bright Data): raw fetch with UA rotation + delay.
    _random_delay()
    headers = {"User-Agent": random.choice(_USER_AGENTS)}
    with httpx.Client(
        proxy=settings.brightdata_proxy_url,
        headers=headers,
        timeout=timeout,
        follow_redirects=True,
    ) as client:
        resp = client.get(url)
    return _check_block(url, resp)
