"""Internal, read-only data-inspection dashboard (dev tool — NOT a product feature).

A single-file Streamlit app for visually verifying scraped data quality against
the dev Postgres. It reuses the app's own config + SQLAlchemy models, opens
connections in READ-ONLY mode, and only ever runs SELECTs. It degrades
gracefully when an optional table (e.g. ``scrape_quarantine``) doesn't exist yet.

Run:
    streamlit run tools/inspection/dashboard.py
or, in this Docker-only environment:
    make dashboard            # -> http://localhost:8501

Reads the DB connection from ``src.core.config.settings`` (SYNC_DATABASE_URL,
which comes from .env). Nothing here writes, deploys, or authenticates — local
single-user scope only.
"""

from __future__ import annotations

import logging
import pathlib
import sys
from typing import Any

# Make the project root importable regardless of how Streamlit sets sys.path.
_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402
from sqlalchemy import Engine, create_engine, event, text  # noqa: E402

from src.core.config import settings  # noqa: E402
from src.models.enums import SourcePlatform  # noqa: E402

logger = logging.getLogger("inspection.dashboard")

# Absolute cap so a bad filter can never pull the whole table, even before paging.
HARD_LIMIT = 5000
SORT_COLUMNS = {
    "revenue (7d)": "revenue_7d",
    "trend score": "p.current_trend_score",
    "price": "l.price",
    "first_seen_at": "l.first_seen_at",
    "last_checked_at": "l.last_checked_at",
}


# --------------------------------------------------------------------------- #
# Connection (read-only) + query helpers
# --------------------------------------------------------------------------- #
@st.cache_resource
def get_engine() -> Engine:
    """A sync engine whose every connection is forced into read-only mode."""
    engine = create_engine(settings.sync_database_url, pool_pre_ping=True)

    @event.listens_for(engine, "connect")
    def _force_readonly(dbapi_conn: Any, _record: Any) -> None:
        # Belt-and-braces: even a stray UPDATE would be rejected by Postgres.
        cur = dbapi_conn.cursor()
        cur.execute("SET default_transaction_read_only = on")
        cur.close()

    return engine


