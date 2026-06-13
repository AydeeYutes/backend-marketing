"""Raw, source-faithful Shopify schemas — the FIRST data-quality gate.

Everything scraped from a Shopify storefront's public ``/products.json`` is parsed
through :class:`ShopifyProductRaw`. A record either validates cleanly or is dropped
and logged (see ``parse_products``) — never coerced, never partially written.

These models are deliberately *source-faithful*: field names match Shopify's JSON
exactly. The mapping onto our canonical tables (``product_listings`` / ``stores``)
is a separate, independently testable step (``normalize.py``) — not done here.

Modelled against real fixtures captured from Allbirds, Gymshark, Death Wish Coffee
and Kith (``tests/fixtures/shopify/``). Decisions about which fields are optional
are justified inline from what those real responses actually contain.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import structlog
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)


class _ShopifyRawBase(BaseModel):
    """Shared config for every Shopify raw model.

    ``extra="ignore"``: Shopify returns dozens of fields we don't model
    (``options``, ``grams``, ``requires_shipping`` …). We ignore them rather than
    fail — forward-compatibility on fields we don't depend on.

    ``str_strip_whitespace``: a title of ``"   "`` must fail ``min_length=1`` like
    an empty one would, so whitespace-only required strings are treated as absent.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class ShopifyVariantRaw(_ShopifyRawBase):
    """A single purchasable variant. Correctness-critical field: ``price``."""

    id: int
    title: str | None = None
    sku: str | None = None
    available: bool = True
    # Shopify serializes money as strings ("60.00"). Parsed to Decimal so money
    # never touches a binary float. ge=0 rejects negative prices outright.
    price: Decimal = Field(ge=0)
    # Frequently null/empty in real data (310/350 Allbirds, all 1391 Kith
    # variants) -> optional. "" and null both mean "no sale price".
    compare_at_price: Decimal | None = None

    @field_validator("compare_at_price", mode="before")
    @classmethod
    def _empty_to_none(cls, v: object) -> object:
        if v in ("", None):
            return None
        return v


class ShopifyImageRaw(_ShopifyRawBase):
    """A product image. Correctness-critical field: ``src`` (a real image URL)."""

    id: int | None = None
    src: str
    width: int | None = None
    height: int | None = None

    @field_validator("src")
    @classmethod
    def _must_be_http_url(cls, v: str) -> str:
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("image src is not an http(s) URL")
        return v


class ShopifyProductRaw(_ShopifyRawBase):
    """One product from ``/products.json``.

    Required-for-correctness (kept required, never widened): ``id`` (becomes
    ``source_native_id``), ``title``, ``handle`` (builds the canonical product
    URL), and at least one ``variant`` carrying a positive price + one valid image.
    """

    # Shopify product ids are positive 64-bit ints. Non-empty/positive enforced.
    id: int = Field(gt=0)
    title: str = Field(min_length=1)
    # Needed to construct the canonical product URL
    # (https://{domain}/products/{handle}); present in 100% of fixtures.
    handle: str = Field(min_length=1)

    # --- Optional: present in our fixtures but NOT correctness-critical, and
    #     real stores legitimately omit or blank them (e.g. Gymshark ships 5
    #     products with an empty product_type). Modelled Optional, blanks -> None.
    vendor: str | None = None
    product_type: str | None = None
    body_html: str | None = None
    tags: list[str] = Field(default_factory=list)

    # ISO-8601 with offset (e.g. "2024-10-02T22:31:19-07:00"); normalized to UTC.
    created_at: datetime
    updated_at: datetime
    # Null when a product is unpublished -> optional.
    published_at: datetime | None = None

    # At least one variant is required; the positive-price check is below.
    variants: list[ShopifyVariantRaw] = Field(min_length=1)
    # Lenient on extras, strict on having one: malformed individual images are
    # dropped (see _drop_invalid_images), but a product with zero valid images
    # left is itself dropped (see _require_sellable_and_visual).
    images: list[ShopifyImageRaw] = Field(default_factory=list)

    @field_validator("vendor", "product_type", mode="before")
    @classmethod
    def _blank_to_none(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("images", mode="before")
    @classmethod
    def _drop_invalid_images(cls, v: object) -> object:
        """Keep only images with a usable http(s) ``src``; drop the rest.

        A single broken image URL must not sink an otherwise-good product — but
        the product-level "must have a real image" rule (below) still applies to
        whatever survives this filter.
        """
        if not isinstance(v, list):
            return v
        kept: list[object] = []
        for img in v:
            src = img.get("src") if isinstance(img, dict) else None
            if isinstance(src, str) and (
                src.startswith("http://") or src.startswith("https://")
            ):
                kept.append(img)
        return kept

    @field_validator("created_at", "updated_at", "published_at")
    @classmethod
    def _to_utc(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        # Naive timestamps are assumed UTC; aware ones are converted.
        if v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v.astimezone(timezone.utc)

    @model_validator(mode="after")
    def _require_sellable_and_visual(self) -> ShopifyProductRaw:
        if not any(v.price > 0 for v in self.variants):
            raise ValueError("no variant has a positive price")
        if not self.images:
            raise ValueError("no valid image URL")
        return self


def parse_products(
    raw: dict[str, object] | list[object],
    *,
    store_domain: str,
) -> list[ShopifyProductRaw]:
    """Parse a raw ``/products.json`` payload into validated products.

    Validate-or-drop: each product is validated independently. A record that
    fails is dropped and logged with the store domain, the product id (if we can
    read it), and the specific failing field(s). Valid records are returned; a
    bad record never blocks or partially-writes its neighbours.
    """
    products = raw.get("products") if isinstance(raw, dict) else raw
    if not isinstance(products, list):
        logger.warning(
            "shopify_payload_malformed",
            store_domain=store_domain,
            reason="missing top-level 'products' array",
        )
        return []

    validated: list[ShopifyProductRaw] = []
    for item in products:
        try:
            validated.append(ShopifyProductRaw.model_validate(item))
        except ValidationError as exc:
            product_id = item.get("id") if isinstance(item, dict) else None
            logger.warning(
                "shopify_product_dropped",
                store_domain=store_domain,
                product_id=product_id,
                errors=[
                    {"field": ".".join(str(p) for p in e["loc"]), "msg": e["msg"]}
                    for e in exc.errors()
                ],
            )
    return validated
