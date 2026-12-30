"""Hand-verified tests for Sharpe, daily PF, 4h MaxDD, Newey-West HAC t-stat, liquidation, and gates."""

from __future__ import annotations

import math
from datetime import UTC, datetime

import numpy as np
import pytest

from crypto_cs.config import GateConfig, VenueConfig
from crypto_cs.data.schemas import MS_PER_4H
from crypto_cs.engine.accounting import check_intraday_cross_margin_liquidation
from crypto_cs.engine.simulator import SimulationResult
from crypto_cs.evaluation.gates import evaluate_is_gates
from crypto_cs.evaluation.metrics import (
    PerformanceMetrics,
    compute_deflated_sharpe_ratio,
    compute_max_drawdown_pct,
    compute_newey_west_t_stat,
    evaluate_simulation,
)


def _dummy_sim_from_daily_pnls(
    daily_pnls: list[float],
    *,
    start_utc: datetime = datetime(2022, 1, 1, 0, 0, tzinfo=UTC),
    initial_capital: float = 800.0,
) -> SimulationResult:
    """Create a 4h SimulationResult where each day's PnL lands evenly across its 6 bars."""
    n_days = len(daily_pnls)
    n_bars = n_days * 6
    start_ms = int(start_utc.timestamp() * 1000)
    open_ts = start_ms + np.arange(n_bars, dtype=np.int64) * MS_PER_4H
    dec_ts = open_ts + MS_PER_4H

    net_pnl = np.zeros(n_bars, dtype=np.float64)
    for d, pnl in enumerate(daily_pnls):
        net_pnl[d * 6 : (d + 1) * 6] = pnl / 6.0

    equity = initial_capital + np.cumsum(net_pnl)
    zeros = np.zeros(n_bars, dtype=np.float64)
    return SimulationResult(
        strategy_id="hand_check",
        friction_name="stress_2x",
        ablate_funding_pnl=False,
        execution_lag_bars=0,
        initial_capital_usd=initial_capital,
        open_ts_ms=open_ts,
        decision_ts_ms=dec_ts,
        equity_usd=equity,
        price_pnl_usd=net_pnl.copy(),
        funding_pnl_usd=zeros.copy(),
        fee_cost_usd=zeros.copy(),
        slippage_cost_usd=zeros.copy(),
        net_pnl_usd=net_pnl,
        turnover_usd=zeros.copy(),
        long_notional_usd=np.full(n_bars, 400.0),
        short_notional_usd=np.full(n_bars, 400.0),
        gross_exposure_x=np.ones(n_bars),
        net_exposure_pct=zeros.copy(),
        active_long_count=np.full(n_bars, 10, dtype=np.int32),
        active_short_count=np.full(n_bars, 10, dtype=np.int32),
        rebalance_count=n_days,
        orders_executed=n_days * 2,
        skipped_deadband_count=0,
        skipped_min_notional_count=0,
        reduce_only_small_exits=0,
        min_margin_buffer_ratio=10.0,
        delist_events=[],
        liquidation_events=[],
        last_positions_qty=np.zeros(2),
    )


def test_hand_calculated_pf_maxdd_and_sharpe() -> None:
    # Day 0: +$80 (eq $880), Day 1: -$44 (eq $836), Day 2: +$44 (eq $880), Day 3: -$88 (eq $792)
    res = _dummy_sim_from_daily_pnls([80.0, -44.0, 44.0, -88.0], initial_capital=800.0)
    m = evaluate_simulation(res)

    # Daily PF = (80 + 44) / (44 + 88) = 124 / 132
    assert m.pf_daily == pytest.approx(124.0 / 132.0, rel=1e-9)
    # Peak = $880, Trough = $792 -> MaxDD = (880 - 792) / 880 = 10.0%
    assert m.max_dd_4h_pct == pytest.approx(0.10, abs=1e-9)
    assert compute_max_drawdown_pct(800.0, np.array([720.0, 800.0])) == pytest.approx(0.10)

    # Verify daily Sharpe formula sqrt(365) * mean / std(ddof=1)
    r = np.array([80.0 / 800.0, -44.0 / 880.0, 44.0 / 836.0, -88.0 / 880.0])
    expected_sharpe = math.sqrt(365.0) * float(r.mean()) / float(r.std(ddof=1))
    assert m.sharpe_ann == pytest.approx(expected_sharpe, rel=1e-9)


def test_newey_west_hac_penalizes_positive_autocorrelation() -> None:
    # Construct positively autocorrelated returns (AR(1) phi=0.7) -> HAC t-stat must be < IID t-stat
    rng = np.random.default_rng(123)
    n = 400
    eps = rng.normal(0.0, 0.01, size=n)
    r = np.zeros(n)
    for i in range(1, n):
        r[i] = 0.001 + 0.7 * r[i - 1] + eps[i]
    t_iid = math.sqrt(n) * float(r.mean()) / float(r.std(ddof=1))
    t_hac = compute_newey_west_t_stat(r, maxlags=5)
    assert t_iid > 0.0
    assert t_hac < t_iid


