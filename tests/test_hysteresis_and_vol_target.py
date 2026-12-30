"""Unit tests for Wave-2 fixed-breadth rank hysteresis, causal basket vol cap, and multi-horizon mom."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.engine.simulator import run_simulation
from crypto_cs.engine.weights import (
    allocate_market_neutral_targets,
    compute_ex_ante_basket_vol_scale,
    select_buffered_baskets,
)
from crypto_cs.strategies.multi_horizon_momentum import MultiHorizonMomentumStrategy
from tests.conftest import make_synthetic_panel


def test_hysteresis_retains_rank_13_evicts_rank_15_and_keeps_exact_10L_10S() -> None:
    ranked = list(range(30))  # 0 is rank #1, 29 is rank #30
    qty = np.zeros(30, dtype=np.float64)
    # Incumbent longs at ranks #1..#9 (0..8), plus rank #13 (idx 12, INSIDE B=14) and rank #15 (idx 14, OUTSIDE B=14)
    for idx in [0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 14]:
        qty[idx] = 1.0
    # Incumbent shorts at ranks #22..#30 (21..29), plus rank #18 (idx 17, INSIDE bottom 14) and rank #16 (idx 15, OUTSIDE)
    for idx in [21, 22, 23, 24, 25, 26, 27, 28, 29, 17, 15]:
        qty[idx] = -1.0

    longs, shorts = select_buffered_baskets(
        ranked, qty, long_count=10, short_count=10, hold_buffer_rank=14, top_universe_size=30
    )
    assert len(longs) == 10
    assert len(shorts) == 10
    assert set(longs).isdisjoint(set(shorts))
    # Rank #13 (idx 12) retained; rank #15 (idx 14) evicted!
    assert 12 in longs
    assert 14 not in longs
    # Rank #18 (idx 17) retained in shorts; rank #16 (idx 15) evicted!
    assert 17 in shorts
    assert 15 not in shorts


def test_hysteresis_strictly_disjoint_when_universe_shrinks_below_28() -> None:
    for n_univ in (20, 22, 25, 27, 30):
        ranked = list(range(n_univ))
        qty = np.ones(n_univ, dtype=np.float64)
        qty[n_univ // 2 :] = -1.0
        longs, shorts = select_buffered_baskets(
            ranked, qty, long_count=10, short_count=10, hold_buffer_rank=14, top_universe_size=30
        )
        assert len(longs) == 10
        assert len(shorts) == 10
        assert set(longs).isdisjoint(set(shorts))


def test_causal_ex_ante_basket_vol_scale_bounds_and_800_dollar_floor(default_venue: VenueConfig) -> None:
    # High-volatility dispersion panel -> scale must clamp down into [0.55, 1.00]
    panel_hi = make_synthetic_panel(num_bars=260, num_symbols=30, seed=7)
    # Amplify return dispersion 3x to simulate violent altcoin squeeze regime
    rng = np.random.default_rng(7)
    shocks = np.exp(np.cumsum(rng.normal(0.0, 0.06, size=(260, 30)), axis=0))
    panel_hi.close[:, :] = 100.0 * shocks
    panel_hi.open[:, :] = panel_hi.close

    vols = np.linspace(0.02, 0.05, 30)
    unit_w = allocate_market_neutral_targets(
        long_indices=list(range(10)),
        short_indices=list(range(20, 30)),
        vols_row=vols,
        equity_usd=1.0,
        venue=default_venue.with_overrides(target_gross_leverage=1.0),
        num_symbols=30,
    )
    scale_hi, ann_vol_hi = compute_ex_ante_basket_vol_scale(
        close=panel_hi.close,
        tradable=panel_hi.is_tradable_bar(),
        unit_weights=unit_w,
        sig_bar=220,
        vol_lookback_days=14,
        target_ann_vol=0.14,
        min_scale=0.55,
        max_scale=1.00,
    )
    assert ann_vol_hi > 0.25
    assert 0.55 <= scale_hi < 1.00

    # Verify every single $800 leg at worst-case 0.55x floor still exceeds $10 min order notional!
    scaled_targets = allocate_market_neutral_targets(
        long_indices=list(range(10)),
        short_indices=list(range(20, 30)),
        vols_row=vols,
        equity_usd=800.0,
        venue=default_venue,
        num_symbols=30,
        gross_scale=0.55,
    )
    active_abs = np.abs(scaled_targets[scaled_targets != 0.0])
    assert float(active_abs.min()) >= 10.0

    # Ultra-calm panel -> scale must NEVER exceed 1.00x leverage
    panel_calm = make_synthetic_panel(num_bars=260, num_symbols=30, seed=8)
    calm_shocks = np.exp(np.cumsum(rng.normal(0.0, 0.0005, size=(260, 30)), axis=0))
    panel_calm.close[:, :] = 100.0 * calm_shocks
    scale_calm, ann_vol_calm = compute_ex_ante_basket_vol_scale(
        close=panel_calm.close,
        tradable=panel_calm.is_tradable_bar(),
        unit_weights=unit_w,
        sig_bar=220,
        vol_lookback_days=14,
        target_ann_vol=0.14,
        min_scale=0.55,
        max_scale=1.00,
    )
    assert ann_vol_calm < 0.05
    assert scale_calm == pytest.approx(1.00)


def test_wave2_buffered_vol_targeted_simulation_invariants(default_venue: VenueConfig) -> None:
    panel = make_synthetic_panel(num_bars=360, num_symbols=35, seed=105)
    strat = MultiHorizonMomentumStrategy(
        strategy_id="w2_mhmom_test", lookback_days_list=(14, 28), rebalance_hours=168
    )
    res_unbuf = run_simulation(
        panel=panel,
        strategy=strat,
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=datetime(2022, 1, 1, 0, 0, tzinfo=UTC),
    )
    res_w2 = run_simulation(
        panel=panel,
        strategy=strat,
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=datetime(2022, 1, 1, 0, 0, tzinfo=UTC),
        hold_buffer_rank=14,
        vol_target_ann=0.14,
        vol_target_min_scale=0.55,
        vol_target_max_scale=1.00,
    )
    # Exact accounting identity still holds
    recon = res_w2.price_pnl_usd + res_w2.funding_pnl_usd - res_w2.fee_cost_usd - res_w2.slippage_cost_usd
    np.testing.assert_allclose(res_w2.net_pnl_usd, recon, atol=1e-10)
    # Buffered + vol-scaled turnover should be strictly <= unbuffered turnover
    assert res_w2.total_turnover_usd <= res_unbuf.total_turnover_usd
