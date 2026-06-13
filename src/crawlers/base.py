"""Shared crawler primitives: polite fetching with rotating UAs + proxy + delay.

Anti-bot policy (Amazon is aggressive):
* rotating residential proxies (Bright Data) via ``settings.brightdata_proxy_url``
* rotated user agents
* randomized 1-3s per-domain delay
* on CAPTCHA / block -> raise ``CrawlerBlocked`` so the Celery task backs off and
  retries later. We NEVER attempt to solve a CAPTCHA.
* respect robots.txt for politeness even on public data.

If no proxy is configured the crawler runs in DRY mode (returns nothing) so local
dev never hammers a real site without proxies.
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


def polite_get(url: str, *, timeout: float = 20.0) -> FetchResult:
    """Fetch a URL through the proxy with UA rotation + delay + block detection.

    Raises:
        CrawlerBlocked: the response looks like a CAPTCHA/block page.
        httpx.HTTPError: transport-level failure (the task will retry).
    """
    if not settings.brightdata_proxy_url:
        logger.warning("crawler_dry_mode", url=url)
        return FetchResult(url=url, status_code=0, text="")

    if not robots_allows(url):
        logger.info("robots_disallow", url=url)
        return FetchResult(url=url, status_code=0, text="")

    _random_delay()
    headers = {"User-Agent": random.choice(_USER_AGENTS)}
    with httpx.Client(
        proxy=settings.brightdata_proxy_url,
        headers=headers,
        timeout=timeout,
        follow_redirects=True,
    ) as client:
        resp = client.get(url)

    if resp.status_code in (403, 429, 503) or any(
        marker in resp.text for marker in _BLOCK_MARKERS
    ):
        raise CrawlerBlocked(f"Blocked fetching {url} (status {resp.status_code})")

    return FetchResult(url=url, status_code=resp.status_code, text=resp.text)
