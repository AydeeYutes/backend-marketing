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
class NormalizedListing:
    """A per-source listing, keyed (for upsert) on ``(source, source_native_id)``.

    ``product_id`` is intentionally absent: linking a listing to a canonical
    ``products`` row is the matcher's job (``src.ingest.matcher``), run after
    persistence. A freshly-ingested listing is unlinked until then.
    """

    source: SourcePlatform
    source_native_id: str
    source_url: str
    price: Decimal
    currency: str | None
    # Resolved to a stores.id FK at persist time; None for sources without a store.
    store_domain: str | None
    last_checked_at: datetime
