"""Ad creatives observed running on social platforms.

``days_running`` is intentionally NOT stored — it is derived on read from
``first_seen_at`` / ``last_seen_active_at`` (see schemas.ad).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, Enum as SAEnum
from sqlalchemy import ForeignKey, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db import Base
from src.models.enums import AdPlatform, CreativeType


class Ad(Base):
    __tablename__ = "ads"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    platform: Mapped[AdPlatform] = mapped_column(
        SAEnum(AdPlatform, name="ad_platform"), nullable=False
    )
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    advertiser_page_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    advertiser_page_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    creative_type: Mapped[CreativeType] = mapped_column(
        SAEnum(CreativeType, name="creative_type"), nullable=False
    )
    creative_url: Mapped[str | None] = mapped_column(Text, nullable=True)  # R2
    landing_page_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    ad_copy: Mapped[str | None] = mapped_column(Text, nullable=True)
    cta: Mapped[str | None] = mapped_column(String(128), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), index=True, nullable=False
    )
    last_seen_active_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), index=True, nullable=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, index=True, nullable=False, server_default=text("true")
    )
    linked_product_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    linked_store_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("stores.id", ondelete="SET NULL"), nullable=True
    )
