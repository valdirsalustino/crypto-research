"""Exact 4-term PnL accounting identity and telescoping cash-flow verification."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.engine.simulator import run_simulation
from crypto_cs.strategies.funding_carry import FundingCarryStrategy
from crypto_cs.strategies.short_term_reversal import ShortTermReversalStrategy
from tests.conftest import make_synthetic_panel


@pytest.mark.parametrize("ablate_funding", [False, True])
def test_exact_four_term_pnl_identity_every_bar_and_total(
    default_venue: VenueConfig,
    ablate_funding: bool,
) -> None:
    panel = make_synthetic_panel(num_bars=360, num_symbols=32, seed=99)
    strat = ShortTermReversalStrategy("cs_short_term_rev_24h", lookback_days=1, rebalance_hours=24)
    res = run_simulation(
        panel=panel,
        strategy=strat,
        venue=default_venue,
        friction=default_venue.stress_2x_friction,
        eval_start_utc=datetime(2022, 1, 1, 0, 0, tzinfo=UTC),
        ablate_funding_pnl=ablate_funding,
    )

    # Per-bar identity
    reconstructed = res.price_pnl_usd + res.funding_pnl_usd - res.fee_cost_usd - res.slippage_cost_usd
    np.testing.assert_allclose(res.net_pnl_usd, reconstructed, atol=1e-10, rtol=0.0)

    # Total equity identity
    expected_final = default_venue.initial_capital_usd + res.total_net_pnl_usd
    assert res.final_equity_usd == pytest.approx(expected_final, abs=1e-9)

    # Non-negative costs
    assert np.all(res.fee_cost_usd >= 0.0)
    assert np.all(res.slippage_cost_usd >= 0.0)
    assert res.total_fee_cost_usd > 0.0
    assert res.total_slippage_cost_usd > 0.0

    if ablate_funding:
        assert np.all(res.funding_pnl_usd == 0.0)
    else:
        assert np.any(res.funding_pnl_usd != 0.0)


def test_long_pays_positive_funding_short_receives_positive_funding() -> None:
    """Verify exact sign convention: when funding_rate > 0, Longs pay (-) and Shorts receive (+)."""
    panel = make_synthetic_panel(num_bars=260, num_symbols=6, seed=7)
    # Flat prices so price_pnl == 0 everywhere; only funding varies
    panel.open[:, :] = 100.0
    panel.high[:, :] = 100.0
    panel.low[:, :] = 100.0
    panel.close[:, :] = 100.0
    panel.mark_open[:, :] = 100.0
    panel.mark_high[:, :] = 100.0
    panel.mark_low[:, :] = 100.0
    panel.mark_close[:, :] = 100.0
    # Slight vol variation so vol_14d > 0 via tiny noise on warmup only, or flat -> VOL_FLOOR
    panel.funding_rate_sum[:, :] = 0.0
    panel.funding_mark_rate_sum[:, :] = 0.0
    # Symbol 0..2 have +0.01 (+1%) funding -> SHORTED (receives funding!)
    # Symbol 3..5 have -0.01 (-1%) funding -> LONGED (receives funding!)
    panel.funding_rate_sum[:, :3] = +0.01
    panel.funding_mark_rate_sum[:, :3] = +1.0  # 100 * 0.01
    panel.funding_rate_sum[:, 3:] = -0.01
    panel.funding_mark_rate_sum[:, 3:] = -1.0  # 100 * -0.01

    venue = VenueConfig(
        initial_capital_usd=800.0,
        long_leg_count=2,
        short_leg_count=2,
        top_universe_size=6,
        max_single_coin_side_weight=0.5,
    )
    strat = FundingCarryStrategy("carry_sign_check", lookback_days=3, rebalance_hours=24)
    res = run_simulation(
        panel=panel,
        strategy=strat,
        venue=venue,
        friction=venue.baseline_friction.zero_friction(),
        eval_start_utc=datetime(2022, 1, 1, 0, 0, tzinfo=UTC),
    )
    # Zero price PnL, zero fees, strictly positive funding PnL (both Long negative-funding and Short positive-funding earn carry!)
    assert res.total_price_pnl_usd == pytest.approx(0.0, abs=1e-9)
    assert res.total_funding_pnl_usd > 50.0
    assert res.final_equity_usd > 850.0
