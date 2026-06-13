"""Trend score — the heart of the product.

Final formula (weights are configurable via Settings, never hardcoded literals):

    trend_score = (
        0.35 * ad_velocity_score +
        0.20 * amazon_bsr_velocity_score +
        0.15 * aliexpress_order_velocity_score +
        0.15 * shopify_store_adoption_score +
        0.10 * review_velocity_score +
        0.05 * cross_platform_bonus
    )

Each component is normalized to 0-100. Phase 1 feeds ONLY the Amazon BSR term;
every other component returns a neutral 0 until its source exists — but the
structure is final, so adding a source later is a data change, not a rewrite.

Components are returned/stored separately so the score-breakdown endpoint can
explain *why* a product ranked where it did (a stated differentiator vs. Minea).

This module is engine-agnostic: it takes already-fetched signal rows, so it can
be called from both the sync Celery path and the async API path. No I/O here —
that keeps it trivially unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from src.core.config import settings
from src.models.enums import SignalType

# Component keys — order is stable for the breakdown response.
COMPONENT_KEYS: tuple[str, ...] = (
    "ad_velocity",
    "amazon_bsr_velocity",
    "aliexpress_order_velocity",
    "shopify_store_adoption",
    "review_velocity",
    "cross_platform_bonus",
)


@dataclass
class SignalPoint:
    """A single signal observation (decoupled from the ORM for testability)."""

    time: datetime
    signal_type: SignalType
    value: float


@dataclass
class ScoreResult:
    trend_score: float
    components: dict[str, float] = field(default_factory=dict)  # key -> raw 0-100
    weighted: dict[str, float] = field(default_factory=dict)  # key -> contribution
    computed_at: datetime | None = None


def _clamp_0_100(x: float) -> float:
    return max(0.0, min(100.0, x))


def amazon_bsr_velocity_score(
    signals: list[SignalPoint], now: datetime, window_days: int = 7
) -> float:
    """How much Best-Sellers Rank *improved* over the window (lower BSR = better).

    Normalized to 0-100. A large drop in BSR (rank improving toward #1) scores
    high; a worsening or flat rank scores low.
    """
    cutoff = now - timedelta(days=window_days)
    points = sorted(
        (s for s in signals if s.signal_type == SignalType.amazon_bsr and s.time >= cutoff),
        key=lambda s: s.time,
    )
    if len(points) < 2:
        return 0.0

    oldest = points[0].value
    newest = points[-1].value
    if oldest <= 0:
        return 0.0

    # Fractional improvement: positive when rank number went down (improved).
    improvement = (oldest - newest) / oldest  # e.g. 5000 -> 2500 = 0.5
    # Map a 0-100% improvement onto 0-100. Cap so a single huge jump can't
    # dominate; >=100% improvement is impossible (rank can't go below 0).
    return _clamp_0_100(improvement * 100.0)


def cross_platform_bonus(active_source_count: int) -> float:
    """100 if momentum on 2+ sources simultaneously, else proportional."""
    if active_source_count >= 2:
        return 100.0
    if active_source_count == 1:
        return 50.0
    return 0.0


def compute_trend_score(
    signals: list[SignalPoint],
    now: datetime,
    *,
    active_source_count: int = 0,
    weights: dict[str, float] | None = None,
) -> ScoreResult:
    """Combine all components into the final score.

    Phase 1: only ``amazon_bsr_velocity`` is fed; the other component functions
    return 0 until their crawlers land. ``weights`` defaults to Settings.
    """
    w = weights or settings.trend_weights

    raw: dict[str, float] = {
        # --- Live in Phase 1 ---
        "amazon_bsr_velocity": amazon_bsr_velocity_score(signals, now),
        # --- Neutral until their sources exist (Phase 2/3) ---
        "ad_velocity": 0.0,
        "aliexpress_order_velocity": 0.0,
        "shopify_store_adoption": 0.0,
        "review_velocity": 0.0,
        # --- Derived ---
        "cross_platform_bonus": cross_platform_bonus(active_source_count),
    }

    weighted = {key: raw[key] * w.get(key, 0.0) for key in COMPONENT_KEYS}
    total = _clamp_0_100(sum(weighted.values()))

    return ScoreResult(
        trend_score=round(total, 4),
        components={k: round(raw[k], 4) for k in COMPONENT_KEYS},
        weighted={k: round(weighted[k], 4) for k in COMPONENT_KEYS},
        computed_at=now,
    )
