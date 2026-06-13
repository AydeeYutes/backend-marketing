"""Canonical product matching — cross-source dedup into ONE ``products`` row.

Phase 1: deterministic matching (no embeddings yet). The flow is always
*incoming product candidate -> attempt match -> link existing OR create new* —
a ``products`` row is never created without a prior match attempt.

Correctness-first / conservative by design: a missed match (a temporary
duplicate) is recoverable; a FALSE merge silently fuses two products' signals and
is far harder to unwind. So we only merge on agreement of more than one signal
(normalized title AND category) and otherwise create a new canonical product.

Phase 3 will add CLIP + Qdrant image similarity here (threshold in config).
"""

from __future__ import annotations

import uuid

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.ingest.normalized import NormalizedProduct
from src.models.product import Product, ProductListing

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


def normalize_title(title: str) -> str:
    """Casefold + collapse whitespace for comparison (not stored)."""
    return " ".join(title.split()).lower()


def match_or_create(session: Session, candidate: NormalizedProduct) -> uuid.UUID:
    """Return the canonical product id for a candidate, creating one if needed.

    Resolution order:
      1. Idempotent reuse — if this exact listing (source, source_native_id) is
         already linked to a product, reuse it. Keeps re-crawls from creating
         duplicate canonical rows.
      2. Deterministic match — an existing product with the same normalized title
         AND the same category. Conservative: two signals must agree.
      3. Otherwise create a new canonical product.
    """
    # 1. Idempotency: this listing already has a canonical product.
    existing = session.execute(
        select(ProductListing.product_id).where(
            ProductListing.source == candidate.source,
            ProductListing.source_native_id == candidate.source_native_id,
            ProductListing.product_id.isnot(None),
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    # 2. Deterministic cross-source match: normalized title + category agree.
    norm = normalize_title(candidate.canonical_title)
    matched = session.execute(
        select(Product.id).where(
            func.lower(func.btrim(Product.canonical_title)) == norm,
            func.coalesce(Product.category, "") == (candidate.category or ""),
        ).limit(1)
    ).scalar_one_or_none()
    if matched is not None:
        logger.info(
            "canonical_match_linked",
            source=candidate.source.value,
            source_native_id=candidate.source_native_id,
            product_id=str(matched),
            on="title+category",
        )
        return matched

    # 3. No match -> create a new canonical product.
    product = Product(
        canonical_title=candidate.canonical_title,
        canonical_image_url=candidate.canonical_image_url,
        category=candidate.category,
        niche=candidate.category,
        supplier_country=candidate.supplier_country,
    )
    session.add(product)
    session.flush()  # assign product.id
    logger.info(
        "canonical_product_created",
        source=candidate.source.value,
        source_native_id=candidate.source_native_id,
        product_id=str(product.id),
    )
    return product.id
