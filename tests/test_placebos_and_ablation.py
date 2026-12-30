"""Tests for deterministic 5-seed random placebos, inverted-sign symmetry, and 0-funding ablation."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.engine.simulator import run_simulation
from crypto_cs.strategies.placebos import InvertedSignStrategy, RandomRankPlaceboStrategy
from crypto_cs.strategies.vol_adj_momentum import VolAdjMomentumStrategy
from tests.conftest import make_synthetic_panel


def test_random_placebo_reproducibility_and_seed_diversity(default_venue: VenueConfig) -> None:
    panel = make_synthetic_panel(num_bars=320, num_symbols=32, seed=55)
    eval_start = datetime(2022, 1, 1, 0, 0, tzinfo=UTC)

    r1 = run_simulation(
        panel=panel,
        strategy=RandomRankPlaceboStrategy(seed=101, rebalance_hours=72),
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=eval_start,
    )
    r1_repeat = run_simulation(
        panel=panel,
        strategy=RandomRankPlaceboStrategy(seed=101, rebalance_hours=72),
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=eval_start,
    )
    r2 = run_simulation(
        panel=panel,
        strategy=RandomRankPlaceboStrategy(seed=202, rebalance_hours=72),
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=eval_start,
    )

    np.testing.assert_array_equal(r1.equity_usd, r1_repeat.equity_usd)
    assert not np.allclose(r1.equity_usd, r2.equity_usd)


def test_inverted_sign_placebo_exact_first_rebalance_symmetry() -> None:
    """At zero friction and zero deadband, first-step net PnL of InvertedSignStrategy == -Original."""
    panel = make_synthetic_panel(num_bars=260, num_symbols=32, seed=66)
    eval_start = datetime(2022, 1, 1, 0, 0, tzinfo=UTC)
    venue_clean = VenueConfig(min_order_notional_usd=0.0, rebalance_deadband_usd=0.0)
    zero_f = venue_clean.baseline_friction.zero_friction()

    base = VolAdjMomentumStrategy("mom_sym", lookback_days=7, rebalance_hours=72)
    inv = InvertedSignStrategy(base)

    res_orig = run_simulation(
        panel=panel, strategy=base, venue=venue_clean, friction=zero_f, eval_start_utc=eval_start
    )
    res_inv = run_simulation(
        panel=panel, strategy=inv, venue=venue_clean, friction=zero_f, eval_start_utc=eval_start
    )

    # Across the entire first holding period (18 bars before equity compounds differentially):
    np.testing.assert_allclose(res_orig.net_pnl_usd[:18], -res_inv.net_pnl_usd[:18], atol=1e-9)
    np.testing.assert_allclose(res_orig.funding_pnl_usd[:18], -res_inv.funding_pnl_usd[:18], atol=1e-9)


def test_zero_funding_ablation_zeroes_all_funding_cashflows(default_venue: VenueConfig) -> None:
    panel = make_synthetic_panel(num_bars=320, num_symbols=32, seed=88)
    eval_start = datetime(2022, 1, 1, 0, 0, tzinfo=UTC)
    strat = VolAdjMomentumStrategy("mom_ablate", lookback_days=7, rebalance_hours=72)

    res_full = run_simulation(
        panel=panel,
        strategy=strat,
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=eval_start,
        ablate_funding_pnl=False,
    )
    res_0f = run_simulation(
        panel=panel,
        strategy=strat,
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=eval_start,
        ablate_funding_pnl=True,
    )
    assert res_0f.total_funding_pnl_usd == pytest.approx(0.0, abs=1e-12)
    assert np.all(res_0f.funding_pnl_usd == 0.0)
    assert res_full.total_funding_pnl_usd != 0.0
