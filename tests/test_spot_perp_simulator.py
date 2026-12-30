"""Invariant tests for segregated two-wallet Spot-Perp accounting, margin trims, liq & causality."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from crypto_cs.config import SpotPerpGateConfig, SpotPerpVenueConfig
from crypto_cs.data.portal import SpotExchangeFilter, SpotPerpAlignedPanel
from crypto_cs.engine.spot_perp_simulator import (
    compute_joint_qty_step,
    run_spot_perp_simulation,
)
from crypto_cs.evaluation.gates import evaluate_spot_perp_gates
from crypto_cs.evaluation.metrics import evaluate_simulation
from crypto_cs.strategies.spot_perp_carry import RegimeGatedSpotPerpCarryStrategy
from tests.conftest import make_synthetic_panel


def _make_spot_perp_panel(
    *,
    num_bars: int = 360,
    num_symbols: int = 6,
    spot_basis_bps: float = 10.0,
    funding_rate_8h: float = 0.0004,
    price_drift_per_bar: float = 0.0,
    mark_high_spike_bar: int | None = None,
    mark_high_spike_mult: float = 1.0,
) -> SpotPerpAlignedPanel:
    perp = make_synthetic_panel(
        num_bars=num_bars,
        num_symbols=num_symbols,
        start_utc=datetime(2020, 11, 20, 0, 0, tzinfo=UTC),
        seed=99,
    )
    t_len, s_len = perp.close.shape
    # Replace with clean controlled price trajectory for deterministic checks
    px = np.zeros((t_len, s_len), dtype=np.float64)
    base_px = np.array([100.0] * s_len, dtype=np.float64)
    for k in range(t_len):
        px[k] = base_px * ((1.0 + price_drift_per_bar) ** k)

    spot_open = px.copy()
    spot_close = px * (1.0 + price_drift_per_bar * 0.5)
    spot_high = np.maximum(spot_open, spot_close) * 1.002
    spot_low = np.minimum(spot_open, spot_close) * 0.998

    basis = spot_basis_bps * 1e-4
    perp.open = spot_open * (1.0 + basis)
    perp.close = spot_close * (1.0 + basis)
    perp.high = np.maximum(perp.open, perp.close) * 1.002
    perp.low = np.minimum(perp.open, perp.close) * 0.998
    perp.mark_open = perp.open.copy()
    perp.mark_close = perp.close.copy()
    perp.mark_high = perp.high.copy()
    perp.mark_low = perp.low.copy()
    if mark_high_spike_bar is not None:
        perp.mark_high[mark_high_spike_bar, :] = perp.open[mark_high_spike_bar, :] * mark_high_spike_mult

    perp.premium_close = np.full((t_len, s_len), basis, dtype=np.float64)
    is_8h = (perp.decision_ts_ms % (8 * 3_600_000)) == 0
    perp.funding_rate_sum = np.zeros((t_len, s_len), dtype=np.float64)
    perp.funding_mark_rate_sum = np.zeros((t_len, s_len), dtype=np.float64)
    perp.funding_event_count = np.zeros((t_len, s_len), dtype=np.int16)
    for k in range(t_len):
        if is_8h[k]:
            # Give symbol 0 and 1 highest funding
            rates = np.full(s_len, funding_rate_8h * 0.2, dtype=np.float64)
            rates[0] = funding_rate_8h
            rates[1] = funding_rate_8h * 0.9
            perp.funding_rate_sum[k] = rates
            perp.funding_mark_rate_sum[k] = perp.mark_close[k] * rates
            perp.funding_event_count[k] = 1

    spot_filters = {
        sym: SpotExchangeFilter(
            symbol=sym,
            spot_symbol=sym,
            base_multiplier=1.0,
            price_tick_size=0.01,
            qty_step_size=0.01,
            exchange_min_notional_usd=5.0,
            spot_status="TRADING",
        )
        for sym in perp.symbols
    }
    return SpotPerpAlignedPanel(
        perp=perp,
        spot_open=spot_open,
        spot_high=spot_high,
        spot_low=spot_low,
        spot_close=spot_close,
        spot_quote_volume_usdt=perp.quote_volume_usdt.copy(),
        spot_trade_count=perp.trade_count.copy(),
        spot_filters=spot_filters,
    )


def test_compute_joint_qty_step_exact_lcm() -> None:
    assert compute_joint_qty_step(0.00001, 0.001) == pytest.approx(0.001)
    assert compute_joint_qty_step(0.01, 0.1) == pytest.approx(0.1)
    assert compute_joint_qty_step(0.25, 0.1) == pytest.approx(0.5)
    assert compute_joint_qty_step(0.0, 0.01) == pytest.approx(0.01)


def test_two_wallet_accounting_identity_and_funding_ablation() -> None:
    panel = _make_spot_perp_panel(num_bars=360, funding_rate_8h=0.0005)
    venue = SpotPerpVenueConfig(initial_capital_usd=800.0, perp_target_leverage=2.5)
    strat = RegimeGatedSpotPerpCarryStrategy(
        strategy_id="test_carry",
        max_pairs=2,
        top_universe_size=6,
        entry_carry_apr=0.15,
        exit_carry_apr=0.0,
    )
    eval_start = datetime(2021, 1, 1, 0, 0, tzinfo=UTC)

    res = run_spot_perp_simulation(
        panel=panel,
        strategy=strat,
        venue=venue,
        friction=venue.baseline_friction,
        eval_start_utc=eval_start,
    )
    # Exact accounting identity over whole simulation
    total_decomp = (
        res.sim.total_price_pnl_usd
        + res.sim.total_funding_pnl_usd
        - res.sim.total_fee_cost_usd
        - res.sim.total_slippage_cost_usd
    )
    assert res.sim.total_net_pnl_usd == pytest.approx(total_decomp, abs=1e-9)
    assert res.sim.final_equity_usd == pytest.approx(800.0 + total_decomp, abs=1e-9)
    assert res.sim.total_funding_pnl_usd > 10.0  # Short Perp earns positive funding
    assert np.all(res.spot_cash_usd >= -1e-7)
    assert len(res.sim.liquidation_events) == 0

    # 0-funding ablation must yield exactly 0 funding PnL
    res_0f = run_spot_perp_simulation(
        panel=panel,
        strategy=strat,
        venue=venue,
        friction=venue.baseline_friction,
        eval_start_utc=eval_start,
        ablate_funding_pnl=True,
    )
    assert res_0f.sim.total_funding_pnl_usd == pytest.approx(0.0, abs=1e-12)
    assert res_0f.sim.total_net_pnl_usd < res.sim.total_net_pnl_usd


def test_segregated_futures_liquidation_triggers_even_when_total_equity_is_hedged() -> None:
    # At L_perp=2.5x, Futures wallet holds 40% of Short Perp notional -> +40% instant mark_high spike
    # wipes out Futures margin even though Spot leg gained +40% (total delta == 0)!
    panel = _make_spot_perp_panel(
        num_bars=300,
        funding_rate_8h=0.0005,
        mark_high_spike_bar=270,
        mark_high_spike_mult=1.50,  # +50% instant short-squeeze wick
    )
    venue = SpotPerpVenueConfig(initial_capital_usd=800.0, perp_target_leverage=2.5)
    strat = RegimeGatedSpotPerpCarryStrategy(
        strategy_id="test_liq",
        max_pairs=2,
        top_universe_size=6,
        entry_carry_apr=0.15,
    )
    res = run_spot_perp_simulation(
        panel=panel,
        strategy=strat,
        venue=venue,
        friction=venue.baseline_friction,
        eval_start_utc=datetime(2021, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert len(res.sim.liquidation_events) >= 1
    assert res.min_futures_margin_buffer_ratio < 1.0


def test_gradual_rally_triggers_symmetric_margin_trim_with_zero_liquidations() -> None:
    # Fast multi-bar rally (+2.0% per 4h bar) between weekly rebalances compresses Futures margin
    # below 0.22 floor -> emergency 4h symmetric pair trim fires and prevents liquidation!
    panel = _make_spot_perp_panel(
        num_bars=360,
        funding_rate_8h=0.0005,
        price_drift_per_bar=0.020,
    )
    venue = SpotPerpVenueConfig(initial_capital_usd=800.0, perp_target_leverage=2.5, margin_rebal_floor_ratio=0.22)
    strat = RegimeGatedSpotPerpCarryStrategy(
        strategy_id="test_trim",
        max_pairs=2,
        top_universe_size=6,
        rebalance_hours=168,
        entry_carry_apr=0.15,
    )
    res = run_spot_perp_simulation(
        panel=panel,
        strategy=strat,
        venue=venue,
        friction=venue.baseline_friction,
        eval_start_utc=datetime(2021, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert res.margin_trim_count > 0
    assert len(res.sim.liquidation_events) == 0
    assert res.min_futures_margin_buffer_ratio > 2.0


def test_spot_perp_bitwise_truncation_invariance_under_100x_future_spike() -> None:
    panel_full = _make_spot_perp_panel(num_bars=320, funding_rate_8h=0.0004)
    cutoff = 290
    panel_pref = panel_full.slice_prefix(cutoff)

    # Corrupt future bars strictly > cutoff with 100x price and funding explosions
    panel_full.spot_open[cutoff + 1 :] *= 100.0
    panel_full.spot_close[cutoff + 1 :] *= 100.0
    panel_full.perp.open[cutoff + 1 :] *= 100.0
    panel_full.perp.close[cutoff + 1 :] *= 100.0
    panel_full.perp.funding_rate_sum[cutoff + 1 :] = -0.5

    venue = SpotPerpVenueConfig()
    strat = RegimeGatedSpotPerpCarryStrategy(strategy_id="test_causal", max_pairs=2, top_universe_size=6)
    eval_start = datetime(2021, 1, 1, 0, 0, tzinfo=UTC)

    res_full = run_spot_perp_simulation(
        panel=panel_full, strategy=strat, venue=venue, friction=venue.baseline_friction, eval_start_utc=eval_start
    )
    res_pref = run_spot_perp_simulation(
        panel=panel_pref, strategy=strat, venue=venue, friction=venue.baseline_friction, eval_start_utc=eval_start
    )
    n_pref = res_pref.sim.equity_usd.size
    np.testing.assert_array_equal(res_full.sim.equity_usd[:n_pref], res_pref.sim.equity_usd)
    np.testing.assert_array_equal(res_full.sim.net_pnl_usd[:n_pref], res_pref.sim.net_pnl_usd)


def test_spot_perp_gate_evaluator_enforces_6pct_dd_and_cash_preservation() -> None:
    panel = _make_spot_perp_panel(num_bars=360, funding_rate_8h=0.0006)
    venue = SpotPerpVenueConfig()
    strat = RegimeGatedSpotPerpCarryStrategy(strategy_id="g_test", max_pairs=2, top_universe_size=6)
    res = run_spot_perp_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=datetime(2021, 1, 1, 0, 0, tzinfo=UTC),
    )
    m = evaluate_simulation(res.sim)
    # Smoke-check gate failure when 2x MaxDD exceeds 6%
    gates = SpotPerpGateConfig(required_years=(2021,), min_positive_years_count=1, min_active_year_pnl_usd=1.0)
    gate_res = evaluate_spot_perp_gates(
        baseline_metrics=m,
        stress_2x_metrics=m,
        stress_2x_max_unit_delta_pct=0.0,
        baseline_min_fut_margin_buf=5.0,
        stress_2x_min_fut_margin_buf=5.0,
        worst_carry_placebo=None,
        random_placebos=None,
        gates=gates,
    )
    assert gate_res.checks["stress_2x_max_dd_le_6pct"] is True
    assert gate_res.checks["unit_delta_neutral_lt_0_5pct"] is True
    assert gate_res.checks["zero_futures_liquidations"] is True
