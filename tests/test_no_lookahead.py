"""Truncation invariance property test proving zero look-ahead bias across all strategies."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.engine.simulator import run_simulation
from crypto_cs.strategies.carry_mom_blend import CarryMomentumBlendStrategy
from crypto_cs.strategies.funding_carry import FundingCarryStrategy
from crypto_cs.strategies.idio_momentum import IdioMomentumStrategy
from crypto_cs.strategies.multi_horizon_momentum import MultiHorizonMomentumStrategy
from crypto_cs.strategies.orthogonal_composite import OrthogonalRankCompositeStrategy
from crypto_cs.strategies.placebos import RandomRankPlaceboStrategy
from crypto_cs.strategies.short_term_reversal import ShortTermReversalStrategy
from crypto_cs.strategies.taker_flow import TakerFlowSurgeStrategy
from crypto_cs.strategies.unclamped_basis import UnclampedBasisCarryStrategy
from crypto_cs.strategies.vol_adj_momentum import VolAdjMomentumStrategy
from tests.conftest import make_synthetic_panel


@pytest.mark.parametrize(
    ("strategy", "buf", "vt"),
    [
        (FundingCarryStrategy("cs_funding_carry_3d_24h", lookback_days=3, rebalance_hours=24), None, None),
        (VolAdjMomentumStrategy("cs_vol_adj_mom_7d_72h", lookback_days=7, rebalance_hours=72), None, None),
        (ShortTermReversalStrategy("cs_short_term_rev_24h", lookback_days=1, rebalance_hours=24), None, None),
        (CarryMomentumBlendStrategy("cs_carry_mom_blend_72h"), None, None),
        (RandomRankPlaceboStrategy(seed=101, rebalance_hours=24), None, None),
        (MultiHorizonMomentumStrategy("w2_mhmom_14_28d", lookback_days_list=(14, 28), rebalance_hours=168), 14, 0.14),
        (CarryMomentumBlendStrategy("w2_blend_7c_14m", carry_lookback_days=7, momentum_lookback_days=14, rebalance_hours=168), 14, 0.14),
        (IdioMomentumStrategy("w3_idio_mom_14d_168h", lookback_days=14, rebalance_hours=168), None, None),
        (TakerFlowSurgeStrategy("w3_taker_flow_7d30d_168h", short_window_days=7, long_window_days=30, rebalance_hours=168), None, None),
        (
            OrthogonalRankCompositeStrategy(
                "w3_orth_triad_168h",
                pillars=(
                    IdioMomentumStrategy("p1", lookback_days=14, rebalance_hours=168),
                    UnclampedBasisCarryStrategy("p2", lookback_days=7, rebalance_hours=168),
                    TakerFlowSurgeStrategy("p3", short_window_days=7, long_window_days=30, rebalance_hours=168),
                ),
                rebalance_hours=168,
            ),
            None,
            None,
        ),
    ],
)
def test_bitwise_truncation_invariance_under_adversarial_future_spike(
    strategy,
    buf: int | None,
    vt: float | None,
    default_venue: VenueConfig,
) -> None:
    """Injecting 100x future prices/volumes/funding/flow/basis after bar K must change NOTHING for bars <= K."""
    full_panel = make_synthetic_panel(num_bars=360, num_symbols=35, seed=77)
    cutoff_bar = 280  # well after 30d warmup (180 bars)

    # Create adversarial mutated copy strictly AFTER cutoff_bar
    mutated = full_panel.slice_prefix(full_panel.num_bars - 1)
    mutated.open[cutoff_bar + 1 :] *= 100.0
    mutated.high[cutoff_bar + 1 :] *= 100.0
    mutated.low[cutoff_bar + 1 :] *= 100.0
    mutated.close[cutoff_bar + 1 :] *= 100.0
    mutated.mark_open[cutoff_bar + 1 :] *= 100.0
    mutated.mark_close[cutoff_bar + 1 :] *= 100.0
    mutated.quote_volume_usdt[cutoff_bar + 1 :] *= 1000.0
    mutated.taker_buy_quote_usdt[cutoff_bar + 1 :] = mutated.quote_volume_usdt[cutoff_bar + 1 :] * 0.99
    mutated.premium_close[cutoff_bar + 1 :] = -0.05
    mutated.funding_rate_sum[cutoff_bar + 1 :] = -0.25
    mutated.funding_mark_rate_sum[cutoff_bar + 1 :] = -500.0

    truncated = full_panel.slice_prefix(cutoff_bar)
    eval_start = datetime(2022, 1, 1, 0, 0, tzinfo=UTC)

    res_trunc = run_simulation(
        panel=truncated,
        strategy=strategy,
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=eval_start,
        hold_buffer_rank=buf,
        vol_target_ann=vt,
    )
    res_mut = run_simulation(
        panel=mutated,
        strategy=strategy,
        venue=default_venue,
        friction=default_venue.baseline_friction,
        eval_start_utc=eval_start,
        hold_buffer_rank=buf,
        vol_target_ann=vt,
    )

    n = res_trunc.equity_usd.size
    assert n > 10
    np.testing.assert_array_equal(res_trunc.equity_usd, res_mut.equity_usd[:n])
    np.testing.assert_array_equal(res_trunc.price_pnl_usd, res_mut.price_pnl_usd[:n])
    np.testing.assert_array_equal(res_trunc.funding_pnl_usd, res_mut.funding_pnl_usd[:n])
    np.testing.assert_array_equal(res_trunc.fee_cost_usd, res_mut.fee_cost_usd[:n])
    np.testing.assert_array_equal(res_trunc.slippage_cost_usd, res_mut.slippage_cost_usd[:n])
    np.testing.assert_array_equal(res_trunc.turnover_usd, res_mut.turnover_usd[:n])
