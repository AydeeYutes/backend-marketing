"""Golden-fixture contract test for the Shopify ingestion gates + matcher.

Runs against a REAL ephemeral PostgreSQL database (created, migrated, dropped per
session via the shared ``session_factory`` fixture in tests/conftest.py) — not
mocks — so the idempotency assertion is meaningful: it exercises the real
``INSERT ... ON CONFLICT`` against the real partial unique index, plus the
match-or-create canonical path.

The fixtures under ``tests/fixtures/shopify/`` are REAL ``/products.json`` and
``/meta.json`` responses captured from public stores (Allbirds, Gymshark,
Death Wish Coffee, Kith). Corrupted variants used by the validate-or-drop test
are derived from that real data, never hand-written wholesale.
"""

from __future__ import annotations

import copy
import json
import pathlib
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from src.ingest.persistence import persist_batch
from src.ingest.shopify import normalize_batch, parse_store_meta
from src.schemas.raw.shopify import ShopifyProductRaw, parse_products

FIXTURE_DIR = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "shopify"
# Deterministic crawl timestamp (normalization is pure; the clock is injected).
NOW = datetime(2026, 6, 13, 12, 0, tzinfo=timezone.utc)
STORE_FIXTURES = [
    ("allbirds_sample.json", "allbirds_meta.json"),
    ("gymshark_sample.json", "gymshark_meta.json"),
    ("deathwishcoffee_sample.json", "deathwishcoffee_meta.json"),
    ("kith_sample.json", "kith_meta.json"),
]


def _load(name: str) -> dict[str, object]:
    return json.loads((FIXTURE_DIR / name).read_text())


def _persist(
    maker: sessionmaker[Session],
    products_file: str,
    meta_file: str,
    *,
    domain: str = "example-store.com",
) -> int:
    """Full pipeline: parse -> normalize -> match -> persist (committed)."""
    products = parse_products(_load(products_file), store_domain=domain)
    meta = parse_store_meta(_load(meta_file))
    store, pairs = normalize_batch(products, domain=domain, meta=meta, now=NOW)
    with maker() as session:
        persist_batch(session, store, pairs)
        session.commit()
    return len(pairs)


def _counts(maker: sessionmaker[Session]) -> tuple[int, int, int]:
    with maker() as session:
        stores = session.execute(text("SELECT count(*) FROM stores")).scalar_one()
        products = session.execute(
            text("SELECT count(*) FROM products")
        ).scalar_one()
        listings = session.execute(
            text("SELECT count(*) FROM product_listings")
        ).scalar_one()
    return stores, products, listings


# --------------------------------------------------------------------------- #
# 1. Parser extracts the expected products + key fields
# --------------------------------------------------------------------------- #
def test_parser_extracts_products_and_key_fields() -> None:
    raw = _load("products_sample.json")
    products = parse_products(raw, store_domain="allbirds.com")

    assert len(products) == len(raw["products"]) == 50
    first = products[0]
    assert isinstance(first, ShopifyProductRaw)
    assert first.id > 0
    assert first.title
    assert first.handle
    assert first.created_at.tzinfo == timezone.utc  # parsed to UTC
    assert any(v.price > 0 for v in first.variants)


# --------------------------------------------------------------------------- #
# 2. Every record in the real fixtures passes ShopifyProductRaw (zero dropped)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("products_file,_meta", STORE_FIXTURES)
def test_every_real_record_validates(products_file: str, _meta: str) -> None:
    raw = _load(products_file)
    products = parse_products(raw, store_domain="store.example")
    assert len(products) == len(raw["products"])  # nothing dropped from real data


# --------------------------------------------------------------------------- #
# 3. Idempotency — persist the fixture twice, counts identical (THE assertion).
#    Covers stores, canonical products, AND listings (the matcher must not
#    create duplicate products on re-crawl).
# --------------------------------------------------------------------------- #
def test_persist_is_idempotent(session_factory: sessionmaker[Session]) -> None:
    kept = _persist(session_factory, "allbirds_sample.json", "allbirds_meta.json")
    first = _counts(session_factory)

    _persist(session_factory, "allbirds_sample.json", "allbirds_meta.json")
    second = _counts(session_factory)

    assert first == second, "re-running the same batch changed row counts"
    stores, products, listings = first
    assert (stores, listings) == (1, kept)
    assert products == kept  # distinct titles -> 1 canonical product per listing

    with session_factory() as session:
        dupes = session.execute(
            text(
                "SELECT count(*) FROM ("
                "  SELECT source, source_native_id FROM product_listings"
                "  GROUP BY 1, 2 HAVING count(*) > 1"
                ") d"
            )
        ).scalar_one()
    assert dupes == 0


# --------------------------------------------------------------------------- #
# 4. Validate-or-drop — corrupt real records are dropped; clean ones persist;
#    nothing partial is written.
# --------------------------------------------------------------------------- #
def test_validate_or_drop(session_factory: sessionmaker[Session]) -> None:
    raw = copy.deepcopy(_load("products_sample.json"))
    sample = raw["products"][:6]

    del sample[0]["title"]  # missing required title
    for variant in sample[1]["variants"]:
        variant["price"] = "-1.00"  # no positive-priced variant
    sample[2]["id"] = None  # null native id

    corrupt_ids = {str(sample[0].get("id")), str(sample[2].get("id"))}
    clean_ids = {str(sample[i]["id"]) for i in (3, 4, 5)}

    products = parse_products({"products": sample}, store_domain="corrupt.example")
    assert len(products) == 3  # exactly the 3 corrupt records dropped

    meta = parse_store_meta(_load("allbirds_meta.json"))
    store, pairs = normalize_batch(
        products, domain="corrupt.example", meta=meta, now=NOW
    )
    with session_factory() as session:
        persist_batch(session, store, pairs)
        session.commit()

    with session_factory() as session:
        persisted = set(
            session.execute(
                text("SELECT source_native_id FROM product_listings")
            ).scalars()
        )

    assert persisted == clean_ids  # only clean records landed
    assert persisted.isdisjoint(corrupt_ids)  # nothing partial from corrupt ones
    assert len(persisted) == 3


# --------------------------------------------------------------------------- #
# 5. No raw JSON in canonical columns — values are typed, and the matcher links
#    each listing to a canonical product carrying title + image.
# --------------------------------------------------------------------------- #
def test_no_raw_json_in_canonical_columns(
    session_factory: sessionmaker[Session],
) -> None:
    _persist(session_factory, "allbirds_sample.json", "allbirds_meta.json")

    with session_factory() as session:
        price, currency, url, native_id, store_id, product_id = session.execute(
            text(
                "SELECT price, currency, source_url, source_native_id, "
                "store_id, product_id FROM product_listings LIMIT 1"
            )
        ).one()
        title, image, supplier_country = session.execute(
            text(
                "SELECT canonical_title, canonical_image_url, supplier_country "
                "FROM products WHERE id = :id"
            ),
            {"id": product_id},
        ).one()

    assert isinstance(price, Decimal)  # numeric, not a stringified blob
    assert currency == "USD" and len(currency) == 3
    assert url.startswith("https://") and "{" not in url
    assert native_id.isdigit()
    assert store_id is not None  # FK resolved, not embedded JSON
    assert product_id is not None  # matcher linked it to a canonical product
    assert title and "{" not in title  # real title, not raw JSON
    assert image is None or image.startswith("http")
    assert supplier_country == "US"
