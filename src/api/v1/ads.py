"""Ad creative intelligence endpoints — STUBS in Phase 1 (full build Phase 2)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from src.api.deps import CurrentUser
from src.schemas.ad import AdOut
from src.schemas.common import Paginated

router = APIRouter(prefix="/ads", tags=["ads"])


@router.get("", response_model=Paginated[AdOut])
async def list_ads(_user: CurrentUser, page: int = 1) -> Paginated[AdOut]:
    # TODO(phase2): real ads with days_running derived on read.
    return Paginated[AdOut](items=[], total=0, page=page, page_size=20)


@router.get("/stores/{store_id}", response_model=Paginated[AdOut])
async def ads_for_store(
    store_id: uuid.UUID, _user: CurrentUser, page: int = 1
) -> Paginated[AdOut]:
    return Paginated[AdOut](items=[], total=0, page=page, page_size=20)


@router.get("/products/{product_id}", response_model=Paginated[AdOut])
async def ads_for_product(
    product_id: uuid.UUID, _user: CurrentUser, page: int = 1
) -> Paginated[AdOut]:
    return Paginated[AdOut](items=[], total=0, page=page, page_size=20)
