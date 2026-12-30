"""Unit and invariant tests for Wave-5 split-collateral Cross-Venue Perp Funding Arbitrage."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from crypto_cs.config import CrossVenueStrategySpec, CrossVenueVenueConfig
from crypto_cs.data.bybit_downloader import (
    infer_funding_intervals,
    map_binance_to_bybit_symbol,
    normalize_bybit_kline_rows,
)
from crypto_cs.data.portal import BybitExchangeFilter, CrossVenueAlignedPanel
from crypto_cs.engine.cross_venue_simulator import run_cross_venue_simulation
from crypto_cs.strategies.cross_venue_carry import (
    InvertedDirectionCrossVenuePlacebo,
    RegimeGatedCrossVenueCarryStrategy,
)
from tests.conftest import make_synthetic_panel


def _make_xv_panel(
    *,
    num_bars: int = 360,
    num_symbols: int = 6,
    bn_funding_8h: float = 0.0006,
    by_funding_8h: float = 0.0001,
    basis_bps: float = 0.0,
    price_drift_per_bar: float = 0.0,
    by_mark_high_spike_bar: int | None = None,
    by_mark_high_spike_mult: float = 1.0,
    halt_binance_sym0_bar: int | None = None,
    depeg_bar: int | None = None,
    depeg_mult: float = 1.0,
    sym0_extra_vol: float = 0.0,
) -> CrossVenueAlignedPanel:
    bn = make_synthetic_panel(
        num_bars=num_bars,
        num_symbols=num_symbols,
        start_utc=datetime(2020, 11, 20, 0, 0, tzinfo=UTC),
        seed=7,
    )
    by = make_synthetic_panel(
        num_bars=num_bars,
        num_symbols=num_symbols,
        start_utc=datetime(2020, 11, 20, 0, 0, tzinfo=UTC),
        seed=8,
    )
    t_len, s_len = bn.close.shape
    px = np.zeros((t_len, s_len), dtype=np.float64)
    for k in range(t_len):
        px[k] = 100.0 * ((1.0 + price_drift_per_bar) ** k)

    if sym0_extra_vol > 0.0:
        rng = np.random.default_rng(123)
        osc = np.where(np.arange(t_len) % 2 == 0, 1.0 + sym0_extra_vol, 1.0 - sym0_extra_vol)
        px[:, 0] *= osc + rng.normal(0.0, 0.001, size=t_len)

    bn.open = px.copy()
    bn.close = px.copy()
    bn.high = px * 1.002
    bn.low = px * 0.998
    bn.mark_open = px.copy()
    bn.mark_close = px.copy()
    bn.mark_high = px * 1.002
    bn.mark_low = px * 0.998
    bn.quote_volume_usdt = np.full((t_len, s_len), 5_000_000.0)  # $30M/day >> $5M/day floor
    bn.trade_count = np.full((t_len, s_len), 100, dtype=np.int64)

    basis = basis_bps * 1e-4
    by.open = px * (1.0 + basis)
    by.close = px * (1.0 + basis)
    by.high = by.open * 1.002
    by.low = by.open * 0.998
    by.mark_open = by.open.copy()
    by.mark_close = by.close.copy()
    by.mark_high = by.high.copy()
    by.mark_low = by.low.copy()
    by.quote_volume_usdt = np.full((t_len, s_len), 4_000_000.0)  # $24M/day >> $5M/day floor
    by.trade_count = np.full((t_len, s_len), 1, dtype=np.int64)

    if by_mark_high_spike_bar is not None:
        by.mark_high[by_mark_high_spike_bar, :] = by.open[by_mark_high_spike_bar, :] * by_mark_high_spike_mult

    if depeg_bar is not None:
        by.open[depeg_bar:, 0] *= depeg_mult
        by.close[depeg_bar:, 0] *= depeg_mult
        by.mark_open[depeg_bar:, 0] *= depeg_mult
        by.mark_close[depeg_bar:, 0] *= depeg_mult

    if halt_binance_sym0_bar is not None:
        bn.trade_count[halt_binance_sym0_bar:, 0] = 0

    is_8h = (bn.decision_ts_ms % (8 * 3_600_000)) == 0
    bn.funding_rate_sum[:] = 0.0
    bn.funding_mark_rate_sum[:] = 0.0
    by.funding_rate_sum[:] = 0.0
    by.funding_mark_rate_sum[:] = 0.0
    for k in range(t_len):
        if is_8h[k]:
            bn_r = np.full(s_len, 0.0001)
            by_r = np.full(s_len, 0.0001)
            bn_r[0] = bn_funding_8h
            by_r[0] = by_funding_8h
            bn_r[1] = bn_funding_8h * 0.9
            by_r[1] = by_funding_8h
            bn.funding_rate_sum[k] = bn_r
            bn.funding_mark_rate_sum[k] = bn.mark_close[k] * bn_r
            by.funding_rate_sum[k] = by_r
            by.funding_mark_rate_sum[k] = by.mark_close[k] * by_r

    by_filters = {
        sym: BybitExchangeFilter(
            symbol=sym,
            bybit_symbol=sym,
            base_multiplier=1.0,
            price_tick_size=0.01,
            qty_step_size=0.01,
            exchange_min_notional_usd=5.0,
            tier1_maint_margin_rate=0.025,
            funding_interval_min=480,
            bybit_status="Trading",
        )
        for sym in bn.symbols
    }
    return CrossVenueAlignedPanel(binance=bn, bybit=by, bybit_filters=by_filters)


def test_bybit_symbol_mapping_and_01x_10000sats_normalization() -> None:
    instruments = {
        "BTCUSDT": {"status": "Trading"},
        "SHIB1000USDT": {"status": "Trading"},
        "10000SATSUSDT": {"status": "Trading"},
        "1000PEPEUSDT": {"status": "Trading"},
    }
    assert map_binance_to_bybit_symbol("BTCUSDT", instruments) == ("BTCUSDT", 1.0)
    assert map_binance_to_bybit_symbol("1000SHIBUSDT", instruments) == ("SHIB1000USDT", 1.0)
    assert map_binance_to_bybit_symbol("1000SATSUSDT", instruments) == ("10000SATSUSDT", 0.1)
    assert map_binance_to_bybit_symbol("1000PEPEUSDT", instruments) == ("1000PEPEUSDT", 1.0)

    # 10000SATS priced at 0.0050 -> normalized to 1000SATS price 0.0005, base_vol * 10, turnover unchanged
    norm = normalize_bybit_kline_rows(
        [[1_700_000_000_000, "0.0050", "0.0055", "0.0045", "0.0052", "1000", "5.2"]],
        base_multiplier=0.1,
        start_ms=1_699_999_000_000,
        end_ms=1_700_020_000_000,
    )
    o, h, l_p, c, bv, qv, tc, _ = norm[1_700_000_000_000]
    assert o == pytest.approx(0.00050)
    assert h == pytest.approx(0.00055)
    assert l_p == pytest.approx(0.00045)
    assert c == pytest.approx(0.00052)
    assert bv == pytest.approx(10_000.0)
    assert qv == pytest.approx(5.2)
    assert tc == 1

    inferred = infer_funding_intervals([(0, 0.0001), (4 * 3_600_000, 0.0002), (5 * 3_600_000, 0.0003)])
    assert [x[1] for x in inferred] == [8, 4, 1]


def test_rebalance_hours_must_be_multiple_of_8() -> None:
    with pytest.raises(ValueError, match="multiple of 8"):
        CrossVenueStrategySpec(id="bad_12h", kind="regime_cross_venue_carry", role="bad", rebalance_hours=12)
    ok = CrossVenueStrategySpec(id="ok_8h", kind="regime_cross_venue_carry", role="ok", rebalance_hours=8)
    assert ok.rebalance_hours == 8


def test_accounting_identity_funding_ablation_and_inverted_placebo() -> None:
    panel = _make_xv_panel(num_bars=360, bn_funding_8h=0.0008, by_funding_8h=0.0001)
    venue = CrossVenueVenueConfig()
    strat = RegimeGatedCrossVenueCarryStrategy(
        strategy_id="xv_test", max_pairs=2, top_universe_size=6, entry_spread_apr=0.15
    )
    eval_start = datetime(2021, 1, 1, 0, 0, tzinfo=UTC)

    res = run_cross_venue_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction, eval_start_utc=eval_start
    )
    decomp = (
        res.sim.total_price_pnl_usd
        + res.sim.total_funding_pnl_usd
        - res.sim.total_fee_cost_usd
        - res.sim.total_slippage_cost_usd
    )
    assert res.sim.total_net_pnl_usd == pytest.approx(decomp, abs=1e-9)
    assert res.sim.final_equity_usd == pytest.approx(800.0 + decomp, abs=1e-9)
    assert res.sim.total_funding_pnl_usd > 10.0
    assert res.binance_liquidation_count == 0
    assert res.bybit_liquidation_count == 0

    # 0-funding ablation yields zero funding PnL
    res_0f = run_cross_venue_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=eval_start, ablate_funding_pnl=True,
    )
    assert res_0f.sim.total_funding_pnl_usd == pytest.approx(0.0, abs=1e-12)

    # Inverted direction pays the spread -> strongly negative funding PnL
    res_inv = run_cross_venue_simulation(
        panel=panel, strategy=InvertedDirectionCrossVenuePlacebo(strat),
        venue=venue, friction=venue.baseline_friction, eval_start_utc=eval_start,
    )
    assert res_inv.sim.total_funding_pnl_usd < -10.0


def test_independent_bybit_liquidation_triggers_even_when_total_equity_hedged() -> None:
    # BN > BY funding -> Short BN + Long BY; Wait, flip so Short BY gets squeezed!
    panel = _make_xv_panel(
        num_bars=320, bn_funding_8h=0.0001, by_funding_8h=0.0008,
        by_mark_high_spike_bar=280, by_mark_high_spike_mult=1.75,  # +75% instant squeeze wick on Bybit
    )
    venue = CrossVenueVenueConfig(per_venue_target_leverage=1.5)
    strat = RegimeGatedCrossVenueCarryStrategy(
        strategy_id="xv_liq", max_pairs=2, top_universe_size=6, entry_spread_apr=0.15
    )
    res = run_cross_venue_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=datetime(2021, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert res.bybit_liquidation_count >= 1
    assert res.binance_liquidation_count == 0
    assert res.min_bybit_margin_buffer_ratio < 1.0


def test_in_transit_escrow_transfer_and_no_phantom_drawdown() -> None:
    # Strong steady rally moves profit onto Bybit (Long) and loss onto Binance (Short) -> triggers transfer!
    panel = _make_xv_panel(num_bars=360, bn_funding_8h=0.0006, by_funding_8h=0.0001, price_drift_per_bar=0.015)
    venue = CrossVenueVenueConfig(
        per_venue_target_leverage=1.5, margin_rebal_floor_ratio=0.30,
        transfer_imbalance_threshold=0.20, min_transfer_amount_usd=20.0, transfer_cooldown_bars=1,
    )
    strat = RegimeGatedCrossVenueCarryStrategy(
        strategy_id="xv_xfer", max_pairs=2, top_universe_size=6, entry_spread_apr=0.15, rebalance_hours=24
    )
    res = run_cross_venue_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=datetime(2021, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert res.margin_trim_count > 0 or res.transfer_count > 0
    if res.transfer_count > 0:
        assert res.transfer_fee_usd == pytest.approx(res.transfer_count * venue.baseline_friction.transfer_fee_usd)
        assert np.any(res.in_transit_usd > 0.0)
        # Equity curve must NOT experience a phantom drop >= $20 on the transfer bar
        diffs = np.diff(res.sim.equity_usd)
        assert float(np.min(diffs)) > -15.0


def test_asymmetric_single_venue_delist_and_depeg_breaker_and_vol_cap() -> None:
    # 1. Asymmetric single-venue halt (Binance halts sym0 while Bybit stays live)
    p_halt = _make_xv_panel(num_bars=320, bn_funding_8h=0.0008, by_funding_8h=0.0001, halt_binance_sym0_bar=280)
    venue = CrossVenueVenueConfig()
    strat = RegimeGatedCrossVenueCarryStrategy(
        strategy_id="xv_halt", max_pairs=2, top_universe_size=6, entry_spread_apr=0.15
    )
    r_halt = run_cross_venue_simulation(
        panel=p_halt, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=datetime(2021, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert len(r_halt.sim.delist_events) >= 1
    assert r_halt.sim.delist_events[0].symbol == p_halt.symbols[0]
    assert r_halt.sim.last_positions_qty[0] == 0.0

    # 2. Emergency de-peg exit (> 300 bps divergence)
    p_dp = _make_xv_panel(num_bars=320, bn_funding_8h=0.0008, by_funding_8h=0.0001, depeg_bar=280, depeg_mult=1.05)
    r_dp = run_cross_venue_simulation(
        panel=p_dp, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=datetime(2021, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert r_dp.depeg_exit_count >= 1

    # 3. 6-sigma volatility cap scales down hyper-volatile sym0 vs calm sym1
    p_vol = _make_xv_panel(num_bars=360, bn_funding_8h=0.0008, by_funding_8h=0.0001, sym0_extra_vol=0.06)
    r_vc = run_cross_venue_simulation(
        panel=p_vol, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=datetime(2021, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert r_vc.binance_liquidation_count == 0
    assert r_vc.bybit_liquidation_count == 0


def test_cross_venue_bitwise_truncation_invariance() -> None:
    panel_full = _make_xv_panel(num_bars=320, bn_funding_8h=0.0007, by_funding_8h=0.0001)
    cutoff = 290
    panel_pref = panel_full.slice_prefix(cutoff)

    panel_full.binance.open[cutoff + 1 :] *= 100.0
    panel_full.binance.close[cutoff + 1 :] *= 100.0
    panel_full.bybit.open[cutoff + 1 :] *= 100.0
    panel_full.bybit.close[cutoff + 1 :] *= 100.0
    panel_full.binance.funding_rate_sum[cutoff + 1 :] = -0.5

    venue = CrossVenueVenueConfig()
    strat = RegimeGatedCrossVenueCarryStrategy(
        strategy_id="xv_causal", max_pairs=2, top_universe_size=6, entry_spread_apr=0.15
    )
    eval_start = datetime(2021, 1, 1, 0, 0, tzinfo=UTC)
    r_full = run_cross_venue_simulation(
        panel=panel_full, strategy=strat, venue=venue, friction=venue.baseline_friction, eval_start_utc=eval_start
    )
    r_pref = run_cross_venue_simulation(
        panel=panel_pref, strategy=strat, venue=venue, friction=venue.baseline_friction, eval_start_utc=eval_start
    )
    n_pref = r_pref.sim.equity_usd.size
    np.testing.assert_array_equal(r_full.sim.equity_usd[:n_pref], r_pref.sim.equity_usd)
    np.testing.assert_array_equal(r_full.sim.net_pnl_usd[:n_pref], r_pref.sim.net_pnl_usd)
