"""initial schema + timescaledb hypertable

Revision ID: 0001
Revises:
Create Date: 2026-06-13

Creates all Phase-1 tables (including ones later phases use), enables the
TimescaleDB extension, converts ``product_signals`` into a hypertable, and wires
compression + retention policies (left at conservative defaults — tuned later
once we have real signal volume).
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# --- Native ENUM types (created once, reused across tables) ---
plan_tier = postgresql.ENUM(
    "free", "starter", "pro", "agency", name="plan_tier", create_type=False
)
source_platform = postgresql.ENUM(
    "shopify", "amazon", "aliexpress", name="source_platform", create_type=False
)
ad_platform = postgresql.ENUM(
    "meta", "tiktok", "instagram", "pinterest", name="ad_platform", create_type=False
)
creative_type = postgresql.ENUM(
    "image", "video", "carousel", name="creative_type", create_type=False
)
signal_type = postgresql.ENUM(
    "ad_count",
    "amazon_bsr",
    "aliexpress_order_count",
    "store_count",
    "review_count",
    name="signal_type",
    create_type=False,
)
notification_type = postgresql.ENUM(
    "trend_alert",
    "price_drop",
    "competitor_alert",
    "system",
    name="notification_type",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()

    # TimescaleDB extension (image ships it; this enables it in our DB).
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE")

    for enum in (
        plan_tier,
        source_platform,
        ad_platform,
        creative_type,
        signal_type,
        notification_type,
    ):
        enum.create(bind, checkfirst=True)

    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("clerk_user_id", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column(
            "plan_tier", plan_tier, server_default="free", nullable=False
        ),
        sa.Column(
            "monthly_search_count",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_users_clerk_user_id", "users", ["clerk_user_id"], unique=True
    )

    op.create_table(
        "stores",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("domain", sa.String(255), nullable=False),
        sa.Column("theme", sa.String(255), nullable=True),
        sa.Column("country", sa.String(2), nullable=True),
        sa.Column("estimated_monthly_traffic", sa.Integer(), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("last_crawled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_stores_domain", "stores", ["domain"], unique=True)

    op.create_table(
        "products",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("canonical_image_url", sa.Text(), nullable=True),
        sa.Column("canonical_title", sa.Text(), nullable=False),
        sa.Column("category", sa.String(128), nullable=True),
        sa.Column("niche", sa.String(128), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "current_trend_score",
            sa.Float(),
            server_default="0",
            nullable=False,
        ),
        sa.Column("current_estimated_margin", sa.Float(), nullable=True),
        sa.Column("supplier_country", sa.String(2), nullable=True),
        sa.Column("estimated_shipping_days", sa.Integer(), nullable=True),
        sa.Column("embedding_id", sa.String(64), nullable=True),
    )
    op.create_index("ix_products_category", "products", ["category"])
    op.create_index("ix_products_niche", "products", ["niche"])
    op.create_index(
        "ix_products_current_trend_score", "products", ["current_trend_score"]
    )

    op.create_table(
        "product_listings",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source", source_platform, nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("source_native_id", sa.String(255), nullable=True),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("price", sa.Numeric(12, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_product_listings_product_id", "product_listings", ["product_id"]
    )
    # Idempotency guard: one listing per (source, native id).
    op.create_index(
        "uq_listing_source_native",
        "product_listings",
        ["source", "source_native_id"],
        unique=True,
        postgresql_where=sa.text("source_native_id IS NOT NULL"),
    )

    op.create_table(
        "ads",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column("platform", ad_platform, nullable=False),
        sa.Column("external_id", sa.String(255), nullable=False),
        sa.Column("advertiser_page_id", sa.String(255), nullable=True),
        sa.Column("advertiser_page_name", sa.String(255), nullable=True),
        sa.Column("creative_type", creative_type, nullable=False),
        sa.Column("creative_url", sa.Text(), nullable=True),
        sa.Column("landing_page_url", sa.Text(), nullable=True),
        sa.Column("ad_copy", sa.Text(), nullable=True),
        sa.Column("cta", sa.String(128), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_active_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "linked_product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "linked_store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("stores.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_ads_first_seen_at", "ads", ["first_seen_at"])
    op.create_index("ix_ads_last_seen_active_at", "ads", ["last_seen_active_at"])
    op.create_index("ix_ads_is_active", "ads", ["is_active"])
    op.create_index(
        "uq_ads_platform_external", "ads", ["platform", "external_id"], unique=True
    )

    op.create_table(
        "watchlist_items",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "alert_config",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_watchlist_items_user_id", "watchlist_items", ["user_id"]
    )
    op.create_index(
        "ix_watchlist_items_product_id", "watchlist_items", ["product_id"]
    )
    op.create_index(
        "uq_watchlist_user_product",
        "watchlist_items",
        ["user_id", "product_id"],
        unique=True,
    )

    op.create_table(
        "notifications",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("type", notification_type, nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_notifications_user_id", "notifications", ["user_id"]
    )
    op.create_index(
        "ix_notifications_created_at", "notifications", ["created_at"]
    )

    # --- product_signals: created as a plain table, then made a hypertable ---
    # NOTE: no other table may FK into this (TimescaleDB restriction). The
    # partition column `time` is part of the composite PK.
    op.create_table(
        "product_signals",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "time",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "product_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("products.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("signal_type", signal_type, nullable=False),
        sa.Column("source_platform", source_platform, nullable=True),
        sa.Column("value", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("id", "time", name="pk_product_signals"),
    )
    op.create_index(
        "ix_product_signals_time", "product_signals", ["time"]
    )
    op.create_index(
        "ix_product_signals_product_id", "product_signals", ["product_id"]
    )
    # Composite index for the core velocity query (product + type over time).
    op.create_index(
        "ix_product_signals_product_type_time",
        "product_signals",
        ["product_id", "signal_type", "time"],
    )

    # Convert to hypertable (7-day chunks).
    op.execute(
        "SELECT create_hypertable('product_signals', 'time', "
        "chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE)"
    )

    # Compression policy: compress chunks older than 30 days (90%+ storage win).
    op.execute(
        "ALTER TABLE product_signals SET ("
        "timescaledb.compress, "
        "timescaledb.compress_segmentby = 'product_id, signal_type')"
    )
    op.execute(
        "SELECT add_compression_policy('product_signals', INTERVAL '30 days')"
    )

    # Retention policy: drop raw signals older than 1 year (tune later).
    op.execute(
        "SELECT add_retention_policy('product_signals', INTERVAL '365 days')"
    )


def downgrade() -> None:
    op.execute("SELECT remove_retention_policy('product_signals', if_exists => TRUE)")
    op.execute(
        "SELECT remove_compression_policy('product_signals', if_exists => TRUE)"
    )
    op.drop_table("product_signals")
    op.drop_table("notifications")
    op.drop_table("watchlist_items")
    op.drop_table("ads")
    op.drop_table("product_listings")
    op.drop_table("products")
    op.drop_table("stores")
    op.drop_table("users")

    for enum in (
        notification_type,
        signal_type,
        creative_type,
        ad_platform,
        source_platform,
        plan_tier,
    ):
        enum.drop(op.get_bind(), checkfirst=True)
