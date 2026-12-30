"""Tests for causal crash-delisting exposure and FORCED_DELIST_SETTLEMENT accounting."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.engine.simulator import run_simulation
from crypto_cs.strategies.short_term_reversal import ShortTermReversalStrategy
from tests.conftest import make_synthetic_panel


def test_luna_style_crash_and_forced_delist_settlement() -> None:
    """Strategy must NOT avoid a crashing coin before halt, and must force-settle upon delist."""
    panel = make_synthetic_panel(num_bars=270, num_symbols=8, seed=31)
    # Symbol 2 ("ALT01USDT") is high-volume, crashes -60% on bar 221 (2022-01-01 20:00),
    # triggering 24h reversal LONG entry at bar 222 open, crashes another -80% on bar 222,
    # then HALTS / DELISTS permanently at bar 223!
    eval_start = datetime(2022, 1, 1, 0, 0, tzinfo=UTC)
    start_bar = int(np.flatnonzero(panel.open_ts_ms >= int(eval_start.timestamp() * 1000))[0])

    # Put a 24h crash right before the first rebalance (sig_bar = start_bar - 1)
    sig_bar = start_bar - 1
    panel.quote_volume_usdt[:, 2] = 1e11  # guaranteed in Top universe
    # Crash on sig_bar so reversal strategy ranks symbol 2 #1 LONG at start_bar open
    panel.close[sig_bar, 2] = panel.close[sig_bar - 6, 2] * 0.25
    panel.low[sig_bar, 2] = panel.close[sig_bar, 2] * 0.95
    panel.mark_close[sig_bar, 2] = panel.close[sig_bar, 2]

    # Bar start_bar: open at crash level, drops another 50%
    panel.open[start_bar, 2] = panel.close[sig_bar, 2]
    panel.close[start_bar, 2] = panel.open[start_bar, 2] * 0.50
    panel.low[start_bar, 2] = panel.close[start_bar, 2]
    panel.mark_open[start_bar, 2] = panel.open[start_bar, 2]
    panel.mark_close[start_bar, 2] = panel.close[start_bar, 2]
    panel.mark_low[start_bar, 2] = panel.close[start_bar, 2]

    # Bar start_bar + 1 onward: DELISTED (NaN prices, trade_count == 0)
    halt_bar = start_bar + 1
    panel.open[halt_bar:, 2] = np.nan
    panel.high[halt_bar:, 2] = np.nan
    panel.low[halt_bar:, 2] = np.nan
    panel.close[halt_bar:, 2] = np.nan
    panel.mark_open[halt_bar:, 2] = np.nan
    panel.mark_close[halt_bar:, 2] = np.nan
    panel.trade_count[halt_bar:, 2] = 0
    panel.quote_volume_usdt[halt_bar:, 2] = 0.0

    venue = VenueConfig(
        initial_capital_usd=800.0,
        long_leg_count=2,
        short_leg_count=2,
        top_universe_size=8,
        max_single_coin_side_weight=0.5,
    )
    strat = ShortTermReversalStrategy("rev_delist_test", lookback_days=1, rebalance_hours=24)
    res = run_simulation(
        panel=panel,
        strategy=strat,
        venue=venue,
        friction=venue.baseline_friction,
        eval_start_utc=eval_start,
    )

    # Must have triggered forced delist settlement on ALT01USDT at halt_bar
    assert len(res.delist_events) == 1
    ev = res.delist_events[0]
    assert ev.symbol == panel.symbols[2]
    assert ev.bar_idx == halt_bar
    assert ev.settled_qty > 0.0
    assert ev.fee_usd > 0.0
    assert ev.slippage_usd > 0.0
    # Position must be 0 after forced settlement (no zombie leg!)
    assert res.last_positions_qty[2] == pytest.approx(0.0)
    # Exact 4-term accounting identity still holds across the forced settlement bar
    recon = res.price_pnl_usd + res.funding_pnl_usd - res.fee_cost_usd - res.slippage_cost_usd
    np.testing.assert_allclose(res.net_pnl_usd, recon, atol=1e-10)
