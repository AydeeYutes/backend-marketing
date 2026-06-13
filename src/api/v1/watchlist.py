"""Watchlist endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, status
from sqlalchemy import select

from src.api.deps import CurrentUser, DbSession
from src.core.errors import ConflictError, NotFoundError
from src.models.watchlist import WatchlistItem
from src.schemas.watchlist import (
    WatchlistCreate,
    WatchlistItemOut,
    WatchlistUpdate,
)

router = APIRouter(prefix="/watchlist", tags=["watchlist"])


@router.get("", response_model=list[WatchlistItemOut])
async def list_watchlist(user: CurrentUser, db: DbSession) -> list[WatchlistItemOut]:
    rows = (
        await db.execute(
            select(WatchlistItem).where(WatchlistItem.user_id == user.id)
        )
    ).scalars().all()
    return [WatchlistItemOut.model_validate(r) for r in rows]


@router.post("", response_model=WatchlistItemOut, status_code=status.HTTP_201_CREATED)
async def add_watchlist(
    payload: WatchlistCreate, user: CurrentUser, db: DbSession
) -> WatchlistItemOut:
    existing = (
        await db.execute(
            select(WatchlistItem).where(
                WatchlistItem.user_id == user.id,
                WatchlistItem.product_id == payload.product_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("Product already in watchlist.")

    item = WatchlistItem(
        user_id=user.id,
        product_id=payload.product_id,
        alert_config=payload.alert_config,
    )
    db.add(item)
    await db.flush()
    return WatchlistItemOut.model_validate(item)


@router.patch("/{item_id}", response_model=WatchlistItemOut)
async def update_watchlist(
    item_id: uuid.UUID, payload: WatchlistUpdate, user: CurrentUser, db: DbSession
) -> WatchlistItemOut:
    item = await db.get(WatchlistItem, item_id)
    if item is None or item.user_id != user.id:
        raise NotFoundError("Watchlist item not found.")
    item.alert_config = payload.alert_config
    await db.flush()
    return WatchlistItemOut.model_validate(item)


@router.delete(
    "/{item_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None
)
async def delete_watchlist(
    item_id: uuid.UUID, user: CurrentUser, db: DbSession
) -> None:
    item = await db.get(WatchlistItem, item_id)
    if item is None or item.user_id != user.id:
        raise NotFoundError("Watchlist item not found.")
    await db.delete(item)
