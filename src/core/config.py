"""Single source of configuration truth.

A Pydantic ``Settings`` object validated once at import time. Any missing
*required* environment variable raises immediately — we fail loud at startup
rather than 500-ing on the first request that needs the value.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- App ---
    environment: str = "development"
    log_level: str = "INFO"

    # --- Database (no defaults: required, fail loud if absent) ---
    database_url: str = Field(..., description="async (asyncpg) DSN for FastAPI")
    sync_database_url: str = Field(..., description="sync (psycopg) DSN for Celery")

    # --- Redis / Celery ---
    redis_url: str = "redis://redis:6379/0"
    celery_broker_url: str = "redis://redis:6379/0"
    celery_result_backend: str = "redis://redis:6379/1"
    redbeat_redis_url: str = "redis://redis:6379/2"

    # --- Qdrant (Phase 3) ---
    qdrant_url: str = "http://qdrant:6333"

    # --- Clerk auth ---
    clerk_jwks_url: str = ""
    clerk_authorized_parties: Annotated[list[str], NoDecode] = Field(
        default_factory=list
    )
    clerk_jwks_cache_ttl_seconds: int = 3600

    # --- Crawler ---
    # Fetch backend, in priority order (see src.crawlers.base.polite_get):
    #   1. scraper_api_key set -> route through a scraping API (free-tier friendly;
    #      the vendor handles proxies + CAPTCHA, returns the real target HTML).
    #   2. brightdata_proxy_url set -> raw residential-proxy fetch (billed per GB).
    #   3. neither -> DRY mode (no network), so local dev never hits Amazon.
    scraper_api_key: str = ""
    scraper_api_provider: str = "scraperapi"  # "scraperapi" | "scrapingbee"
    scraper_api_render_js: bool = False  # JS render costs more credits; off by default
    brightdata_proxy_url: str = ""
    crawler_per_domain_delay_min: float = 1.0
    crawler_per_domain_delay_max: float = 3.0
    crawler_max_retries: int = 5
    amazon_bestseller_categories: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["electronics", "home-garden", "toys-games"]
    )
    # Best-Sellers serves ~50 ranked items per page; 2 pages = the top 100 per
    # category, which is the ranking signal we care about.
    amazon_max_pages: int = 2
    # Shopify storefronts to crawl via their public /products.json. These are real
    # public stores used as sensible defaults; override with SHOPIFY_STORE_DOMAINS.
    shopify_store_domains: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["allbirds.com", "gymshark.com", "deathwishcoffee.com"]
    )
    shopify_products_per_page: int = 250  # /products.json page size (max 250)
    shopify_max_pages: int = 10  # paginate up to this many pages per store

    # --- Revenue estimate (initial value until real sales data is wired in) ---
    # Weekly revenue is seeded as daily ``revenue`` signals = price * units/day.
    # Replace this heuristic with real order data later without schema changes.
    revenue_estimate_daily_units: int = 5
    revenue_window_days: int = 7

    # --- Trend score weights (configurable; must sum to ~1.0) ---
    weight_ad_velocity: float = 0.35
    weight_amazon_bsr_velocity: float = 0.20
    weight_aliexpress_order_velocity: float = 0.15
    weight_shopify_store_adoption: float = 0.15
    weight_review_velocity: float = 0.10
    weight_cross_platform_bonus: float = 0.05
    trend_score_cache_ttl_seconds: int = 900

    @field_validator(
        "clerk_authorized_parties",
        "amazon_bestseller_categories",
        "shopify_store_domains",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, v: object) -> object:
        """Accept comma-separated strings from env for list fields."""
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @property
    def trend_weights(self) -> dict[str, float]:
        """Weight map consumed by the trend-score service."""
        return {
            "ad_velocity": self.weight_ad_velocity,
            "amazon_bsr_velocity": self.weight_amazon_bsr_velocity,
            "aliexpress_order_velocity": self.weight_aliexpress_order_velocity,
            "shopify_store_adoption": self.weight_shopify_store_adoption,
            "review_velocity": self.weight_review_velocity,
            "cross_platform_bonus": self.weight_cross_platform_bonus,
        }

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from env


settings = get_settings()
