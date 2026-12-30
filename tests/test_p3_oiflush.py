"""Unit tests for Priority 3 OI-Flush downloader parsers, causal +15s OI alignment, and Pepperstone simulator."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from crypto_cs.data.oiflush_downloader import (
    MS_PER_1M,
    MS_PER_5M,
    parse_kline_1m_zip,
    parse_metrics_5m_zip,
)
from crypto_cs.engine.oiflush_simulator import (
    P3PepperstoneConfig,
    P3StrategySpec,
    build_aligned_p3_dataset,
    run_p3_simulation,
)


def _make_zip(filename: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(filename, text)
    return buf.getvalue()


def test_parse_metrics_5m_and_spot_microsecond_normalization() -> None:
    metrics_csv = (
        "create_time,symbol,sum_open_interest,sum_open_interest_value,"
        "count_toptrader_long_short_ratio,sum_toptrader_long_short_ratio,"
        "count_long_short_ratio,sum_taker_long_short_vol_ratio\n"
        "2025-01-01 00:05:00,BTCUSDT,85000.5,8000000000.0,1.2,1.1,1.5,0.95\n"
    )
    rows = parse_metrics_5m_zip(_make_zip("m.csv", metrics_csv))
    assert len(rows) == 1
    expected_ms = int(datetime(2025, 1, 1, 0, 5, 0, tzinfo=UTC).timestamp() * 1000)
    assert rows[0][0] == expected_ms
    assert rows[0][1] == pytest.approx(85000.5)

    # Binance Spot >= 2025-01-01 uses 16-digit microseconds
    us_ts = expected_ms * 1000
    spot_csv = f"{us_ts},94000,94100,93900,94050,10.0,{us_ts+59999000},940500.0,500,5.5,517000.0,0\n"
    k_rows = parse_kline_1m_zip(_make_zip("s.csv", spot_csv))
    assert len(k_rows) == 1
    assert k_rows[0][0] == expected_ms
    assert k_rows[0][4] == pytest.approx(94050.0)


def test_causal_oi_publication_lag_blocks_lookahead() -> None:
    """5m OI printed at 00:05:00 with +15s lag must NOT be visible at 00:04 bar close (00:05:00)."""
    start_dt = datetime(2023, 6, 5, 0, 0, 0, tzinfo=UTC)  # Monday
    # Create 24 hours of 1m bars and 5m metrics
    n_1m = 24 * 60
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = start_ms + n_1m * MS_PER_1M
    ts_1m = np.arange(start_ms, end_ms, MS_PER_1M, dtype=np.int64)
    px = np.full(n_1m, 30000.0, dtype=np.float64)

    n_5m = 24 * 12
    ts_5m = np.arange(start_ms, end_ms, MS_PER_5M, dtype=np.int64)
    oi = np.full(n_5m, 100_000.0, dtype=np.float64)
    # Inject a huge -5% OI flush at exact 18:05:00 (5m index = 18*12 + 1 = 217)
    flush_5m_idx = 18 * 12 + 1
    oi[flush_5m_idx:] = 95_000.0
    retail = np.ones(n_5m, dtype=np.float64)

    ds = build_aligned_p3_dataset(
        spot_ts_ms=ts_1m,
        spot_o=px,
        spot_h=px,
        spot_l=px,
        spot_c=px,
        perp_ts_ms=ts_1m,
        perp_o=px,
        perp_h=px,
        perp_l=px,
        perp_c=px,
        perp_qvol=np.full(n_1m, 1e6),
        perp_tbqvol=np.full(n_1m, 5e5),
        metrics_ts_ms=ts_5m,
        metrics_oi_btc=oi,
        metrics_retail_ls=retail,
        start_ts_ms=start_ms,
        end_ts_ms=end_ms,
        oi_pub_lag_sec=15,
    )

    # Bar 18:04 closes at 18:05:00.000 (< 18:05:15.000 availability): MUST NOT see the -5% flush!
    bar_1804 = 18 * 60 + 4
    bar_1805 = 18 * 60 + 5
    assert ds.oi_delta_15m[bar_1804] == pytest.approx(0.0, abs=1e-9)
    # Bar 18:05 closes at 18:06:00.000 (>= 18:05:15.000 availability): NOW sees the -5% flush!
    assert ds.oi_delta_15m[bar_1805] == pytest.approx(-0.05, abs=1e-9)


def test_spot_anchor_blocks_phantom_perp_wick_profit() -> None:
    """A pure Perp-only discount wick that snaps back while Spot stays flat must NOT profit on Spot-anchored fills."""
    # Start Monday 2023-06-05 so we are outside Sat/Sun UTC blackout, with 20h warmup
    start_dt = datetime(2023, 6, 5, 0, 0, 0, tzinfo=UTC)
    n_1m = 36 * 60
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = start_ms + n_1m * MS_PER_1M
    ts_1m = np.arange(start_ms, end_ms, MS_PER_1M, dtype=np.int64)

    # Spot drops -1.0% (-100 bps) during cascade, rebounds +25 bps to trigger reclaim, then stays flat until MaxHold
    spot_c = np.full(n_1m, 50000.0, dtype=np.float64)
    # Cascade bars: 20:00..20:10 -> drops from 50000 to 49450 (-110 bps)
    c_start = 20 * 60
    for k in range(10):
        spot_c[c_start + k] = 50000.0 - 55.0 * (k + 1)
    # Reclaim bar at 20:12: Spot rebounds +30 bps from 49450 to 49600, then stays flat at 49600 for 5h
    spot_c[c_start + 10] = 49450.0
    spot_c[c_start + 11] = 49460.0
    spot_c[c_start + 12 :] = 49600.0
    spot_o = np.concatenate(([50000.0], spot_c[:-1]))
    spot_h = np.maximum(spot_o, spot_c) + 5.0
    spot_l = np.minimum(spot_o, spot_c) - 5.0

    # Perp matches Spot EXCEPT during cascade (20:05..20:11) where Perp has a huge -30 bps discount,
    # then rebounds partially at 20:12 (-4 bps) and fully closes +30 bps higher later!
    perp_c = spot_c.copy()
    perp_c[c_start + 5 : c_start + 12] = spot_c[c_start + 5 : c_start + 12] * (1.0 - 0.0020)  # -20 bps discount
    perp_c[c_start + 12] = spot_c[c_start + 12] * (1.0 - 0.0003)  # basis reclaims to -3 bps!
    perp_c[c_start + 13 :] = spot_c[c_start + 13 :] * (1.0 + 0.0025)  # phantom Perp-only rally (+25 bps over Spot!)
    perp_o = np.concatenate(([50000.0], perp_c[:-1]))
    perp_h = np.maximum(perp_o, perp_c) + 5.0
    perp_l = np.minimum(perp_o, perp_c) - 5.0

    # 5m OI series with baseline tiny noise (so std > 0) and a -2.0% flush at 20:05:00
    n_5m = 36 * 12
    ts_5m = np.arange(start_ms, end_ms, MS_PER_5M, dtype=np.int64)
    rng = np.random.default_rng(42)
    oi = 100_000.0 + rng.normal(0.0, 20.0, size=n_5m)
    flush_idx = (20 * 12) + 1  # 20:05:00 -> available at 20:05:15 -> visible on bar 20:05
    oi[flush_idx:] = 97_500.0
    retail = np.ones(n_5m, dtype=np.float64)

    ds = build_aligned_p3_dataset(
        spot_ts_ms=ts_1m,
        spot_o=spot_o,
        spot_h=spot_h,
        spot_l=spot_l,
        spot_c=spot_c,
        perp_ts_ms=ts_1m,
        perp_o=perp_o,
        perp_h=perp_h,
        perp_l=perp_l,
        perp_c=perp_c,
        perp_qvol=np.full(n_1m, 1e6),
        perp_tbqvol=np.full(n_1m, 6e5),  # 0.60 taker buy share
        metrics_ts_ms=ts_5m,
        metrics_oi_btc=oi,
        metrics_retail_ls=retail,
        start_ts_ms=start_ms,
        end_ts_ms=end_ms,
        oi_pub_lag_sec=15,
    )

    spec = P3StrategySpec(
        id="test_15m",
        role="unit_test",
        horizons_min=(15,),
        oi_flush_15m_pct=0.006,
        min_oi_z=2.0,
        spot_move_15m_bps=80.0,
        basis_dev_15m_bps=8.0,
        basis_reclaim_bps=5.0,
        price_reclaim_bps=20.0,
        max_hold_sec=3600,
    )
    pep = P3PepperstoneConfig(
        initial_capital_usd=1000.0,
        risk_pct=0.01,
        baseline_spread_usd=15.0,
        stress_spread_usd=25.0,
        slippage_bps=0.5,
        rollover_utc_hour=22,
    )
    eval_start = start_dt + timedelta(hours=18)
    eval_end = start_dt + timedelta(hours=35)

    res_spot = run_p3_simulation(
        dataset=ds,
        spec=spec,
        pepperstone=pep,
        eval_start_utc=eval_start,
        eval_end_utc=eval_end,
        spread_usd=25.0,
        quote_reference="spot",
    )
    res_perp = run_p3_simulation(
        dataset=ds,
        spec=spec,
        pepperstone=pep,
        eval_start_utc=eval_start,
        eval_end_utc=eval_end,
        spread_usd=25.0,
        quote_reference="perp",
    )

    assert res_spot.trade_count == 1
    assert res_perp.trade_count == 1
    # On Spot-anchored fills, Spot stayed flat at 49600 after entry -> loses spread + slip (< 0)
    assert res_spot.net_pnl_usd < 0.0
    # On Perp-anchored fills, phantom Perp rally (+25 bps) creates fake higher PnL than Spot
    assert res_perp.net_pnl_usd > res_spot.net_pnl_usd
