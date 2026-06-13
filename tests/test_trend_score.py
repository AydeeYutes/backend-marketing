"""Trend-score computation + signal normalization — the parts that silently break."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.models.enums import SignalType
from src.services.trend_score_service import (
    COMPONENT_KEYS,
    SignalPoint,
    amazon_bsr_velocity_score,
    compute_trend_score,
    cross_platform_bonus,
)

NOW = datetime(2026, 6, 13, tzinfo=timezone.utc)


def _bsr(days_ago: int, value: float) -> SignalPoint:
    return SignalPoint(
        time=NOW - timedelta(days=days_ago),
        signal_type=SignalType.amazon_bsr,
        value=value,
    )


def test_bsr_improvement_scores_high() -> None:
    # Rank improved 5000 -> 2500 over the window = 50% improvement = 50/100.
    signals = [_bsr(6, 5000), _bsr(0, 2500)]
    assert amazon_bsr_velocity_score(signals, NOW) == 50.0


def test_bsr_worsening_scores_zero() -> None:
    # Rank got worse (number went up) -> clamped to 0.
    signals = [_bsr(6, 2500), _bsr(0, 5000)]
    assert amazon_bsr_velocity_score(signals, NOW) == 0.0


def test_bsr_single_point_is_neutral() -> None:
    assert amazon_bsr_velocity_score([_bsr(0, 100)], NOW) == 0.0


def test_bsr_ignores_points_outside_window() -> None:
    # Old point (30d) ignored; only one in-window point remains -> neutral.
    signals = [_bsr(30, 9000), _bsr(0, 1000)]
    assert amazon_bsr_velocity_score(signals, NOW) == 0.0


def test_cross_platform_bonus_levels() -> None:
    assert cross_platform_bonus(0) == 0.0
    assert cross_platform_bonus(1) == 50.0
    assert cross_platform_bonus(2) == 100.0
    assert cross_platform_bonus(5) == 100.0


def test_compute_trend_score_amazon_only() -> None:
    signals = [_bsr(7, 4000), _bsr(0, 2000)]  # 50% improvement
    result = compute_trend_score(signals, NOW, active_source_count=1)

    # Amazon component live; others neutral.
    assert result.components["amazon_bsr_velocity"] == 50.0
    assert result.components["ad_velocity"] == 0.0
    assert result.components["review_velocity"] == 0.0

    # Weighted contribution = 50 * 0.20 = 10.0; plus cross-platform 50 * 0.05 = 2.5
    assert result.weighted["amazon_bsr_velocity"] == 10.0
    assert result.weighted["cross_platform_bonus"] == 2.5
    assert result.trend_score == 12.5


def test_all_components_present_in_output() -> None:
    result = compute_trend_score([], NOW)
    assert set(result.components.keys()) == set(COMPONENT_KEYS)
    assert set(result.weighted.keys()) == set(COMPONENT_KEYS)
    assert result.trend_score == 0.0
