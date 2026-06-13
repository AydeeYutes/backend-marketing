"""Golden-fixture contract test for the Shopify ingestion gates.

Runs against a REAL ephemeral PostgreSQL database — created, migrated with the
actual Alembic migrations, and dropped per session — not mocks. That is what
makes the idempotency assertion meaningful: it exercises the real
``INSERT ... ON CONFLICT`` against the real partial unique index.

The fixtures under ``tests/fixtures/shopify/`` are REAL ``/products.json`` and
``/meta.json`` responses captured from public stores (Allbirds, Gymshark,
Death Wish Coffee, Kith). Corrupted variants used by the validate-or-drop test
are derived from that real data, never hand-written wholesale.

Skips automatically when no Postgres is reachable, so unit-only local runs stay
green; CI points it at a real TimescaleDB.
"""

from __future__ import annotations

import copy
import json
import pathlib
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from src.core.config import settings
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


def _server_reachable() -> bool:
    try:
        engine = create_engine(settings.sync_database_url)
        with engine.connect():
            pass
        engine.dispose()
        return True
    except Exception:  # noqa: BLE001 - reachability probe must never hard-fail
        return False


# --------------------------------------------------------------------------- #
# Ephemeral, migrated database
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="session")
def migrated_db_url() -> Iterator[str]:
    """Create a throwaway DB, run ``alembic upgrade head``, drop it at teardown."""
    if not _server_reachable():
        pytest.skip("No Postgres reachable for contract test.")

    base = make_url(settings.sync_database_url)
    dbname = f"ecom_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(
        base.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{dbname}"'))

    test_url = base.set(database=dbname)
    original = settings.sync_database_url
    # alembic/env.py reads settings.sync_database_url; point it at the temp DB.
    settings.sync_database_url = test_url.render_as_string(hide_password=False)
    try:
        command.upgrade(Config("alembic.ini"), "head")
        yield settings.sync_database_url
    finally:
        settings.sync_database_url = original
        with admin.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :d AND pid <> pg_backend_pid()"
                ),
                {"d": dbname},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{dbname}"'))
        admin.dispose()


@pytest.fixture
def session_factory(migrated_db_url: str) -> Iterator[sessionmaker[Session]]:
    """A sessionmaker on the migrated DB, with canonical tables truncated first."""
    engine = create_engine(migrated_db_url)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    with maker() as session:
        session.execute(
            text(
                "TRUNCATE product_listings, products, stores "
                "RESTART IDENTITY CASCADE"
            )
        )
        session.commit()
    yield maker
    engine.dispose()


def _persist(
    maker: sessionmaker[Session],
    products_file: str,
    meta_file: str,
    *,
    domain: str = "example-store.com",
) -> int:
    """Full pipeline: parse -> normalize -> persist (committed). Returns kept count."""
    products = parse_products(_load(products_file), store_domain=domain)
    meta = parse_store_meta(_load(meta_file))
    store, listings = normalize_batch(products, domain=domain, meta=meta, now=NOW)
    with maker() as session:
        persist_batch(session, store, listings)
        session.commit()
    return len(listings)


def _table_counts(maker: sessionmaker[Session]) -> tuple[int, int]:
    with maker() as session:
        stores = session.execute(text("SELECT count(*) FROM stores")).scalar_one()
        listings = session.execute(
            text("SELECT count(*) FROM product_listings")
        ).scalar_one()
    return stores, listings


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
# 3. Idempotency — persist the fixture twice, counts identical (THE assertion)
# --------------------------------------------------------------------------- #
def test_persist_is_idempotent(session_factory: sessionmaker[Session]) -> None:
    kept = _persist(session_factory, "allbirds_sample.json", "allbirds_meta.json")
    first = _table_counts(session_factory)

    _persist(session_factory, "allbirds_sample.json", "allbirds_meta.json")
    second = _table_counts(session_factory)

    assert first == second, "re-running the same batch changed row counts"
    assert first == (1, kept)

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

    # A re-crawl refreshes last_checked_at without inserting.
    with session_factory() as session:
        checked = session.execute(
            text("SELECT count(*) FROM product_listings WHERE last_checked_at IS NOT NULL")
        ).scalar_one()
    assert checked == kept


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
    store, listings = normalize_batch(
        products, domain="corrupt.example", meta=meta, now=NOW
    )
    with session_factory() as session:
        persist_batch(session, store, listings)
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
# 5. No raw JSON ever lands in a canonical column — values are typed, not blobs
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

    assert isinstance(price, Decimal)  # numeric, not a stringified blob
    assert currency == "USD" and len(currency) == 3
    assert url.startswith("https://") and "{" not in url
    assert native_id.isdigit()
    assert store_id is not None  # FK resolved, not embedded JSON
    # The listing is unlinked until the matcher runs (Phase 1 by design).
    assert product_id is None
