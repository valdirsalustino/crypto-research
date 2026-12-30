"""Unit tests for Priority 4 OI-confirmed momentum/breakout causality and Spot-anchored execution."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from crypto_cs.data.oiflush_downloader import MS_PER_1M, MS_PER_5M
from crypto_cs.engine.oiflush_simulator import P3PepperstoneConfig
from crypto_cs.engine.oimom_simulator import (
    P4StrategySpec,
    _strictly_prior_rolling_extrema,
    build_aligned_p4_dataset,
    run_p4_simulation,
)


def test_strictly_prior_rolling_extrema_excludes_current_bar() -> None:
    arr = np.array([10.0, 11.0, 12.0, 13.0, 20.0, 15.0], dtype=np.float64)
    hi = _strictly_prior_rolling_extrema(arr, window=3, mode="max")
    # At index 4 (value 20.0), prior 3 bars are indices 1,2,3 -> max = 13.0 (NOT 20.0!)
    assert hi[4] == 13.0
    # At index 5 (value 15.0), prior 3 bars are indices 2,3,4 -> max = 20.0
    assert hi[5] == 20.0


def test_oi_breakout_fires_with_oi_expansion_and_respects_trailing_stop() -> None:
    start_dt = datetime(2023, 6, 5, 0, 0, 0, tzinfo=UTC)  # Monday
    n_1m = 36 * 60
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = start_ms + n_1m * MS_PER_1M
    ts_1m = np.arange(start_ms, end_ms, MS_PER_1M, dtype=np.int64)

    # Flat range 50,000 for 20 hours, then clean breakout rally +1.5% over 1h, continuing +3.0%
    spot_c = np.full(n_1m, 50000.0, dtype=np.float64)
    b0 = 20 * 60
    for k in range(60):
        spot_c[b0 + k] = 50000.0 + 12.5 * (k + 1)  # reaches 50,750 (+150 bps)
    # Continue upward to 52,300 (+3.05% above breakout entry)
    for k in range(60, 180):
        spot_c[b0 + k] = 50750.0 + 13.0 * (k - 59)
    spot_c[b0 + 180 :] = spot_c[b0 + 179]

    spot_o = np.concatenate(([50000.0], spot_c[:-1]))
    spot_h = np.maximum(spot_o, spot_c) + 10.0
    spot_l = np.minimum(spot_o, spot_c) - 10.0

    # Perp slightly leads Spot during breakout (+4 bps basis_dev)
    perp_c = spot_c.copy()
    perp_c[b0:] = spot_c[b0:] * 1.0004
    perp_o = np.concatenate(([50000.0], perp_c[:-1]))
    perp_h = np.maximum(perp_o, perp_c) + 10.0
    perp_l = np.minimum(perp_o, perp_c) - 10.0

    # 5m OI series: small noise then +2.0% OI expansion at 20:45:00
    n_5m = 36 * 12
    ts_5m = np.arange(start_ms, end_ms, MS_PER_5M, dtype=np.int64)
    rng = np.random.default_rng(7)
    oi = 100_000.0 + rng.normal(0.0, 25.0, size=n_5m)
    exp_idx = (20 * 12) + 9  # 20:45:00
    oi[exp_idx:] = 102_000.0

    ds = build_aligned_p4_dataset(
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
        perp_tbqvol=np.full(n_1m, 6.2e5),  # 0.62 taker buy share
        metrics_ts_ms=ts_5m,
        metrics_oi_btc=oi,
        start_ts_ms=start_ms,
        end_ts_ms=end_ms,
    )

    spec = P4StrategySpec(
        id="test_oi_brk",
        role="unit_test",
        oi_mode="breakout_conviction",
        breakout_hours=12,
        min_spot_ret_60m_bps=60.0,
        long_oi_60m_min_pct=0.004,
        long_oi_z_min=1.0,
        min_long_taker_15m=0.54,
        min_basis_align_bps=1.0,
        tp_r_mult=2.5,
    )
    pep = P3PepperstoneConfig(initial_capital_usd=1000.0, risk_pct=0.01)
    res = run_p4_simulation(
        dataset=ds,
        spec=spec,
        pepperstone=pep,
        eval_start_utc=start_dt + timedelta(hours=18),
        eval_end_utc=start_dt + timedelta(hours=35),
        spread_usd=25.0,
        quote_reference="spot",
    )
    assert res.trade_count == 1
    assert res.trades[0].side == 1
    assert res.trades[0].exit_reason == "TP"
    assert res.net_pnl_usd > 15.0
