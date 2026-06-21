"""Raw, source-faithful Amazon Best-Sellers schemas — the FIRST data-quality gate.

Amazon has no public catalog JSON, so this stage does two jobs Shopify gets for
free: (1) a real DOM parse of the Best-Sellers grid (``selectolax``) replacing the
old regex ASIN-sweep, and (2) validation of each extracted item through
:class:`AmazonBestsellerRaw`. A record either validates cleanly or is dropped and
logged (see ``parse_bestsellers``) — never coerced, never partially written.

Implemented defensively at every layer: Amazon rotates its markup, so a selector
that stops matching degrades to "fewer rows," never a crash. The single
correctness-critical field is ``rank`` — it is the real ``#N`` Best-Sellers badge
(the ``amazon_bsr`` signal that feeds the trend score), NOT list position, which the
Phase-1 stub incorrectly used.

The mapping onto our canonical tables is a separate, independently testable step
(``src.ingest.amazon``) — not done here.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from selectolax.parser import HTMLParser, Node

logger: structlog.stdlib.BoundLogger = structlog.get_logger(__name__)

# A valid ASIN is exactly 10 chars of [A-Z0-9]; the dp-link form is the anchor.
_ASIN_RE = re.compile(r"/dp/([A-Z0-9]{10})")
_RANK_RE = re.compile(r"#\s*([\d,]+)")
_PRICE_RE = re.compile(r"[\d,]+\.?\d*")

# Best-effort item-container selectors. Amazon reuses id="gridItemRoot" per
# faceout; the class is the older grid markup. We try both so a markup rotation on
# one still leaves the other working.
_ITEM_SELECTORS = (
    "div#gridItemRoot",
    "li.zg-item-immersion",
    ".zg-grid-general-faceout",
)


class AmazonBestsellerRaw(BaseModel):
    """One product extracted from a Best-Sellers grid item.

    Required-for-correctness (kept required, never widened): ``asin`` (becomes
    ``source_native_id`` and builds the URL), ``title``, and ``rank`` (the BSR
    signal). ``image_url`` and ``price`` are genuinely often absent on list pages,
    so they are optional — a price-less but ranked product is still useful.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    asin: str = Field(pattern=r"^[A-Z0-9]{10}$")
    title: str = Field(min_length=1)
    # Best-Sellers Rank: lower = better. Positive int parsed from the "#N" badge.
    rank: int = Field(gt=0)
    image_url: str | None = None
    price: Decimal | None = Field(default=None, ge=0)
    currency: str = "USD"

    @field_validator("image_url", mode="before")
    @classmethod
    def _http_url_or_none(cls, v: object) -> object:
        if isinstance(v, str) and (v.startswith("http://") or v.startswith("https://")):
            return v
        return None  # blank / data-URI / relative -> treat as absent, don't fail


def _text(node: Node | None) -> str:
    return node.text(strip=True) if node is not None else ""


def _first_match(item: Node, selectors: tuple[str, ...]) -> Node | None:
    for sel in selectors:
        found = item.css_first(sel)
        if found is not None:
            return found
    return None


def _extract_asin(item: Node) -> str | None:
    for link in item.css("a[href]"):
        match = _ASIN_RE.search(link.attributes.get("href") or "")
        if match:
            return match.group(1)
    return None


def _extract_rank(item: Node) -> int | None:
    badge = _first_match(item, ("span.zg-bdg-text", ".zg-badge-text", ".zg-bdg-text"))
    match = _RANK_RE.search(_text(badge) or item.text())
    if not match:
        return None
    try:
        return int(match.group(1).replace(",", ""))
    except ValueError:
        return None


def _extract_title(item: Node) -> str | None:
    # The faceout title is reliably the image alt text; fall back to the link text.
    img = item.css_first("img")
    if img is not None:
        alt = (img.attributes.get("alt") or "").strip()
        if alt:
            return alt
    link = _first_match(item, ("a.a-link-normal", "a[title]", "a[href]"))
    return _text(link) or None


def _extract_image(item: Node) -> str | None:
    img = item.css_first("img")
    if img is None:
        return None
    return img.attributes.get("src") or img.attributes.get("data-src")


def _extract_price(item: Node) -> Decimal | None:
    node = _first_match(
        item,
        ("span.a-price span.a-offscreen", "span.a-offscreen", "span.p13n-sc-price"),
    )
    match = _PRICE_RE.search(_text(node))
    if not match:
        return None
    try:
        return Decimal(match.group(0).replace(",", ""))
    except InvalidOperation:
        return None


def _extract_items(html: str) -> list[dict[str, object]]:
    """Pull raw field dicts out of every Best-Sellers grid item in one page."""
    tree = HTMLParser(html)
    items: list[Node] = []
    for sel in _ITEM_SELECTORS:
        items = tree.css(sel)
        if items:
            break
    rows: list[dict[str, object]] = []
    for item in items:
        asin = _extract_asin(item)
        if asin is None:
            continue  # no dp link -> not a product faceout
        rows.append(
            {
                "asin": asin,
                "title": _extract_title(item),
                "rank": _extract_rank(item),
                "image_url": _extract_image(item),
                "price": _extract_price(item),
            }
        )
    return rows


def parse_bestsellers(html: str, *, category: str) -> list[AmazonBestsellerRaw]:
    """Parse one Best-Sellers page into validated rows (validate-or-drop).

    Each extracted item is validated independently. A record that fails (missing
    title, unparseable rank, malformed ASIN) is dropped and logged with the
    category, the ASIN if we have it, and the failing field(s). A markup change
    that breaks extraction yields ``[]`` rather than raising.
    """
    if not html:
        return []

    validated: list[AmazonBestsellerRaw] = []
    for item in _extract_items(html):
        try:
            validated.append(AmazonBestsellerRaw.model_validate(item))
        except ValidationError as exc:
            logger.warning(
                "amazon_product_dropped",
                category=category,
                asin=item.get("asin"),
                errors=[
                    {"field": ".".join(str(p) for p in e["loc"]), "msg": e["msg"]}
                    for e in exc.errors()
                ],
            )
    logger.info("amazon_parsed", category=category, count=len(validated))
    return validated


def parse_bestseller_pages(
    pages: list[str], *, category: str
) -> list[AmazonBestsellerRaw]:
    """Parse + dedup multiple Best-Sellers pages for one category.

    Ranks are read per-item from the page badge (page 2 starts at #51), so they
    stay correct across pages. Deduped by ASIN, keeping the best (lowest) rank.
    """
    best: dict[str, AmazonBestsellerRaw] = {}
    for html in pages:
        for product in parse_bestsellers(html, category=category):
            existing = best.get(product.asin)
            if existing is None or product.rank < existing.rank:
                best[product.asin] = product
    return sorted(best.values(), key=lambda p: p.rank)
