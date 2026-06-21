"""Golden-fixture contract test for the Amazon ingestion gates + matcher.

Parser/normalize assertions run in-process against a structural Best-Sellers
fixture (see the fixture header for why it's hand-built, not captured). The
idempotency + matcher assertions run against a REAL ephemeral PostgreSQL database
(the shared ``session_factory`` fixture in tests/conftest.py), so the
``INSERT ... ON CONFLICT`` against the real partial unique index is exercised, not
mocked. They skip when no Postgres is reachable.

The single most important assertion is ``test_rank_comes_from_badge_not_position``:
the old stub used DOM/regex order as the BSR, which silently corrupted the
``amazon_bsr`` trend signal. Rank must come from the rendered "#N" badge.
"""

from __future__ import annotations

import pathlib
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from src.ingest.amazon import normalize_batch
from src.ingest.persistence import persist_listings
from src.models.enums import SignalType, SourcePlatform
from src.models.signal import ProductSignal
from src.schemas.raw.amazon import (
    AmazonBestsellerRaw,
    parse_bestseller_pages,
    parse_bestsellers,
)

FIXTURE_DIR = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "amazon"
NOW = datetime(2026, 6, 17, 12, 0, tzinfo=timezone.utc)
CATEGORY = "electronics"


def _html(name: str = "bestsellers_electronics.html") -> str:
    return (FIXTURE_DIR / name).read_text()


def _persist(maker: sessionmaker[Session]) -> list:
    """Full pipeline: parse -> normalize -> match -> persist + signals (committed)."""
    products = parse_bestsellers(_html(), category=CATEGORY)
    rows = normalize_batch(products, category=CATEGORY, now=NOW)
    pairs = [(p, listing) for p, listing, _ in rows]
    with maker() as session:
        product_prices = persist_listings(session, pairs, store_id=None)
        for (product_id, _price), (_p, _listing, rank) in zip(product_prices, rows):
            session.add(
                ProductSignal(
                    product_id=product_id,
                    signal_type=SignalType.amazon_bsr,
                    source_platform=SourcePlatform.amazon,
                    value=float(rank),
                )
            )
        session.commit()
    return rows


def _counts(maker: sessionmaker[Session]) -> tuple[int, int, int]:
    with maker() as session:
        products = session.execute(text("SELECT count(*) FROM products")).scalar_one()
        listings = session.execute(
            text("SELECT count(*) FROM product_listings")
        ).scalar_one()
        signals = session.execute(
            text("SELECT count(*) FROM product_signals")
        ).scalar_one()
    return products, listings, signals


# --------------------------------------------------------------------------- #
# 1. Parser extracts the expected products + key fields from the grid DOM.
# --------------------------------------------------------------------------- #
def test_parser_extracts_products_and_key_fields() -> None:
    products = parse_bestsellers(_html(), category=CATEGORY)

    assert len(products) == 3
    by_asin = {p.asin: p for p in products}
    fire = by_asin["B0FIRETV01"]
    assert isinstance(fire, AmazonBestsellerRaw)
    assert fire.title == "Fire TV Stick 4K streaming device"
    assert fire.rank == 1
    assert fire.price == Decimal("49.99")
    assert fire.image_url and fire.image_url.startswith("https://")
    # A ranked product with no list-page price still validates (price optional).
    assert by_asin["B0ECHODOT5"].price is None


# --------------------------------------------------------------------------- #
# 2. THE assertion: rank is the rendered "#N" badge, not DOM/list position.
#    The fixture renders the #2 item first, so a position-based parser would
#    label the first item rank 1 and silently corrupt the BSR signal.
# --------------------------------------------------------------------------- #
def test_rank_comes_from_badge_not_position() -> None:
    products = parse_bestsellers(_html(), category=CATEGORY)
    assert products[0].asin == "B0CHANKER1"  # rendered first in the DOM...
    assert products[0].rank == 2  # ...but its badge says #2, and we trust the badge
    assert {p.asin: p.rank for p in products} == {
        "B0CHANKER1": 2,
        "B0FIRETV01": 1,
        "B0ECHODOT5": 3,
    }


