"""Canonical-product matcher — SEAM STUB (Phase 1).

Normalization produces an *unlinked* listing (``product_listings.product_id`` is
NULL). Linking that listing to a deduplicated canonical ``products`` row is this
module's job — deliberately kept out of normalization and persistence.

Phase 1 ships a no-op stub so the seam exists and callers are wired up. The real
matcher (fuzzy title match + CLIP image-embedding dedup, Phase 3) will resolve or
create the canonical product and return its id. Until then, ingested listings
remain unlinked by design — the ``orphan listings`` data-sanity check tracks how
many await matching.
"""

from __future__ import annotations

import uuid

import structlog
from sqlalchemy.orm import Session

from src.ingest.normalized import NormalizedListing

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


def match_listing_to_product(
    session: Session, listing: NormalizedListing
) -> uuid.UUID | None:
    """Return the canonical product id this listing belongs to, or None.

    STUB: always returns None (listing stays unlinked). Signature is final so the
    real implementation drops in without touching callers.
    """
    logger.debug(
        "matcher_stub_skip",
        source=listing.source.value,
        source_native_id=listing.source_native_id,
    )
    return None