def run_query(sql: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
    """Execute a SELECT and return a DataFrame; surface errors in the UI."""
    try:
        with get_engine().connect() as conn:
            return pd.read_sql(text(sql), conn, params=params or {})
    except Exception as exc:  # noqa: BLE001 - dev tool must not crash on bad DB state
        logger.exception("inspection_query_failed")
        st.error(f"Query failed: {exc}")
        return pd.DataFrame()


def scalar(sql: str, params: dict[str, Any] | None = None, default: Any = 0) -> Any:
    df = run_query(sql, params)
    if df.empty or df.iloc[0, 0] is None:
        return default
    return df.iloc[0, 0]


@st.cache_data(ttl=60)
def table_exists(name: str) -> bool:
    return not run_query(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_name = :n",
        {"n": name},
    ).empty


@st.cache_data(ttl=30)
def distinct_supplier_countries() -> list[str]:
    df = run_query(
        "SELECT DISTINCT supplier_country FROM products "
        "WHERE supplier_country IS NOT NULL ORDER BY 1"
    )
    return [] if df.empty else df.iloc[:, 0].dropna().tolist()


@st.cache_data(ttl=30)
def price_bounds() -> tuple[float, float]:
    df = run_query(
        "SELECT COALESCE(MIN(price), 0), COALESCE(MAX(price), 0) "
        "FROM product_listings WHERE price IS NOT NULL"
    )
    if df.empty:
        return 0.0, 0.0
    return float(df.iloc[0, 0]), float(df.iloc[0, 1])


# --------------------------------------------------------------------------- #
# Section 1 — headline health metrics
# --------------------------------------------------------------------------- #
def render_metrics(stale_days: int, has_quarantine: bool) -> None:
    st.subheader("Health metrics")

    total_products = scalar("SELECT count(*) FROM products")
    total_listings = scalar("SELECT count(*) FROM product_listings")
    duplicates = scalar(
        "SELECT COALESCE(sum(cnt - 1), 0) FROM ("
        "  SELECT count(*) AS cnt FROM product_listings"
        "  WHERE source_native_id IS NOT NULL"
        "  GROUP BY source, source_native_id HAVING count(*) > 1"
        ") d"
    )
    orphans = scalar(
        "SELECT count(*) FROM product_listings l "
        "LEFT JOIN products p ON p.id = l.product_id WHERE p.id IS NULL"
    )
    stale = scalar(
        "SELECT count(*) FROM product_listings "
        "WHERE last_checked_at IS NOT NULL "
        "AND last_checked_at < now() - make_interval(days => :d)",
        {"d": stale_days},
    )
    quarantine_total = (
        scalar("SELECT count(*) FROM scrape_quarantine") if has_quarantine else None
    )

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Canonical products", f"{total_products:,}")
    c2.metric("Listings", f"{total_listings:,}")
    c3.metric(
        "Duplicate keys",
        f"{duplicates:,}",
        delta=None if duplicates == 0 else "must be 0",
        delta_color="inverse",
    )
    c4.metric("Orphan / unlinked", f"{orphans:,}")
    c5.metric(f"Stale (>{stale_days}d)", f"{stale:,}")
    c6.metric(
        "Quarantined", "n/a" if quarantine_total is None else f"{quarantine_total:,}"
    )

    if duplicates and duplicates > 0:
        st.error(
            f"⚠️ {duplicates} duplicate (source, source_native_id) listings — "
            "the idempotency guarantee is broken. Investigate before crawling more."
        )

    # Per-source null rates on critical columns (price/native_id from listings;
    # title/image from the linked canonical product, NULL while unlinked).
    null_rates = run_query(
        """
        SELECT
            l.source::text AS source,
            count(*) AS listings,
            round(100.0 * count(*) FILTER (WHERE l.price IS NULL)
                  / greatest(count(*), 1), 1) AS null_price_pct,
            round(100.0 * count(*) FILTER (WHERE l.source_native_id IS NULL)
                  / greatest(count(*), 1), 1) AS null_native_id_pct,
            round(100.0 * count(*) FILTER
                  (WHERE p.canonical_title IS NULL OR p.canonical_title = '')
                  / greatest(count(*), 1), 1) AS null_title_pct,
            round(100.0 * count(*) FILTER (WHERE p.canonical_image_url IS NULL)
                  / greatest(count(*), 1), 1) AS null_image_pct
        FROM product_listings l
        LEFT JOIN products p ON p.id = l.product_id
        GROUP BY l.source
        ORDER BY l.source
        """
    )
    st.caption("Critical-column null rate (%), per source")
    if null_rates.empty:
        st.info("No listings yet.")
    else:
        st.dataframe(null_rates, hide_index=True, use_container_width=True)
    st.caption(
        "Note: title/image are canonical-product fields, so they read as null "
        "for listings not yet linked by the matcher (expected in Phase 1)."
    )


# --------------------------------------------------------------------------- #
# Section 2 — filterable listing table
# --------------------------------------------------------------------------- #
def build_filters(has_quarantine: bool) -> dict[str, Any]:
    st.sidebar.header("Filters")
    sources = st.sidebar.multiselect(
        "Source", [s.value for s in SourcePlatform], default=[]
    )
    pmin, pmax = price_bounds()
    if pmax > pmin:
        price_range = st.sidebar.slider(
            "Price range", min_value=float(pmin), max_value=float(pmax),
            value=(float(pmin), float(pmax)),
        )
    else:
        price_range = (pmin, pmax)
        st.sidebar.caption("Price slider hidden (no price spread yet).")
    countries = st.sidebar.multiselect(
        "Supplier country", distinct_supplier_countries(), default=[]
    )
    issues_only = st.sidebar.toggle("Critical-field issues only", value=False)
    dupes_only = st.sidebar.toggle("Duplicates only", value=False)
    quarantined_only = (
        st.sidebar.toggle("Quarantined only", value=False)
        if has_quarantine
        else False
    )
    search = st.sidebar.text_input("Search title", value="").strip()
    sort_by = st.sidebar.selectbox("Sort by", list(SORT_COLUMNS), index=0)
    descending = st.sidebar.toggle("Descending", value=True)
    page_size = st.sidebar.selectbox("Page size", [25, 50, 100, 200], index=1)
    return {
        "sources": sources,
        "price_range": price_range,
        "countries": countries,
        "issues_only": issues_only,
        "dupes_only": dupes_only,
        "quarantined_only": quarantined_only,
        "search": search,
        "sort_by": sort_by,
        "descending": descending,
        "page_size": page_size,
    }


def _where_clauses(f: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if f["sources"]:
        clauses.append("l.source::text = ANY(:sources)")
        params["sources"] = f["sources"]
    pmin, pmax = f["price_range"]
    # Keep null-price rows visible (they're caught by the issues toggle instead).
    clauses.append("(l.price IS NULL OR l.price BETWEEN :pmin AND :pmax)")
    params["pmin"], params["pmax"] = pmin, pmax
    if f["countries"]:
        clauses.append("p.supplier_country = ANY(:countries)")
        params["countries"] = f["countries"]
    if f["issues_only"]:
        clauses.append(
            "(l.price IS NULL OR l.source_native_id IS NULL "
            "OR p.canonical_title IS NULL OR p.canonical_title = '' "
            "OR p.canonical_image_url IS NULL)"
        )
    if f["dupes_only"]:
        clauses.append(
            "EXISTS (SELECT 1 FROM product_listings d "
            "WHERE d.source = l.source AND d.source_native_id = l.source_native_id "
            "AND d.source_native_id IS NOT NULL AND d.id <> l.id)"
        )
    if f["search"]:
        clauses.append("p.canonical_title ILIKE :search")
        params["search"] = f"%{f['search']}%"
    return clauses, params


def render_table(f: dict[str, Any]) -> None:
    st.subheader("Listings")
    clauses, params = _where_clauses(f)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    total = int(scalar(f"SELECT count(*) FROM product_listings l "
                       f"LEFT JOIN products p ON p.id = l.product_id {where}", params))
    capped = min(total, HARD_LIMIT)
    page_size = f["page_size"]
    pages = max(1, (capped + page_size - 1) // page_size)
    page = st.number_input("Page", min_value=1, max_value=pages, value=1, step=1)
    offset = (page - 1) * page_size

    sort_col = SORT_COLUMNS[f["sort_by"]]
    direction = "DESC" if f["descending"] else "ASC"
    query = f"""
        SELECT
            l.id AS listing_id,
            l.product_id,
            p.canonical_image_url AS image,
            p.canonical_title AS title,
            l.source::text AS source,
            l.source_native_id,
            l.price,
            l.currency,
            p.supplier_country,
            p.current_trend_score AS trend_score,
            COALESCE((
                SELECT sum(ps.value) FROM product_signals ps
                WHERE ps.product_id = p.id AND ps.signal_type = 'revenue'
                  AND ps.time >= now() - make_interval(days => :rev_days)
            ), 0) AS revenue_7d,
            l.last_checked_at,
            EXISTS (SELECT 1 FROM product_listings d
                    WHERE d.source = l.source
                      AND d.source_native_id = l.source_native_id
                      AND d.source_native_id IS NOT NULL AND d.id <> l.id
            ) AS is_duplicate
        FROM product_listings l
        LEFT JOIN products p ON p.id = l.product_id
        {where}
        ORDER BY {sort_col} {direction} NULLS LAST, l.id
        LIMIT :limit OFFSET :offset
    """
    page_params = {
        **params,
        "limit": page_size,
        "offset": offset,
        "rev_days": settings.revenue_window_days,
    }
    df = run_query(query, page_params)

    st.caption(
        f"{total:,} matching listings"
        + (f" (capped at {HARD_LIMIT:,})" if total > HARD_LIMIT else "")
        + f" — page {page}/{pages}"
    )
    if df.empty:
        st.info("No rows match the current filters.")
        return

    df["status"] = df.apply(_status_badge, axis=1)
    display = df.drop(columns=["product_id", "is_duplicate"])

    event_obj = st.dataframe(
        display,
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "image": st.column_config.ImageColumn("Image", width="small"),
            "listing_id": None,  # hide UUID but keep for selection lookup
            "title": st.column_config.TextColumn("Title", width="medium"),
            "trend_score": st.column_config.NumberColumn("Trend", format="%.1f"),
            "price": st.column_config.NumberColumn("Price", format="%.2f"),
            "revenue_7d": st.column_config.NumberColumn(
                f"Revenue ({settings.revenue_window_days}d, est.)", format="%.2f"
            ),
        },
    )

    selected = event_obj.selection.rows if event_obj and event_obj.selection else []
    if selected:
        render_detail(df.iloc[selected[0]])


def _status_badge(row: "pd.Series[Any]") -> str:
    if row["is_duplicate"]:
        return "🔴 duplicate"
    if pd.isna(row["product_id"]):
        return "⚪ unlinked"
    missing = []
    if pd.isna(row["price"]):
        missing.append("price")
    if not row["source_native_id"]:
        missing.append("native_id")
    if pd.isna(row["title"]) or not row["title"]:
        missing.append("title")
    if pd.isna(row["image"]) or not row["image"]:
        missing.append("image")
    return ("🟡 missing: " + ", ".join(missing)) if missing else "🟢 ok"


# --------------------------------------------------------------------------- #
# Section 3 — row detail / drill-in
# --------------------------------------------------------------------------- #
def render_detail(row: "pd.Series[Any]") -> None:
    st.divider()
    st.subheader("Row detail")
    listing_id = str(row["listing_id"])

    left, right = st.columns([1, 2])
    with left:
        if isinstance(row.get("image"), str) and row["image"].startswith("http"):
            st.image(row["image"], caption="canonical image", use_container_width=True)
        else:
            st.caption("No image (placeholder).")
        st.write(f"**Status:** {row['status']}")
        if "revenue_7d" in row:
            st.metric(
                f"Est. revenue ({settings.revenue_window_days}d)",
                f"{float(row['revenue_7d']):,.2f}",
            )

    with right:
        listing = run_query(
            "SELECT l.*, s.domain AS store_domain "
            "FROM product_listings l LEFT JOIN stores s ON s.id = l.store_id "
            "WHERE l.id = :id",
            {"id": listing_id},
        )
        st.write("**Listing**")
        st.dataframe(listing.T, use_container_width=True)

        if pd.isna(row["product_id"]):
            st.info("Unlinked listing — no canonical product or signals yet "
                    "(the matcher assigns these later).")
            return

        product_id = str(row["product_id"])
        product = run_query("SELECT * FROM products WHERE id = :id", {"id": product_id})
        st.write("**Linked canonical product**")
        st.dataframe(product.T, use_container_width=True)

        signals = run_query(
            "SELECT time, signal_type::text AS signal_type, "
            "source_platform::text AS source_platform, value "
            "FROM product_signals WHERE product_id = :id "
            "ORDER BY time DESC LIMIT 200",
            {"id": product_id},
        )
        st.write("**Recent signals**")
        if signals.empty:
            st.caption("No signals recorded for this product yet.")
        else:
            st.dataframe(signals, hide_index=True, use_container_width=True)
            pivot = signals.pivot_table(
                index="time", columns="signal_type", values="value"
            ).sort_index()
            st.line_chart(pivot)


# --------------------------------------------------------------------------- #
# App
# --------------------------------------------------------------------------- #
def main() -> None:
    st.set_page_config(page_title="Scraped Data Inspection", layout="wide")
    st.title("🔍 Scraped Data Inspection")
    st.caption(
        f"Read-only dev tool · DB: `{settings.sync_database_url.rsplit('@', 1)[-1]}`"
    )

    has_quarantine = table_exists("scrape_quarantine")
    if not has_quarantine:
        st.info("`scrape_quarantine` table not present yet — quarantine features "
                "show 'n/a' and the quarantine filter is hidden.")

    stale_days = st.sidebar.number_input(
        "Stale threshold (days)", min_value=1, max_value=365, value=7
    )

    render_metrics(int(stale_days), has_quarantine)
    st.divider()
    filters = build_filters(has_quarantine)
    render_table(filters)


if __name__ == "__main__":
    main()
