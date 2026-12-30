"""Tests for funding timestamp jitter snapping, boundary causality, and 8h/4h/1h normalization."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.data.portal import MarketDataPortal
from crypto_cs.data.schemas import (
    FUNDING_RATE_SCHEMA,
    KLINE_SCHEMA,
    MARK_KLINE_SCHEMA,
    MS_PER_4H,
    MS_PER_HOUR,
    snap_funding_timestamps_ms,
)
from crypto_cs.engine.simulator import build_strategy_context
from crypto_cs.strategies.funding_carry import FundingCarryStrategy
from tests.conftest import make_synthetic_panel


def test_funding_jitter_snapping_and_rejection() -> None:
    base = int(datetime(2024, 1, 1, 8, 0, 0, tzinfo=UTC).timestamp() * 1000)
    raw = np.array([base + 14, base - 250, base + 8 * MS_PER_HOUR + 19_000], dtype=np.int64)
    snapped = snap_funding_timestamps_ms(raw, tolerance_ms=30_000, max_warn_tolerance_ms=30_000)
    np.testing.assert_array_equal(snapped, np.array([base, base, base + 8 * MS_PER_HOUR], dtype=np.int64))

    bad = np.array([base + 90_000], dtype=np.int64)
    with pytest.raises(ValueError, match="exceeds allowed tolerance"):
        snap_funding_timestamps_ms(bad, tolerance_ms=30_000, max_warn_tolerance_ms=30_000)


def test_boundary_settlement_belongs_to_pre_rebalance_position(tmp_path: Path) -> None:
    """Position entered at 00:00:00+eps (bar 1 open) must receive $0.00 from the 00:00:00 settlement."""
    curated = tmp_path / "curated"
    curated.mkdir(parents=True)
    # Bar 0: [20:00, 00:00), Bar 1: [00:00, 04:00), Bar 2: [04:00, 08:00)
    t0 = int(datetime(2024, 1, 1, 20, 0, 0, tzinfo=UTC).timestamp() * 1000)
    t1 = t0 + MS_PER_4H  # 2024-01-02 00:00:00 UTC
    t2 = t1 + MS_PER_4H  # 2024-01-02 04:00:00 UTC
    t3 = t2 + MS_PER_4H  # 2024-01-02 08:00:00 UTC

    pq.write_table(
        pa.table(
            {
                "symbol": pa.array(["BTCUSDT"] * 3, type=pa.string()),
                "open_ts": pa.array([t0, t1, t2], type=pa.timestamp("ms", tz="UTC")),
                "decision_ts": pa.array([t1, t2, t3], type=pa.timestamp("ms", tz="UTC")),
                "open": pa.array([100.0, 100.0, 100.0], type=pa.float64()),
                "high": pa.array([100.0, 100.0, 100.0], type=pa.float64()),
                "low": pa.array([100.0, 100.0, 100.0], type=pa.float64()),
                "close": pa.array([100.0, 100.0, 100.0], type=pa.float64()),
                "base_volume": pa.array([10.0, 10.0, 10.0], type=pa.float64()),
                "quote_volume_usdt": pa.array([1000.0, 1000.0, 1000.0], type=pa.float64()),
                "trade_count": pa.array([50, 50, 50], type=pa.int64()),
                "taker_buy_quote_usdt": pa.array([500.0, 500.0, 500.0], type=pa.float64()),
            },
            schema=KLINE_SCHEMA,
        ),
        curated / "klines_4h.parquet",
    )
    pq.write_table(
        pa.table(
            {
                "symbol": pa.array(["BTCUSDT"] * 3, type=pa.string()),
                "open_ts": pa.array([t0, t1, t2], type=pa.timestamp("ms", tz="UTC")),
                "decision_ts": pa.array([t1, t2, t3], type=pa.timestamp("ms", tz="UTC")),
                "mark_open": pa.array([100.0, 100.0, 100.0], type=pa.float64()),
                "mark_high": pa.array([100.0, 100.0, 100.0], type=pa.float64()),
                "mark_low": pa.array([100.0, 100.0, 100.0], type=pa.float64()),
                "mark_close": pa.array([100.0, 100.0, 100.0], type=pa.float64()),
            },
            schema=MARK_KLINE_SCHEMA,
        ),
        curated / "mark_klines_4h.parquet",
    )
    # Huge funding rate at 00:00:00 (t1) and 08:00:00 (t3)
    pq.write_table(
        pa.table(
            {
                "symbol": pa.array(["BTCUSDT", "BTCUSDT"], type=pa.string()),
                "funding_ts": pa.array([t1, t3], type=pa.timestamp("ms", tz="UTC")),
                "raw_calc_time_ms": pa.array([t1, t3], type=pa.int64()),
                "funding_interval_hours": pa.array([8, 8], type=pa.int16()),
                "funding_rate": pa.array([0.05, 0.01], type=pa.float64()),
            },
            schema=FUNDING_RATE_SCHEMA,
        ),
        curated / "funding_rates.parquet",
    )

    portal = MarketDataPortal(tmp_path)
    panel = portal.load_panel(
        start_ts=datetime(2024, 1, 1, 20, 0, tzinfo=UTC),
        end_ts=datetime(2024, 1, 2, 8, 0, tzinfo=UTC),
    )
    # t1 (00:00) MUST sit on bar 0 (20:00..00:00), NOT bar 1 (00:00..04:00)!
    assert panel.funding_rate_sum[0, 0] == pytest.approx(0.05)
    assert panel.funding_rate_sum[1, 0] == pytest.approx(0.0)
    assert panel.funding_rate_sum[2, 0] == pytest.approx(0.01)


def test_dynamic_4h_vs_8h_funding_interval_daily_normalization() -> None:
    """A 4h coin at -0.08% (-0.48%/day) must outrank an 8h coin at -0.10% (-0.30%/day) for LONG carry."""
    panel = make_synthetic_panel(num_bars=240, num_symbols=4, seed=11)
    panel.funding_rate_sum[:, :] = 0.0

    # Last 18 bars (3 days):
    # Symbol 0 (8h schedule: 3x/day = 9 settlements): -0.0010 each -> -0.0030/day
    # Symbol 1 (4h schedule: 6x/day = 18 settlements): -0.0008 each -> -0.0048/day
    sig_bar = 220
    lo = sig_bar - 18 + 1
    for b in range(lo, sig_bar + 1):
        panel.funding_rate_sum[b, 1] = -0.0008  # every 4h bar
        if (b - lo) % 2 == 0:
            panel.funding_rate_sum[b, 0] = -0.0010  # every 8h (every 2nd 4h bar)

    venue = VenueConfig(long_leg_count=1, short_leg_count=1, top_universe_size=4, max_single_coin_side_weight=1.0)
    ctx = build_strategy_context(panel, venue)
    strat = FundingCarryStrategy("cs_funding_carry_3d_24h", lookback_days=3, rebalance_hours=24)
    scores = strat.score_universe(ctx, sig_bar, [0, 1])

    assert scores[0] == pytest.approx(+0.0030)
    assert scores[1] == pytest.approx(+0.0048)
    assert scores[1] > scores[0]
