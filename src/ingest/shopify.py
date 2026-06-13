"""Shopify normalization — validated ``ShopifyProductRaw`` -> canonical rows.

Pure functions only: no DB, no clock, no network. The caller supplies the crawl
timestamp (``now``) and the store's currency (fetched once per store from
``/meta.json`` — Shopify's ``/products.json`` does not carry currency). This keeps
fetch / validate / normalize / persist as four separately testable stages.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from src.ingest.normalized import NormalizedListing, NormalizedStore
from src.models.enums import SourcePlatform
from src.schemas.raw.shopify import ShopifyProductRaw

SOURCE = SourcePlatform.shopify


def canonical_domain(domain: str) -> str:
    """Normalize a domain to a stable upsert key (lowercase, no scheme/www/slash)."""
    d = domain.strip().lower()
    d = d.removeprefix("https://").removeprefix("http://")
    d = d.removeprefix("www.")
    return d.rstrip("/")


@dataclass(frozen=True)
class StoreMeta:
    """The bits of ``/meta.json`` we use: currency (required) and country."""

    currency: str | None
    country: str | None


def parse_store_meta(meta: dict[str, object]) -> StoreMeta:
    """Extract currency + country from a Shopify ``/meta.json`` payload."""
    currency = meta.get("currency")
    country = meta.get("country")
    return StoreMeta(
        currency=(
            currency.strip().upper()
            if isinstance(currency, str) and currency.strip()
            else None
        ),
        country=(
            country.strip().upper()
            if isinstance(country, str) and country.strip()
            else None
        ),
    )


def _listing_price(product: ShopifyProductRaw) -> Decimal:
    """The product's "from" price: the lowest positive variant price.

    Guaranteed to exist — ``ShopifyProductRaw`` rejects any product without at
    least one positive-priced variant, so this never sees an empty sequence.
    """
    return min(v.price for v in product.variants if v.price > 0)


def normalize_store(
    domain: str, meta: StoreMeta, *, now: datetime
) -> NormalizedStore:
    """Map a crawled domain + its meta into a canonical store row."""
    return NormalizedStore(
        domain=canonical_domain(domain),
        country=meta.country,
        last_crawled_at=now,
    )


def normalize_listing(
    product: ShopifyProductRaw,
    *,
    store_domain: str,
    currency: str | None,
    now: datetime,
) -> NormalizedListing:
    """Map one validated raw product into a canonical listing row.

    Note: this produces the listing only. It does NOT create or link a canonical
    ``products`` row — that is the matcher's job, called after persistence.
    """
    domain = canonical_domain(store_domain)
    return NormalizedListing(
        source=SOURCE,
        source_native_id=str(product.id),
        source_url=f"https://{domain}/products/{product.handle}",
        price=_listing_price(product),
        currency=currency,
        store_domain=domain,
        last_checked_at=now,
    )


def normalize_batch(
    products: list[ShopifyProductRaw],
    *,
    domain: str,
    meta: StoreMeta,
    now: datetime,
) -> tuple[NormalizedStore, list[NormalizedListing]]:
    """Normalize a whole validated batch from one store into (store, listings)."""
    store = normalize_store(domain, meta, now=now)
    listings = [
        normalize_listing(
            product, store_domain=domain, currency=meta.currency, now=now
        )
        for product in products
    ]
    return store, listings
