"""User endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from src.api.deps import CurrentUser, DbSession
from src.schemas.user import UserOut, UserSettings, UserSettingsUpdate

router = APIRouter(prefix="/user", tags=["user"])


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


@router.get("/settings", response_model=UserSettings)
async def get_settings(user: CurrentUser) -> UserSettings:
    return UserSettings(
        plan_tier=user.plan_tier.value,
        monthly_search_count=user.monthly_search_count,
        email=user.email,
    )


@router.patch("/settings", response_model=UserSettings)
async def update_settings(
    payload: UserSettingsUpdate, user: CurrentUser, db: DbSession
) -> UserSettings:
    if payload.email is not None:
        user.email = payload.email
    await db.flush()
    return UserSettings(
        plan_tier=user.plan_tier.value,
        monthly_search_count=user.monthly_search_count,
        email=user.email,
    )
