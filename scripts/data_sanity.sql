-- Data-quality / correctness checks for the ingestion gates.
--
-- Read-only; safe to run anytime. Reused by the inspection dashboard and the
-- auditor agent, so every check returns the same shape: (metric, value, expected).
-- `expected = '= 0'` rows are hard invariants — a non-zero value is a gate breach.
--
-- Run:  psql "$SYNC_DATABASE_URL" -f scripts/data_sanity.sql
--   or: docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /path/data_sanity.sql

-- ===========================================================================
-- Summary: one row per metric.
-- ===========================================================================
SELECT metric, value, expected
FROM (
    -- CRITICAL: the idempotency guarantee. Number of surplus rows sharing a
    -- (source, source_native_id) natural key. MUST be 0.
    SELECT
        1 AS ord,
        'duplicate_listings' AS metric,
        (
            SELECT coalesce(sum(cnt - 1), 0)
            FROM (
                SELECT count(*) AS cnt
                FROM product_listings
                WHERE source_native_id IS NOT NULL
                GROUP BY source, source_native_id
                HAVING count(*) > 1
            ) d
        )::numeric AS value,
        '= 0' AS expected

    UNION ALL
    -- Null rate on listing price (%). A validated listing always carries a
    -- positive price, so this should be ~0 for gated data.
    SELECT 2, 'null_price_pct',
        (SELECT round(100.0 * count(*) FILTER (WHERE price IS NULL)
                      / greatest(count(*), 1), 2)
         FROM product_listings),
        '~ 0'

    UNION ALL
    -- Null/empty rate on canonical title (%). Title is required — MUST be 0.
    SELECT 3, 'null_title_pct',
        (SELECT round(100.0 * count(*) FILTER
                      (WHERE canonical_title IS NULL OR canonical_title = '')
                      / greatest(count(*), 1), 2)
         FROM products),
        '= 0'

    UNION ALL
    -- Null rate on canonical image (%). Informational: a canonical product gets
    -- its image at match time, so this can be non-zero before matching.
    SELECT 4, 'null_image_pct',
        (SELECT round(100.0 * count(*) FILTER (WHERE canonical_image_url IS NULL)
                      / greatest(count(*), 1), 2)
         FROM products),
        'informational'

    UNION ALL
    -- Orphan listings: ingested but not yet linked to a canonical product.
    -- Informational in Phase 1 (the matcher is stubbed) — expected > 0 until it
    -- runs; becomes a watch metric once matching is live.
    SELECT 5, 'orphan_listings',
        (SELECT count(*) FROM product_listings WHERE product_id IS NULL)::numeric,
        'informational'

    UNION ALL
    SELECT 6, 'total_listings',
        (SELECT count(*) FROM product_listings)::numeric, 'informational'

    UNION ALL
    SELECT 7, 'total_products',
        (SELECT count(*) FROM products)::numeric, 'informational'
) checks
ORDER BY ord;

-- ===========================================================================
-- Detail (uncomment when a summary invariant is breached, to find offenders).
-- ===========================================================================
-- Duplicate natural keys:
-- SELECT source, source_native_id, count(*)
-- FROM product_listings
-- WHERE source_native_id IS NOT NULL
-- GROUP BY source, source_native_id HAVING count(*) > 1
-- ORDER BY count(*) DESC;

-- Listings with no price (should be empty for gated data):
-- SELECT id, source, source_native_id, source_url
-- FROM product_listings WHERE price IS NULL;
