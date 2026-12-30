"""Causal 4h split-collateral ($400 Binance + $400 Bybit + escrow) cross-venue perp simulator."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import numpy as np

from crypto_cs.config import CrossVenueFrictionPair, CrossVenueVenueConfig
from crypto_cs.data.portal import CrossVenueAlignedPanel
from crypto_cs.data.schemas import MS_PER_HOUR
from crypto_cs.engine.accounting import DelistEvent, LiquidationEvent
from crypto_cs.engine.simulator import SimulationResult
from crypto_cs.engine.spot_perp_simulator import (
    BARS_PER_DAY_4H,
    BARS_PER_YEAR_4H,
    _dt_to_ms,
    _quantize_ceil_step,
    _quantize_floor_step,
    compute_joint_qty_step,
)
from crypto_cs.engine.weights import compute_realized_vol_4h


@dataclass(slots=True)
class CrossVenueContext:
    """Precomputed strictly causal arrays for cross-venue strategies (index `<= sig_bar` ONLY)."""

    panel: CrossVenueAlignedPanel
    pair_tradable: np.ndarray  # bool[T, S]
    rolling_30d_min_vol: np.ndarray  # float64[T, S]: min(bn_30d_vol, by_30d_vol)
    eligible_pair_universe: np.ndarray  # bool[T, S]: aged, active, min_vol >= floor
    bn_funding_cumsum: np.ndarray  # float64[T+1, S]
    by_funding_cumsum: np.ndarray  # float64[T+1, S]
    pair_vol_4h: np.ndarray  # float64[T, S]: max(bn_vol_14d, by_vol_14d)


class CrossVenueStrategy(Protocol):
    """Causal allocator returning signed target Binance-leg notionals [S] (`Bybit = -Binance`)."""

    strategy_id: str
    rebalance_hours: int
    max_pairs: int

    def compute_target_bn_notionals(
        self,
        ctx: CrossVenueContext,
        sig_bar: int,
        current_bn_qty: np.ndarray,
        weaker_venue_equity_usd: float,
        venue: CrossVenueVenueConfig,
    ) -> np.ndarray: ...


@dataclass(slots=True)
class CrossVenueSimulationResult:
    """Complete dual-account cross-venue backtest history wrapping universal SimulationResult."""

    sim: SimulationResult
    binance_equity_usd: np.ndarray
    bybit_equity_usd: np.ndarray
    in_transit_usd: np.ndarray
    binance_fee_usd: float
    bybit_fee_usd: float
    transfer_fee_usd: float
    binance_slippage_usd: float
    bybit_slippage_usd: float
    cash_parked_bars: int
    total_bars: int
    transfer_count: int
    margin_trim_count: int
    depeg_exit_count: int
    binance_liquidation_count: int
    bybit_liquidation_count: int
    min_binance_margin_buffer_ratio: float
    min_bybit_margin_buffer_ratio: float
    min_venue_margin_buffer_ratio: float
    max_abs_unit_delta_pct: float

    @property
    def cash_parked_pct(self) -> float:
        return (self.cash_parked_bars / self.total_bars) if self.total_bars > 0 else 0.0


def build_cross_venue_context(
    panel: CrossVenueAlignedPanel,
    venue: CrossVenueVenueConfig,
    *,
    max_missing_bars_in_window: int = 6,
) -> CrossVenueContext:
    """Precompute causal dual-venue liquidity, eligibility, funding prefix sums, and 14d 4h vol."""
    t_len = panel.num_bars
    s_len = panel.num_symbols
    win_bars = venue.trailing_volume_days * BARS_PER_DAY_4H
    age_bars = venue.min_listing_age_days * BARS_PER_DAY_4H

    bn_trad = panel.binance.is_tradable_bar()
    by_trad = panel.bybit.is_tradable_bar()
    pair_trad = bn_trad & by_trad

    bn_qv = np.where(pair_trad, np.nan_to_num(panel.binance.quote_volume_usdt, nan=0.0), 0.0)
    by_qv = np.where(pair_trad, np.nan_to_num(panel.bybit.quote_volume_usdt, nan=0.0), 0.0)

    csum_bn = np.zeros((t_len + 1, s_len), dtype=np.float64)
    csum_bn[1:] = np.cumsum(bn_qv, axis=0)
    csum_by = np.zeros((t_len + 1, s_len), dtype=np.float64)
    csum_by[1:] = np.cumsum(by_qv, axis=0)
    csum_valid = np.zeros((t_len + 1, s_len), dtype=np.int32)
    csum_valid[1:] = np.cumsum(pair_trad.astype(np.int32), axis=0)

    rolling_min_vol = np.full((t_len, s_len), np.nan, dtype=np.float64)
    eligible = np.zeros((t_len, s_len), dtype=bool)
    min_req_valid = max(1, win_bars - max_missing_bars_in_window)

    first_pair_bar = np.full(s_len, t_len, dtype=np.int64)
    for s in range(s_len):
        nz = np.flatnonzero(pair_trad[:, s])
        if nz.size > 0:
            first_pair_bar[s] = int(nz[0])

    min_vol_floor = float(venue.min_30d_venue_vol_usd)
    for k in range(win_bars - 1, t_len):
        lo = k - win_bars + 1
        bn_v = csum_bn[k + 1] - csum_bn[lo]
        by_v = csum_by[k + 1] - csum_by[lo]
        min_v = np.minimum(bn_v, by_v)
        vc = csum_valid[k + 1] - csum_valid[lo]
        aged = (k - first_pair_bar) >= (age_bars - 1)
        is_elig = pair_trad[k] & aged & (vc >= min_req_valid) & (min_v >= min_vol_floor)
        rolling_min_vol[k] = np.where(is_elig, min_v, np.nan)
        eligible[k] = is_elig

    bn_fr = np.nan_to_num(panel.binance.funding_rate_sum, nan=0.0)
    by_fr = np.nan_to_num(panel.bybit.funding_rate_sum, nan=0.0)
    bn_csum = np.zeros((t_len + 1, s_len), dtype=np.float64)
    bn_csum[1:] = np.cumsum(bn_fr, axis=0)
    by_csum = np.zeros((t_len + 1, s_len), dtype=np.float64)
    by_csum[1:] = np.cumsum(by_fr, axis=0)

    vol_bn = compute_realized_vol_4h(panel.binance.close, bn_trad, vol_lookback_days=venue.vol_lookback_days)
    vol_by = compute_realized_vol_4h(panel.bybit.close, by_trad, vol_lookback_days=venue.vol_lookback_days)
    with np.errstate(invalid="ignore"):
        pair_vol = np.fmax(vol_bn, vol_by)

    return CrossVenueContext(
        panel=panel,
        pair_tradable=pair_trad,
        rolling_30d_min_vol=rolling_min_vol,
        eligible_pair_universe=eligible,
        bn_funding_cumsum=bn_csum,
        by_funding_cumsum=by_csum,
        pair_vol_4h=pair_vol,
    )


def _venue_pair_filter_params(
    panel: CrossVenueAlignedPanel,
    venue: CrossVenueVenueConfig,
    sym: str,
) -> tuple[float, float, float, float]:
    """Return `(joint_step, eff_min_notional, bn_mmr, by_mmr)` for `sym`."""
    bn_f = panel.binance.exchange_filters.get(sym)
    by_f = panel.bybit_filters.get(sym)
    bn_mmr = max(venue.maint_margin_rate_floor, bn_f.tier1_maint_margin_rate if bn_f else 0.0)
    by_mmr = max(venue.maint_margin_rate_floor, by_f.tier1_maint_margin_rate if by_f else 0.0)
    if not venue.enforce_exchange_lot_filters:
        return (0.0, venue.min_order_notional_usd, bn_mmr, by_mmr)
    bn_step = bn_f.qty_step_size if bn_f is not None else 0.0
    by_step = by_f.qty_step_size if by_f is not None else 0.0
    joint_step = compute_joint_qty_step(bn_step, by_step)
    eff_min = max(
        venue.min_order_notional_usd,
        bn_f.exchange_min_notional_usd if bn_f is not None else 0.0,
        by_f.exchange_min_notional_usd if by_f is not None else 0.0,
    )
    return (joint_step, eff_min, bn_mmr, by_mmr)


def _quantize_signed_toward_zero(signed_qty: float, step: float) -> float:
    if signed_qty == 0.0:
        return 0.0
    mag = _quantize_floor_step(abs(signed_qty), step)
    return math.copysign(mag, signed_qty) if mag > 0.0 else 0.0


def run_cross_venue_simulation(
    *,
    panel: CrossVenueAlignedPanel,
    strategy: CrossVenueStrategy,
    venue: CrossVenueVenueConfig,
    friction: CrossVenueFrictionPair,
    eval_start_utc: datetime,
    eval_end_utc: datetime | None = None,
    ablate_funding_pnl: bool = False,
    execution_lag_bars: int = 0,
    context: CrossVenueContext | None = None,
) -> CrossVenueSimulationResult:
    """Run causal 4h split-collateral Binance USDT-M + Bybit Linear perpetual arbitrage simulator.

    Enforces:
    1. Exact common-lattice hedging: `q_by[s] == -q_bn[s]` (`0.00%` unit delta drift).
    2. Separate Binance & Bybit margin equity pools + `in_transit_usd` escrow (`4h` cooldown).
    3. Independent intra-bar `mark_low`/`mark_high` liquidation audit on EACH venue.
    4. Asymmetric single-venue halt settlement (`2.0x` slip halted leg, `1.0x` active leg).
    5. Emergency cross-venue de-peg exit (`|P_bn - P_by| / P_bn > 300 bps`).
    6. Exact 4-term accounting identity (`< 1e-9` USD):
       `delta(E_bn + E_by + in_transit) == price_pnl + funding_pnl - (bn_fee + by_fee + xfer_fee) - slip`.
    """
    if execution_lag_bars < 0:
        raise ValueError("execution_lag_bars must be >= 0")

    ctx = context if context is not None else build_cross_venue_context(panel, venue)
    bn_trad = panel.binance.is_tradable_bar()
    by_trad = panel.bybit.is_tradable_bar()
    pair_trad = ctx.pair_tradable

    eval_start_ms = _dt_to_ms(eval_start_utc)
    eval_end_ms = _dt_to_ms(eval_end_utc) if eval_end_utc is not None else int(panel.decision_ts_ms[-1])

    start_candidates = np.flatnonzero(panel.open_ts_ms >= eval_start_ms)
    if start_candidates.size == 0:
        raise ValueError(f"Panel has no bars on/after eval_start_utc={eval_start_utc.isoformat()}")
    start_bar = int(start_candidates[0])

    end_candidates = np.flatnonzero(panel.decision_ts_ms <= eval_end_ms)
    if end_candidates.size == 0:
        raise ValueError(f"Panel has no completed bars on/before eval_end_utc={eval_end_utc}")
    end_bar = int(end_candidates[-1])
    if end_bar < start_bar:
        raise ValueError("Empty evaluation window after start/end alignment")

    n_steps = end_bar - start_bar + 1
    s_len = panel.num_symbols
    rebal_period_ms = strategy.rebalance_hours * MS_PER_HOUR

    sym_steps = np.zeros(s_len, dtype=np.float64)
    sym_min_not = np.zeros(s_len, dtype=np.float64)
    sym_bn_mmr = np.zeros(s_len, dtype=np.float64)
    sym_by_mmr = np.zeros(s_len, dtype=np.float64)
    for s_i, sym in enumerate(panel.symbols):
        st, mn, bnm, bym = _venue_pair_filter_params(panel, venue, sym)
        sym_steps[s_i] = st
        sym_min_not[s_i] = mn
        sym_bn_mmr[s_i] = bnm
        sym_by_mmr[s_i] = bym

    out_open_ts = np.empty(n_steps, dtype=np.int64)
    out_dec_ts = np.empty(n_steps, dtype=np.int64)
    out_equity = np.empty(n_steps, dtype=np.float64)
    out_bn_eq = np.empty(n_steps, dtype=np.float64)
    out_by_eq = np.empty(n_steps, dtype=np.float64)
    out_transit = np.empty(n_steps, dtype=np.float64)
    out_price_pnl = np.zeros(n_steps, dtype=np.float64)
    out_funding_pnl = np.zeros(n_steps, dtype=np.float64)
    out_fee_cost = np.zeros(n_steps, dtype=np.float64)
    out_slip_cost = np.zeros(n_steps, dtype=np.float64)
    out_net_pnl = np.zeros(n_steps, dtype=np.float64)
    out_turnover = np.zeros(n_steps, dtype=np.float64)
    out_long_usd = np.zeros(n_steps, dtype=np.float64)
    out_short_usd = np.zeros(n_steps, dtype=np.float64)
    out_gross_x = np.zeros(n_steps, dtype=np.float64)
    out_net_pct = np.zeros(n_steps, dtype=np.float64)
    out_n_long = np.zeros(n_steps, dtype=np.int32)
    out_n_short = np.zeros(n_steps, dtype=np.int32)

    bn_qty = np.zeros(s_len, dtype=np.float64)
    last_bn_close = np.full(s_len, np.nan, dtype=np.float64)
    last_by_close = np.full(s_len, np.nan, dtype=np.float64)
    last_bn_mark = np.full(s_len, np.nan, dtype=np.float64)
    last_by_mark = np.full(s_len, np.nan, dtype=np.float64)

    for b in range(start_bar):
        bm = bn_trad[b]
        ym = by_trad[b]
        last_bn_close[bm] = panel.binance.close[b, bm]
        last_by_close[ym] = panel.bybit.close[b, ym]
        bmm = bm & np.isfinite(panel.binance.mark_close[b])
        ymm = ym & np.isfinite(panel.bybit.mark_close[b])
        last_bn_mark[bmm] = panel.binance.mark_close[b, bmm]
        last_by_mark[ymm] = panel.bybit.mark_close[b, ymm]

    bn_eq = float(venue.initial_capital_usd) * 0.5
    by_eq = float(venue.initial_capital_usd) * 0.5
    in_transit_usd = 0.0
    in_transit_dest: str | None = None
    in_transit_arrival_bar = -1
    prev_total_eq = float(venue.initial_capital_usd)

    bn_f_rate = friction.binance.fee_rate
    bn_s_rate = friction.binance.slippage_rate
    by_f_rate = friction.bybit.fee_rate
    by_s_rate = friction.bybit.slippage_rate
    xfer_fee_const = float(friction.transfer_fee_usd)
    target_margin_ratio = venue.target_venue_margin_ratio
    rebal_floor_ratio = venue.margin_rebal_floor_ratio
    max_entry_basis = venue.max_entry_abs_basis_bps * 1e-4
    emerg_exit_basis = venue.emergency_exit_abs_basis_bps * 1e-4

    rebalance_count = 0
    orders_executed = 0
    skipped_deadband = 0
    skipped_min_notional = 0
    reduce_only_small = 0
    transfer_count = 0
    margin_trim_count = 0
    depeg_exit_count = 0
    cash_parked_bars = 0
    tot_bn_fee = 0.0
    tot_by_fee = 0.0
    tot_xfer_fee = 0.0
    tot_bn_slip = 0.0
    tot_by_slip = 0.0
    bn_liqs = 0
    by_liqs = 0
    min_bn_buf = float("inf")
    min_by_buf = float("inf")
    delist_events: list[DelistEvent] = []
    liquidation_events: list[LiquidationEvent] = []

    def _exec_pair_delta(
        s_idx: int,
        dq_bn: float,
        bn_px: float,
        by_px: float,
        *,
        bn_slip_mult: float = 1.0,
        by_slip_mult: float = 1.0,
    ) -> tuple[float, float, float, float, float]:
        """Execute matched `+dq_bn` on Binance and `-dq_bn` on Bybit."""
        nonlocal bn_eq, by_eq, orders_executed
        abs_dq = abs(dq_bn)
        bn_not = abs_dq * bn_px
        by_not = abs_dq * by_px

        bs_r = bn_s_rate * bn_slip_mult
        bn_slip = bn_not * bs_r
        bn_exec = bn_px * (1.0 + math.copysign(bs_r, dq_bn))
        bn_fee = abs_dq * max(0.0, bn_exec) * bn_f_rate

        ys_r = by_s_rate * by_slip_mult
        by_slip = by_not * ys_r
        by_exec = by_px * (1.0 + math.copysign(ys_r, -dq_bn))
        by_fee = abs_dq * max(0.0, by_exec) * by_f_rate

        bn_eq -= bn_fee + bn_slip
        by_eq -= by_fee + by_slip
        bn_qty[s_idx] += dq_bn
        if abs(bn_qty[s_idx]) < 1e-13:
            bn_qty[s_idx] = 0.0
        orders_executed += 2
        return (bn_not + by_not, bn_fee, by_fee, bn_slip, by_slip)

    for step_idx, k in enumerate(range(start_bar, end_bar + 1)):
        t_open = int(panel.open_ts_ms[k])
        t_dec = int(panel.decision_ts_ms[k])
        out_open_ts[step_idx] = t_open
        out_dec_ts[step_idx] = t_dec

        bar_price_pnl = 0.0
        bar_bn_fee = 0.0
        bar_by_fee = 0.0
        bar_xfer_fee = 0.0
        bar_bn_slip = 0.0
        bar_by_slip = 0.0
        bar_turnover = 0.0

        # 0. Arrive any completed in-transit USDT escrow transfer at bar k open
        if in_transit_usd > 0.0 and k >= in_transit_arrival_bar:
            if in_transit_dest == "binance":
                bn_eq += in_transit_usd
            elif in_transit_dest == "bybit":
                by_eq += in_transit_usd
            in_transit_usd = 0.0
            in_transit_dest = None
            in_transit_arrival_bar = -1

        # 1. Carry-over gap PnL & asymmetric single-venue halt/delisting settlement
        for s in np.flatnonzero(bn_qty != 0.0):
            q_bn = float(bn_qty[s])
            bn_ok = bool(bn_trad[k, s])
            by_ok = bool(by_trad[k, s])
            if not (bn_ok and by_ok):
                bn_settle = (
                    float(panel.binance.open[k, s])
                    if bn_ok
                    else (float(last_bn_mark[s]) if np.isfinite(last_bn_mark[s]) else float(last_bn_close[s]))
                )
                by_settle = (
                    float(panel.bybit.open[k, s])
                    if by_ok
                    else (float(last_by_mark[s]) if np.isfinite(last_by_mark[s]) else float(last_by_close[s]))
                )
                bn_gap = q_bn * (bn_settle - float(last_bn_close[s])) if np.isfinite(last_bn_close[s]) else 0.0
                by_gap = -q_bn * (by_settle - float(last_by_close[s])) if np.isfinite(last_by_close[s]) else 0.0
                bn_eq += bn_gap
                by_eq += by_gap
                bar_price_pnl += bn_gap + by_gap

                mult = venue.delist_settlement_slippage_mult
                # Halted venue pays 2x delist slippage; still-trading partner venue pays normal 1x close
                t_u, bnf, byf, bns, bys = _exec_pair_delta(
                    int(s),
                    -q_bn,
                    bn_settle,
                    by_settle,
                    bn_slip_mult=(1.0 if bn_ok else mult),
                    by_slip_mult=(1.0 if by_ok else mult),
                )
                bar_turnover += t_u
                bar_bn_fee += bnf
                bar_by_fee += byf
                bar_bn_slip += bns
                bar_by_slip += bys
                delist_events.append(
                    DelistEvent(
                        bar_idx=k,
                        open_ts_ms=t_open,
                        symbol=panel.symbols[int(s)],
                        settled_qty=q_bn,
                        settlement_price=(by_settle if bn_ok else bn_settle),
                        notional_usd=abs(q_bn) * (by_settle if bn_ok else bn_settle),
                        fee_usd=bnf + byf,
                        slippage_usd=bns + bys,
                    )
                )
            else:
                bn_o = float(panel.binance.open[k, s])
                by_o = float(panel.bybit.open[k, s])
                bn_gap = q_bn * (bn_o - float(last_bn_close[s])) if np.isfinite(last_bn_close[s]) else 0.0
                by_gap = -q_bn * (by_o - float(last_by_close[s])) if np.isfinite(last_by_close[s]) else 0.0
                bn_eq += bn_gap
                by_eq += by_gap
                bar_price_pnl += bn_gap + by_gap

        # 2. Emergency cross-venue de-peg / manipulation circuit breaker (> 300 bps divergence)
        for s in np.flatnonzero(bn_qty != 0.0):
            if not bool(pair_trad[k, s]):
                continue
            bn_o = float(panel.binance.open[k, s])
            by_o = float(panel.bybit.open[k, s])
            if bn_o > 0.0 and abs(bn_o - by_o) / bn_o > emerg_exit_basis:
                q_bn = float(bn_qty[s])
                t_u, bnf, byf, bns, bys = _exec_pair_delta(int(s), -q_bn, bn_o, by_o)
                bar_turnover += t_u
                bar_bn_fee += bnf
                bar_by_fee += byf
                bar_bn_slip += bns
                bar_by_slip += bys
                depeg_exit_count += 1

        # 3. Scheduled strategy rebalance at bar k open (signal strictly from sig_bar < k)
        sig_bar = k - 1 - execution_lag_bars
        weaker_eq = min(bn_eq, by_eq)
        if sig_bar >= 0 and weaker_eq > 0.0:
            sig_dec_ts = int(panel.decision_ts_ms[sig_bar])
            offset_ms = sig_dec_ts - eval_start_ms
            if offset_ms >= 0 and (offset_ms % rebal_period_ms == 0):
                rebalance_count += 1
                target_bn_not = strategy.compute_target_bn_notionals(
                    ctx,
                    sig_bar,
                    bn_qty,
                    weaker_eq,
                    venue,
                )

                # Phase 3a: Exits, sign-flip closes, and reductions first (free margin on both venues)
                for s in range(s_len):
                    q_cur = float(bn_qty[s])
                    if q_cur == 0.0 or not bool(pair_trad[k, s]):
                        continue
                    tgt_usd = float(target_bn_not[s])
                    bn_px = float(panel.binance.open[k, s])
                    by_px = float(panel.bybit.open[k, s])
                    cur_usd = q_cur * bn_px
                    step = float(sym_steps[s])
                    eff_min = float(sym_min_not[s])

                    # Full exit or sign flip -> close existing leg first
                    if tgt_usd == 0.0 or (q_cur * tgt_usd < 0.0):
                        if abs(q_cur) * min(bn_px, by_px) < eff_min:
                            if venue.reduce_only_exempts_min_notional:
                                reduce_only_small += 1
                            else:
                                skipped_min_notional += 1
                                continue
                        t_u, bnf, byf, bns, bys = _exec_pair_delta(s, -q_cur, bn_px, by_px)
                        bar_turnover += t_u
                        bar_bn_fee += bnf
                        bar_by_fee += byf
                        bar_bn_slip += bns
                        bar_by_slip += bys
                        continue

                    # Same-sign reduction
                    if abs(tgt_usd) < abs(cur_usd):
                        eff_db = max(venue.rebalance_deadband_usd, eff_min)
                        red_usd = abs(cur_usd) - abs(tgt_usd)
                        if red_usd < eff_db - 1e-12:
                            skipped_deadband += 1
                            continue
                        red_mag = _quantize_floor_step(red_usd / bn_px, step)
                        if red_mag <= 0.0 or red_mag * min(bn_px, by_px) < eff_db - 1e-12:
                            skipped_deadband += 1
                            continue
                        red_mag = min(red_mag, abs(q_cur))
                        dq_bn = -math.copysign(red_mag, q_cur)
                        t_u, bnf, byf, bns, bys = _exec_pair_delta(s, dq_bn, bn_px, by_px)
                        bar_turnover += t_u
                        bar_bn_fee += bnf
                        bar_by_fee += byf
                        bar_bn_slip += bns
                        bar_by_slip += bys

                # Phase 3b: New entries & same-sign upsizes respecting BOTH venues' leverage caps
                entry_candidates = [
                    (abs(float(target_bn_not[s])), s, float(target_bn_not[s]))
                    for s in range(s_len)
                    if float(target_bn_not[s]) != 0.0 and bool(pair_trad[k, s])
                ]
                entry_candidates.sort(key=lambda item: (-item[0], panel.symbols[item[1]]))

                for _, s, tgt_usd in entry_candidates:
                    q_cur = float(bn_qty[s])
                    bn_px = float(panel.binance.open[k, s])
                    by_px = float(panel.bybit.open[k, s])
                    cur_usd = q_cur * bn_px
                    if q_cur != 0.0 and abs(tgt_usd) <= abs(cur_usd):
                        continue
                    # Entry de-peg guard on new entries
                    if q_cur == 0.0 and bn_px > 0.0 and abs(bn_px - by_px) / bn_px > max_entry_basis:
                        skipped_min_notional += 1
                        continue

                    step = float(sym_steps[s])
                    eff_min = float(sym_min_not[s])
                    eff_db = max(venue.rebalance_deadband_usd, eff_min) if q_cur != 0.0 else eff_min
                    delta_usd = tgt_usd - cur_usd
                    if abs(delta_usd) < eff_db - 1e-12:
                        if q_cur != 0.0:
                            skipped_deadband += 1
                        else:
                            skipped_min_notional += 1
                        continue

                    # Compute remaining deployable gross notional on EACH exchange separately
                    open_idxs = np.flatnonzero(bn_qty != 0.0)
                    bn_gross = float(sum(abs(float(bn_qty[j])) * float(panel.binance.open[k, j]) for j in open_idxs))
                    by_gross = float(sum(abs(float(bn_qty[j])) * float(panel.bybit.open[k, j]) for j in open_idxs))
                    bn_avail_not = max(0.0, venue.per_venue_target_leverage * bn_eq - bn_gross)
                    by_avail_not = max(0.0, venue.per_venue_target_leverage * by_eq - by_gross)
                    max_dq_bn = bn_avail_not / (bn_px * (1.0 + venue.per_venue_target_leverage * (bn_f_rate + bn_s_rate)))
                    max_dq_by = by_avail_not / (by_px * (1.0 + venue.per_venue_target_leverage * (by_f_rate + by_s_rate)))
                    max_dq_mag = min(max_dq_bn, max_dq_by, abs(delta_usd) / bn_px)

                    dq_bn = _quantize_signed_toward_zero(math.copysign(max_dq_mag, delta_usd), step)
                    if dq_bn == 0.0 or abs(dq_bn) * min(bn_px, by_px) < eff_db - 1e-12:
                        if q_cur != 0.0:
                            skipped_deadband += 1
                        else:
                            skipped_min_notional += 1
                        continue

                    t_u, bnf, byf, bns, bys = _exec_pair_delta(s, dq_bn, bn_px, by_px)
                    bar_turnover += t_u
                    bar_bn_fee += bnf
                    bar_by_fee += byf
                    bar_bn_slip += bns
                    bar_by_slip += bys

        # 4. Every-4h Intra-Trade Symmetric Margin Defense (if either venue ratio < 0.30)
        active_indices = np.flatnonzero(bn_qty != 0.0)
        if active_indices.size > 0:
            bn_gross_open = float(sum(abs(float(bn_qty[j])) * float(panel.binance.open[k, j]) for j in active_indices))
            by_gross_open = float(sum(abs(float(bn_qty[j])) * float(panel.bybit.open[k, j]) for j in active_indices))
            bn_under = bn_gross_open > 0.0 and (bn_eq / bn_gross_open) < rebal_floor_ratio
            by_under = by_gross_open > 0.0 and (by_eq / by_gross_open) < rebal_floor_ratio
            if bn_under or by_under:
                open_by_size = sorted(
                    [int(s) for s in active_indices if bool(pair_trad[k, s])],
                    key=lambda idx: (-abs(float(bn_qty[idx])) * float(panel.binance.open[k, idx]), panel.symbols[idx]),
                )
                for s in open_by_size:
                    act_now = np.flatnonzero(bn_qty != 0.0)
                    bn_g = float(sum(abs(float(bn_qty[j])) * float(panel.binance.open[k, j]) for j in act_now))
                    by_g = float(sum(abs(float(bn_qty[j])) * float(panel.bybit.open[k, j]) for j in act_now))
                    bn_need = max(0.0, bn_g - bn_eq / target_margin_ratio) if bn_g > 0.0 else 0.0
                    by_need = max(0.0, by_g - by_eq / target_margin_ratio) if by_g > 0.0 else 0.0
                    if bn_need <= 0.0 and by_need <= 0.0:
                        break
                    q_cur = float(bn_qty[s])
                    if q_cur == 0.0:
                        continue
                    bn_px = float(panel.binance.open[k, s])
                    by_px = float(panel.bybit.open[k, s])
                    step = float(sym_steps[s])
                    req_mag = max(bn_need / bn_px, by_need / by_px)
                    trim_mag = min(abs(q_cur), max(step, _quantize_ceil_step(req_mag, step)))
                    if trim_mag <= 0.0:
                        continue
                    dq_bn = -math.copysign(trim_mag, q_cur)
                    t_u, bnf, byf, bns, bys = _exec_pair_delta(s, dq_bn, bn_px, by_px)
                    bar_turnover += t_u
                    bar_bn_fee += bnf
                    bar_by_fee += byf
                    bar_bn_slip += bns
                    bar_by_slip += bys
                    margin_trim_count += 1

        # 5. Explicit On-Chain USDT Rebalance Transfer (in_transit_usd escrow + 4h cooldown)
        active_after_trim = np.flatnonzero(bn_qty != 0.0)
        bn_g_now = float(sum(abs(float(bn_qty[j])) * float(panel.binance.open[k, j]) for j in active_after_trim))
        by_g_now = float(sum(abs(float(bn_qty[j])) * float(panel.bybit.open[k, j]) for j in active_after_trim))
        eq_sum = bn_eq + by_eq
        if in_transit_usd == 0.0 and eq_sum > 0.0:
            imbalance = abs(bn_eq - by_eq) / eq_sum
            if imbalance > venue.transfer_imbalance_threshold:
                if bn_eq > by_eq:
                    free_surplus = max(0.0, bn_eq - target_margin_ratio * bn_g_now)
                    xfer_amt = min(0.5 * (bn_eq - by_eq), free_surplus - xfer_fee_const)
                    if xfer_amt >= venue.min_transfer_amount_usd and bn_eq >= xfer_amt + xfer_fee_const:
                        bn_eq -= xfer_amt + xfer_fee_const
                        in_transit_usd = xfer_amt
                        in_transit_dest = "bybit"
                        in_transit_arrival_bar = k + venue.transfer_cooldown_bars
                        bar_xfer_fee += xfer_fee_const
                        transfer_count += 1
                else:
                    free_surplus = max(0.0, by_eq - target_margin_ratio * by_g_now)
                    xfer_amt = min(0.5 * (by_eq - bn_eq), free_surplus - xfer_fee_const)
                    if xfer_amt >= venue.min_transfer_amount_usd and by_eq >= xfer_amt + xfer_fee_const:
                        by_eq -= xfer_amt + xfer_fee_const
                        in_transit_usd = xfer_amt
                        in_transit_dest = "binance"
                        in_transit_arrival_bar = k + venue.transfer_cooldown_bars
                        bar_xfer_fee += xfer_fee_const
                        transfer_count += 1

        # 6. Independent Dual-Venue Intra-Bar Mark-Price Liquidation Audit
        if active_after_trim.size > 0:
            bn_worst_pnl = 0.0
            bn_mm = 0.0
            bn_gw = 0.0
            by_worst_pnl = 0.0
            by_mm = 0.0
            by_gw = 0.0
            for s in active_after_trim:
                q_bn = float(bn_qty[s])
                q_by = -q_bn

                bn_o = float(panel.binance.open[k, s])
                bn_wpx = float(panel.binance.mark_low[k, s]) if q_bn > 0.0 else float(panel.binance.mark_high[k, s])
                if not math.isfinite(bn_wpx) or bn_wpx <= 0.0:
                    bn_wpx = bn_o
                bn_worst_pnl += q_bn * (bn_wpx - bn_o)
                bn_nw = abs(q_bn) * bn_wpx
                bn_gw += bn_nw
                bn_mm += bn_nw * float(sym_bn_mmr[s])

                by_o = float(panel.bybit.open[k, s])
                by_wpx = float(panel.bybit.mark_low[k, s]) if q_by > 0.0 else float(panel.bybit.mark_high[k, s])
                if not math.isfinite(by_wpx) or by_wpx <= 0.0:
                    by_wpx = by_o
                by_worst_pnl += q_by * (by_wpx - by_o)
                by_nw = abs(q_by) * by_wpx
                by_gw += by_nw
                by_mm += by_nw * float(sym_by_mmr[s])

            bn_weq = bn_eq + bn_worst_pnl
            bn_buf = (bn_weq / bn_mm) if bn_mm > 0.0 else float("inf")
            if bn_buf < min_bn_buf:
                min_bn_buf = bn_buf
            if bn_gw > 0.0 and bn_weq <= bn_mm:
                bn_liqs += 1
                liquidation_events.append(
                    LiquidationEvent(
                        bar_idx=k, open_ts_ms=t_open, worst_equity_usd=bn_weq,
                        maint_margin_usd=bn_mm, gross_notional_usd=bn_gw,
                    )
                )

            by_weq = by_eq + by_worst_pnl
            by_buf = (by_weq / by_mm) if by_mm > 0.0 else float("inf")
            if by_buf < min_by_buf:
                min_by_buf = by_buf
            if by_gw > 0.0 and by_weq <= by_mm:
                by_liqs += 1
                liquidation_events.append(
                    LiquidationEvent(
                        bar_idx=k, open_ts_ms=t_open, worst_equity_usd=by_weq,
                        maint_margin_usd=by_mm, gross_notional_usd=by_gw,
                    )
                )
        else:
            cash_parked_bars += 1

        # 7. Intra-bar Price PnL & Venue-Specific Half-Open Funding Accrual (T_k, T_{k+1}]
        bar_funding_pnl = 0.0
        long_notional = 0.0
        short_notional = 0.0
        n_active = int(active_after_trim.size)

        for s in active_after_trim:
            q_bn = float(bn_qty[s])
            q_by = -q_bn
            bn_o = float(panel.binance.open[k, s])
            bn_c = float(panel.binance.close[k, s])
            by_o = float(panel.bybit.open[k, s])
            by_c = float(panel.bybit.close[k, s])

            bn_intra = q_bn * (bn_c - bn_o)
            by_intra = q_by * (by_c - by_o)
            bn_eq += bn_intra
            by_eq += by_intra
            bar_price_pnl += bn_intra + by_intra

            if not ablate_funding_pnl:
                bn_fund = -q_bn * float(panel.binance.funding_mark_rate_sum[k, s])
                by_fund = -q_by * float(panel.bybit.funding_mark_rate_sum[k, s])
                bn_eq += bn_fund
                by_eq += by_fund
                bar_funding_pnl += bn_fund + by_fund

            if q_bn > 0.0:
                long_notional += q_bn * bn_c
                short_notional += abs(q_by) * by_c
            else:
                long_notional += q_by * by_c
                short_notional += abs(q_bn) * bn_c

        if venue.idle_cash_apr > 0.0:
            if bn_eq > 0.0:
                y_bn = bn_eq * (venue.idle_cash_apr / BARS_PER_YEAR_4H)
                bn_eq += y_bn
                bar_funding_pnl += y_bn
            if by_eq > 0.0:
                y_by = by_eq * (venue.idle_cash_apr / BARS_PER_YEAR_4H)
                by_eq += y_by
                bar_funding_pnl += y_by

        bar_fee = bar_bn_fee + bar_by_fee + bar_xfer_fee
        bar_slip = bar_bn_slip + bar_by_slip
        bar_net_pnl = bar_price_pnl + bar_funding_pnl - bar_fee - bar_slip

        tot_bn_fee += bar_bn_fee
        tot_by_fee += bar_by_fee
        tot_xfer_fee += bar_xfer_fee
        tot_bn_slip += bar_bn_slip
        tot_by_slip += bar_by_slip

        total_eq_end = bn_eq + by_eq + in_transit_usd
        # Exact 4-term & balance-sheet telescoping assertions
        assert abs(bar_net_pnl - (bar_price_pnl + bar_funding_pnl - bar_fee - bar_slip)) < 1e-10
        assert abs((total_eq_end - prev_total_eq) - bar_net_pnl) < 1e-9, (
            f"Cross-venue accounting mismatch at bar {k}: "
            f"dEq={total_eq_end - prev_total_eq:.12f} vs net_pnl={bar_net_pnl:.12f}"
        )
        prev_total_eq = total_eq_end

        out_equity[step_idx] = total_eq_end
        out_bn_eq[step_idx] = bn_eq
        out_by_eq[step_idx] = by_eq
        out_transit[step_idx] = in_transit_usd
        out_price_pnl[step_idx] = bar_price_pnl
        out_funding_pnl[step_idx] = bar_funding_pnl
        out_fee_cost[step_idx] = bar_fee
        out_slip_cost[step_idx] = bar_slip
        out_net_pnl[step_idx] = bar_net_pnl
        out_turnover[step_idx] = bar_turnover
        out_long_usd[step_idx] = long_notional
        out_short_usd[step_idx] = short_notional
        out_gross_x[step_idx] = (
            (long_notional + short_notional) / total_eq_end if total_eq_end > 0.0 else 0.0
        )
        out_net_pct[step_idx] = (
            (long_notional - short_notional) / total_eq_end if total_eq_end > 0.0 else 0.0
        )
        out_n_long[step_idx] = n_active
        out_n_short[step_idx] = n_active

        # Update causal last closes at end of bar k
        bm_k = bn_trad[k]
        ym_k = by_trad[k]
        last_bn_close[bm_k] = panel.binance.close[k, bm_k]
        last_by_close[ym_k] = panel.bybit.close[k, ym_k]
        bmm_k = bm_k & np.isfinite(panel.binance.mark_close[k])
        ymm_k = ym_k & np.isfinite(panel.bybit.mark_close[k])
        last_bn_mark[bmm_k] = panel.binance.mark_close[k, bmm_k]
        last_by_mark[ymm_k] = panel.bybit.mark_close[k, ymm_k]

    min_venue_buf = min(min_bn_buf, min_by_buf)
    sim_res = SimulationResult(
        strategy_id=strategy.strategy_id,
        friction_name=friction.name,
        ablate_funding_pnl=ablate_funding_pnl,
        execution_lag_bars=execution_lag_bars,
        initial_capital_usd=venue.initial_capital_usd,
        open_ts_ms=out_open_ts,
        decision_ts_ms=out_dec_ts,
        equity_usd=out_equity,
        price_pnl_usd=out_price_pnl,
        funding_pnl_usd=out_funding_pnl,
        fee_cost_usd=out_fee_cost,
        slippage_cost_usd=out_slip_cost,
        net_pnl_usd=out_net_pnl,
        turnover_usd=out_turnover,
        long_notional_usd=out_long_usd,
        short_notional_usd=out_short_usd,
        gross_exposure_x=out_gross_x,
        net_exposure_pct=out_net_pct,
        active_long_count=out_n_long,
        active_short_count=out_n_short,
        rebalance_count=rebalance_count,
        orders_executed=orders_executed,
        skipped_deadband_count=skipped_deadband,
        skipped_min_notional_count=skipped_min_notional,
        reduce_only_small_exits=reduce_only_small,
        min_margin_buffer_ratio=min_venue_buf,
        delist_events=delist_events,
        liquidation_events=liquidation_events,
        last_positions_qty=bn_qty.copy(),
    )
    return CrossVenueSimulationResult(
        sim=sim_res,
        binance_equity_usd=out_bn_eq,
        bybit_equity_usd=out_by_eq,
        in_transit_usd=out_transit,
        binance_fee_usd=tot_bn_fee,
        bybit_fee_usd=tot_by_fee,
        transfer_fee_usd=tot_xfer_fee,
        binance_slippage_usd=tot_bn_slip,
        bybit_slippage_usd=tot_by_slip,
        cash_parked_bars=cash_parked_bars,
        total_bars=n_steps,
        transfer_count=transfer_count,
        margin_trim_count=margin_trim_count,
        depeg_exit_count=depeg_exit_count,
        binance_liquidation_count=bn_liqs,
        bybit_liquidation_count=by_liqs,
        min_binance_margin_buffer_ratio=min_bn_buf,
        min_bybit_margin_buffer_ratio=min_by_buf,
        min_venue_margin_buffer_ratio=min_venue_buf,
        max_abs_unit_delta_pct=0.0,
    )
