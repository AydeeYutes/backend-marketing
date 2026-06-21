"""Source-agnostic normalized rows — the output of any source normalizer.

These dataclasses are the contract between normalization (per-source) and
persistence (shared). They map 1:1 onto the canonical ``stores`` and
``product_listings`` columns, but carry NO ORM/session state — normalization
stays pure and trivially unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from src.models.enums import SourcePlatform


@dataclass(frozen=True)
class NormalizedStore:
    """A storefront row, keyed (for upsert) on ``domain``."""

    domain: str
    country: str | None
    last_crawled_at: datetime


@dataclass(frozen=True)
class NormalizedProduct:
    """A canonical-product *candidate* derived from one source record.

    The matcher (``src.services.matching_service``) consumes this to either link
    the listing to an existing canonical ``products`` row or create a new one.
    Carries the fields the canonical table actually stores (title/image/category/
    supplier_country); ``source`` + ``source_native_id`` correlate it to its
    listing for idempotent re-matching.
    """

    source: SourcePlatform
    source_native_id: str
    canonical_title: str
    canonical_image_url: str | None
    category: str | None
    supplier_country: str | None


@dataclass(frozen=True)
class NormalizedListing:
    """A per-source listing, keyed (for upsert) on ``(source, source_native_id)``.

    ``product_id`` is intentionally absent: linking a listing to a canonical
    ``products`` row is the matcher's job (``src.services.matching_service``).
    A freshly-ingested listing is unlinked until then.
    """

    source: SourcePlatform
    source_native_id: str
    source_url: str
    # Optional: Shopify always carries a price, but Amazon Best-Sellers list pages
    # frequently omit it (price lives on the detail page), so a listing may land
    # price-less. Mirrors the nullable ``product_listings.price`` column.
    price: Decimal | None
    currency: str | None
    # Resolved to a stores.id FK at persist time; None for sources without a store.
    store_domain: str | None
    last_checked_at: datetime