# --------------------------------------------------------------------------- #
# 3. Validate-or-drop — malformed faceouts are dropped, clean ones survive,
#    a markup change never raises.
# --------------------------------------------------------------------------- #
def test_validate_or_drop() -> None:
    html = """
    <div id="gridItemRoot">
      <span class="zg-bdg-text">#1</span>
      <a href="/good/dp/B0GOOD0001"><img alt="A valid product" src="https://x/i.jpg"/></a>
    </div>
    <div id="gridItemRoot">
      <span class="zg-bdg-text">#2</span>
      <a href="/notitle/dp/B0NOTITLE1"><img src="https://x/i.jpg"/></a>
    </div>
    <div id="gridItemRoot">
      <a href="/norank/dp/B0NORANK01"><img alt="No rank badge" src="https://x/i.jpg"/></a>
    </div>
    <div id="gridItemRoot">
      <span class="zg-bdg-text">#4</span>
      <span>a faceout with no /dp/ link at all</span>
    </div>
    """
    products = parse_bestsellers(html, category=CATEGORY)
    # Only the well-formed faceout survives: no-title and no-rank are dropped at
    # validation; the link-less node never becomes a candidate.
    assert {p.asin for p in products} == {"B0GOOD0001"}


def test_empty_html_returns_empty() -> None:
    assert parse_bestsellers("", category=CATEGORY) == []


# --------------------------------------------------------------------------- #
# 4. Pagination dedup — same ASIN across pages collapses to the best (lowest) rank.
# --------------------------------------------------------------------------- #
def test_pagination_dedups_keeping_best_rank() -> None:
    page2 = """
    <div id="gridItemRoot">
      <span class="zg-bdg-text">#51</span>
      <a href="/dup/dp/B0FIRETV01"><img alt="Fire TV Stick 4K streaming device" src="https://x/i.jpg"/></a>
    </div>
    """
    products = parse_bestseller_pages([_html(), page2], category=CATEGORY)
    assert len(products) == 3  # the duplicate ASIN did not add a row
    fire = next(p for p in products if p.asin == "B0FIRETV01")
    assert fire.rank == 1  # kept the better rank from page 1, not #51
    assert [p.rank for p in products] == [1, 2, 3]  # returned sorted by rank


# --------------------------------------------------------------------------- #
# 5. Idempotency (DB) — re-crawling never duplicates products/listings (matcher +
#    ON CONFLICT). BSR signals are append-only BY DESIGN, so they DO grow.
# --------------------------------------------------------------------------- #
def test_persist_is_idempotent_except_append_only_signals(
    session_factory: sessionmaker[Session],
) -> None:
    rows = _persist(session_factory)
    products1, listings1, signals1 = _counts(session_factory)
    assert (products1, listings1, signals1) == (len(rows), len(rows), len(rows))

    _persist(session_factory)
    products2, listings2, signals2 = _counts(session_factory)

    # Canonical products + listings are stable across re-crawls...
    assert (products2, listings2) == (products1, listings1)
    # ...but signals are append-only time-series, so the second crawl adds more.
    assert signals2 == signals1 * 2

    with session_factory() as session:
        dupes = session.execute(
            text(
                "SELECT count(*) FROM ("
                "  SELECT source, source_native_id FROM product_listings"
                "  GROUP BY 1, 2 HAVING count(*) > 1"
                ") d"
            )
        ).scalar_one()
        store_ids = session.execute(
            text("SELECT count(*) FROM product_listings WHERE store_id IS NOT NULL")
        ).scalar_one()
    assert dupes == 0
    assert store_ids == 0  # Amazon listings are store-less


# --------------------------------------------------------------------------- #
# 6. Canonical columns are typed + linked (no raw blobs, matcher linked product).
# --------------------------------------------------------------------------- #
def test_canonical_rows_typed_and_linked(
    session_factory: sessionmaker[Session],
) -> None:
    _persist(session_factory)
    with session_factory() as session:
        source, native_id, url, product_id = session.execute(
            text(
                "SELECT source, source_native_id, source_url, product_id "
                "FROM product_listings WHERE source_native_id = 'B0FIRETV01'"
            )
        ).one()
        title, image = session.execute(
            text(
                "SELECT canonical_title, canonical_image_url "
                "FROM products WHERE id = :id"
            ),
            {"id": product_id},
        ).one()
        bsr = session.execute(
            text(
                "SELECT value FROM product_signals "
                "WHERE product_id = :id AND signal_type = 'amazon_bsr'"
            ),
            {"id": product_id},
        ).scalar_one()

    assert source == "amazon"
    assert url == "https://www.amazon.com/dp/B0FIRETV01" and "{" not in url
    assert product_id is not None  # matcher linked it to a canonical product
    assert title == "Fire TV Stick 4K streaming device"
    assert image and image.startswith("http")
    assert bsr == 1.0  # the real badge rank landed as the signal value
