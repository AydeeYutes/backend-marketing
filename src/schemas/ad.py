"""Ad response schemas. ``days_running`` is derived on read, never stored."""

from __future__ import annotations

import uuid
from datetime import datetime

from src.schemas.common import CamelModel


class AdOut(CamelModel):
    id: uuid.UUID
    platform: str
    creative_type: str
    creative_url: str | None = None
    landing_page_url: str | None = None
    ad_copy: str | None = None
    cta: str | None = None
    advertiser_page_name: str | None = None
    first_seen_at: datetime
    last_seen_active_at: datetime
    is_active: bool
    days_running: int  # computed: (last_seen_active_at - first_seen_at).days

    @staticmethod
    def days_running_for(first_seen: datetime, last_seen_active: datetime) -> int:
        return max(0, (last_seen_active - first_seen).days)
