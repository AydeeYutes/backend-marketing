"""User response/request schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from src.schemas.common import CamelModel


class UserOut(CamelModel):
    id: uuid.UUID
    clerk_user_id: str
    email: str
    plan_tier: str
    monthly_search_count: int
    created_at: datetime


class UserSettings(CamelModel):
    plan_tier: str
    monthly_search_count: int
    email: str


class UserSettingsUpdate(CamelModel):
    email: str | None = None
