"""Competitive intelligence endpoints — STUBS in Phase 1 (full build Phase 3).

The reverse-image search (CLIP + Qdrant) is not implemented yet, but the routes
exist with the correct shapes so the frontend contract holds.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, UploadFile

from src.api.deps import CurrentUser, DbSession
from src.schemas.common import Paginated
from src.schemas.product import ProductSummary

router = APIRouter(prefix="/competitive", tags=["competitive"])


@router.post("/reverse-image-search", response_model=Paginated[ProductSummary])
async def reverse_image_search(
    _user: CurrentUser, image: UploadFile | None = None
) -> Paginated[ProductSummary]:
    # TODO(phase3): CLIP embed -> Qdrant filtered similarity search.
    return Paginated[ProductSummary](items=[], total=0, page=1, page_size=20)


@router.get("/products/{product_id}/stores", response_model=Paginated[dict])
async def product_stores(
    product_id: uuid.UUID, _user: CurrentUser, db: DbSession
) -> Paginated[dict]:
    # TODO(phase3): stores selling the same/similar product.
    return Paginated[dict](items=[], total=0, page=1, page_size=20)