def test_intraday_mark_price_liquidation_detector(default_venue: VenueConfig) -> None:
    # Short 10 units at $100 ($1000 notional) on $800 equity; mark_high spikes to $178!
    # Loss = -$780 -> worst_equity = $20; maint_margin = 10 * $178 * 5% = $89 -> LIQUIDATION!
    ev, buf = check_intraday_cross_margin_liquidation(
        bar_idx=5,
        open_ts_ms=0,
        qty=np.array([-10.0]),
        open_prices=np.array([100.0]),
        mark_low=np.array([99.0]),
        mark_high=np.array([178.0]),
        equity_after_trades=800.0,
        symbols=("SQUEEZEUSDT",),
        venue=default_venue,
    )
    assert ev is not None
    assert ev.worst_equity_usd == pytest.approx(20.0)
    assert ev.maint_margin_usd == pytest.approx(89.0)
    assert buf < 1.0


def test_is_gate_evaluator_pass_and_fail_conditions() -> None:
    def _mk(
        *,
        sharpe: float = 1.5,
        pf: float = 1.35,
        dd: float = 0.10,
        tstat: float = 2.6,
        corr: float = 0.05,
        y22: float = 120.0,
        y23: float = 80.0,
        y24: float = 150.0,
        liqs: int = 0,
    ) -> PerformanceMetrics:
        net = y22 + y23 + y24
        return PerformanceMetrics(
            strategy_id="test_strat",
            friction_name="stress_2x",
            ablate_funding_pnl=False,
            initial_capital_usd=800.0,
            final_equity_usd=800.0 + net,
            total_return_pct=net / 800.0,
            cagr_pct=0.12,
            sharpe_ann=sharpe,
            pf_daily=pf,
            max_dd_4h_pct=dd,
            t_stat_iid=tstat + 0.1,
            t_stat_hac=tstat,
            t_stat_conservative=tstat,
            deflated_sharpe_prob=0.90,
            dsr_num_trials=10,
            corr_daily_pnl_btc=corr,
            corr_daily_ret_btc=corr,
            price_pnl_usd=net,
            funding_pnl_usd=0.0,
            fee_cost_usd=20.0,
            slippage_cost_usd=10.0,
            net_pnl_usd=net,
            annualized_turnover_x=15.0,
            yearly_net_pnl_usd={2022: y22, 2023: y23, 2024: y24},
            max_abs_net_exposure_pct=0.03,
            mean_gross_exposure_x=1.0,
            rebalance_count=365,
            orders_executed=1000,
            skipped_deadband_count=500,
            skipped_min_notional_count=0,
            reduce_only_small_exits=2,
            delist_event_count=0,
            liquidation_event_count=liqs,
            min_margin_buffer_ratio=12.0,
            num_days=1096,
        )

    gates = GateConfig()
    pass_res = evaluate_is_gates(
        baseline_metrics=_mk(sharpe=2.0, pf=1.5),
        stress_2x_metrics=_mk(sharpe=1.3, pf=1.25, dd=0.12, tstat=2.2, corr=0.10),
        inverted_placebo_metrics=_mk(sharpe=-1.2, y22=-50.0, y23=-50.0, y24=-50.0),
        random_placebo_metrics=[_mk(sharpe=0.2, y22=-10.0, y23=20.0, y24=10.0)],
        gates=gates,
    )
    assert pass_res.all_passed

    # Fail if 2023 chop year is negative
    fail_yr = evaluate_is_gates(
        baseline_metrics=_mk(sharpe=2.0, y23=-5.0),
        stress_2x_metrics=_mk(sharpe=1.3, y23=-15.0),
        inverted_placebo_metrics=_mk(sharpe=-1.2, y22=-50.0, y23=-50.0, y24=-50.0),
        random_placebo_metrics=[_mk(sharpe=0.2, y22=-10.0, y23=20.0, y24=10.0)],
        gates=gates,
    )
    assert not fail_yr.all_passed
    assert not fail_yr.checks["positive_all_3_is_years_baseline"]

    # Fail if BTC correlation >= 0.25
    fail_corr = evaluate_is_gates(
        baseline_metrics=_mk(corr=0.30),
        stress_2x_metrics=_mk(corr=0.28),
        inverted_placebo_metrics=_mk(sharpe=-1.2, y22=-50.0, y23=-50.0, y24=-50.0),
        random_placebo_metrics=[_mk(sharpe=0.2, y22=-10.0, y23=20.0, y24=10.0)],
        gates=gates,
    )
    assert not fail_corr.all_passed
    assert not fail_corr.checks["market_neutral_btc_corr_lt_0_25"]


def test_deflated_sharpe_ratio_monotonically_penalizes_more_trials() -> None:
    rng = np.random.default_rng(77)
    rets = rng.normal(0.0008, 0.01, size=1096)
    dsr_1 = compute_deflated_sharpe_ratio(rets, num_trials=1)
    dsr_10 = compute_deflated_sharpe_ratio(rets, num_trials=10)
    dsr_100 = compute_deflated_sharpe_ratio(rets, num_trials=100)
    assert 0.0 < dsr_100 < dsr_10 < dsr_1 < 1.0
