"""Enumerations shared across models, schemas, and services.

Each maps to a native PostgreSQL ENUM type (named for stable migrations).
"""

from __future__ import annotations

import enum


class PlanTier(str, enum.Enum):
    free = "free"
    starter = "starter"
    pro = "pro"
    agency = "agency"


class SourcePlatform(str, enum.Enum):
    shopify = "shopify"
    amazon = "amazon"
    aliexpress = "aliexpress"


class AdPlatform(str, enum.Enum):
    meta = "meta"
    tiktok = "tiktok"
    instagram = "instagram"
    pinterest = "pinterest"


class CreativeType(str, enum.Enum):
    image = "image"
    video = "video"
    carousel = "carousel"


class SignalType(str, enum.Enum):
    ad_count = "ad_count"
    amazon_bsr = "amazon_bsr"
    aliexpress_order_count = "aliexpress_order_count"
    store_count = "store_count"
    review_count = "review_count"
    # Estimated revenue per day (initial heuristic; replaced by real sales later).
    revenue = "revenue"


class NotificationType(str, enum.Enum):
    trend_alert = "trend_alert"
    price_drop = "price_drop"
    competitor_alert = "competitor_alert"
    system = "system"
