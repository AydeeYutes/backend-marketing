"""Amazon normalization — validated ``AmazonBestsellerRaw`` -> canonical rows.

Pure functions only: no DB, no clock, no network. The caller supplies the crawl
timestamp (``now``) and the Best-Sellers category (the page context, analogous to
Shopify's store domain). This keeps fetch / validate / normalize / persist as four
separately testable stages.

Amazon has no storefront, so listings carry ``store_domain=None``. Unlike Shopify,
each record also yields a time-series ``rank`` (the ``amazon_bsr`` signal); rather
than smuggle it through the canonical row shapes, ``normalize_batch`` returns it
alongside each pair so the task can attach the signal after the matcher resolves the
canonical product id.
"""

from __future__ import annotations

from datetime import datetime

from src.ingest.normalized import NormalizedListing, NormalizedProduct
from src.models.enums import SourcePlatform
from src.schemas.raw.amazon import AmazonBestsellerRaw

SOURCE = SourcePlatform.amazon

# A row ready to persist: the canonical-product candidate, its listing, and the
# Best-Sellers rank to record as an ``amazon_bsr`` signal once the product is known.
AmazonRow = tuple[NormalizedProduct, NormalizedListing, int]


def _product_url(asin: str) -> str:
    return f"https://www.amazon.com/dp/{asin}"


def normalize_product(
    product: AmazonBestsellerRaw, *, category: str
) -> NormalizedProduct:
    """Map one validated raw product into a canonical-product candidate.

    Category comes from the page being crawled (the Best-Sellers category), not the
    record. Supplier country is unknown from a list page -> None.
    """
    return NormalizedProduct(
        source=SOURCE,
        source_native_id=product.asin,
        canonical_title=product.title,
        canonical_image_url=product.image_url,
        category=category,
        supplier_country=None,
    )


def normalize_listing(
    product: AmazonBestsellerRaw, *, now: datetime
) -> NormalizedListing:
    """Map one validated raw product into a canonical listing row (store-less)."""
    return NormalizedListing(
        source=SOURCE,
        source_native_id=product.asin,
        source_url=_product_url(product.asin),
        price=product.price,
        currency=product.currency,
        store_domain=None,  # Amazon is a marketplace, not a tracked storefront
        last_checked_at=now,
    )


def normalize_batch(
    products: list[AmazonBestsellerRaw], *, category: str, now: datetime
) -> list[AmazonRow]:
    """Normalize a validated batch into ``(product_candidate, listing, rank)`` rows."""
    return [
        (
            normalize_product(product, category=category),
            normalize_listing(product, now=now),
            product.rank,
        )
        for product in products
    ]
