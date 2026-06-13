"""Ingestion gates: validate -> normalize -> persist.

The pipeline that stands between a crawler and the canonical tables. Each source
(shopify, amazon, aliexpress) plugs in a ``*Raw`` schema + a normalizer; the
persistence + upsert rules here are source-agnostic and shared.
"""
