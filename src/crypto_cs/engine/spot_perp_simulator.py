"""Causal 4h master-clock segregated two-wallet ($800 Spot + Futures) Spot-Perp simulator."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

import numpy as np

from crypto_cs.config import SpotPerpFrictionPair, SpotPerpVenueConfig
from crypto_cs.data.portal import SpotPerpAlignedPanel
from crypto_cs.data.schemas import MS_PER_HOUR
from crypto_cs.engine.accounting import DelistEvent, LiquidationEvent
from crypto_cs.engine.simulator import SimulationResult

BARS_PER_DAY_4H = 6
BARS_PER_YEAR_4H = BARS_PER_DAY_4H * 365


def _dt_to_ms(dt: datetime) -> int:
    utc_dt = dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    return int(round(utc_dt.timestamp() * 1000))


def compute_joint_qty_step(spot_step: float, perp_step: float) -> float:
    """Compute exact common-lattice quantity step `lcm(spot_step, perp_step)` so `q_spot == -q_perp`."""
    s = float(spot_step) if (math.isfinite(spot_step) and spot_step > 0.0) else 0.0
    p = float(perp_step) if (math.isfinite(perp_step) and perp_step > 0.0) else 0.0
    if s == 0.0 and p == 0.0:
        return 0.0
    if s == 0.0:
        return p
    if p == 0.0:
        return s

    ds = Decimal(f"{s:.12g}").normalize()
    dp = Decimal(f"{p:.12g}").normalize()
    exp_s = -int(ds.as_tuple().exponent) if ds.as_tuple().exponent < 0 else 0
    exp_p = -int(dp.as_tuple().exponent) if dp.as_tuple().exponent < 0 else 0
    scale_exp = max(exp_s, exp_p)
    scale = Decimal(10) ** scale_exp
    int_s = int((ds * scale).to_integral_value())
    int_p = int((dp * scale).to_integral_value())
    if int_s <= 0 or int_p <= 0:
        return max(s, p)
    lcm_int = math.lcm(int_s, int_p)
    return float(Decimal(lcm_int) / scale)


def _quantize_floor_step(qty: float, step: float) -> float:
    if qty <= 0.0:
        return 0.0
    if step <= 0.0:
        return qty
    # Small 1e-12 nudge avoids floating-point floor loss on exact integer multiples
    n_steps = math.floor((qty / step) + 1e-12)
    return max(0.0, n_steps * step)


def _quantize_ceil_step(qty: float, step: float) -> float:
    if qty <= 0.0:
        return 0.0
    if step <= 0.0:
        return qty
    n_steps = math.ceil((qty / step) - 1e-12)
    return max(0.0, n_steps * step)


@dataclass(slots=True)
class SpotPerpContext:
    """Precomputed strictly causal arrays for Spot-Perp strategies (index `<= sig_bar` ONLY)."""

    panel: SpotPerpAlignedPanel
    pair_tradable: np.ndarray  # bool[T, S]
    rolling_30d_pair_vol: np.ndarray  # float64[T, S]: min(perp_30d_vol, spot_30d_vol)
    eligible_pair_universe: np.ndarray  # bool[T, S]
    funding_rate_sum_cumsum: np.ndarray  # float64[T+1, S]
    premium_close_clean: np.ndarray  # float64[T, S] (NaN where missing)


class SpotPerpStrategy(Protocol):
    """Causal Spot-Perp allocator returning non-negative target pair notionals [S] at `sig_bar`."""

    strategy_id: str
    rebalance_hours: int
    max_pairs: int

    def compute_target_pair_notionals(
        self,
        ctx: SpotPerpContext,
        sig_bar: int,
        current_pair_qty: np.ndarray,
        max_deployable_notional_usd: float,
    ) -> np.ndarray: ...


@dataclass(slots=True)
class SpotPerpSimulationResult:
    """Complete two-wallet Spot-Perp backtest history, wrapping standard SimulationResult."""

    sim: SimulationResult
    spot_cash_usd: np.ndarray
    futures_equity_usd: np.ndarray
    spot_fee_usd: float
    perp_fee_usd: float
    spot_slippage_usd: float
    perp_slippage_usd: float
    cash_parked_bars: int
    total_bars: int
    internal_transfer_count: int
    margin_trim_count: int
    min_futures_margin_buffer_ratio: float
    max_abs_unit_delta_pct: float

    @property
    def cash_parked_pct(self) -> float:
        return (self.cash_parked_bars / self.total_bars) if self.total_bars > 0 else 0.0


def build_spot_perp_context(
    panel: SpotPerpAlignedPanel,
    venue: SpotPerpVenueConfig,
    *,
    max_missing_bars_in_window: int = 6,
) -> SpotPerpContext:
    """Precompute causal paired Spot+Perp 30d liquidity, eligibility, and funding prefix sums."""
    t_len = panel.num_bars
    s_len = panel.num_symbols
    win_bars = venue.trailing_volume_days * BARS_PER_DAY_4H
    age_bars = venue.min_listing_age_days * BARS_PER_DAY_4H

    pair_tradable = panel.is_pair_tradable_bar()
    p_qvol = np.where(pair_tradable, np.nan_to_num(panel.perp.quote_volume_usdt, nan=0.0), 0.0)
    s_qvol = np.where(pair_tradable, np.nan_to_num(panel.spot_quote_volume_usdt, nan=0.0), 0.0)

    csum_p = np.zeros((t_len + 1, s_len), dtype=np.float64)
    csum_p[1:] = np.cumsum(p_qvol, axis=0)
    csum_s = np.zeros((t_len + 1, s_len), dtype=np.float64)
    csum_s[1:] = np.cumsum(s_qvol, axis=0)
    csum_valid = np.zeros((t_len + 1, s_len), dtype=np.int32)
    csum_valid[1:] = np.cumsum(pair_tradable.astype(np.int32), axis=0)

    rolling_vol = np.full((t_len, s_len), np.nan, dtype=np.float64)
    eligible = np.zeros((t_len, s_len), dtype=bool)
    min_req_valid = max(1, win_bars - max_missing_bars_in_window)

    first_pair_bar = np.full(s_len, t_len, dtype=np.int64)
    for s in range(s_len):
        nz = np.flatnonzero(pair_tradable[:, s])
        if nz.size > 0:
            first_pair_bar[s] = int(nz[0])

    for k in range(win_bars - 1, t_len):
        lo = k - win_bars + 1
        pv = csum_p[k + 1] - csum_p[lo]
        sv = csum_s[k + 1] - csum_s[lo]
        min_v = np.minimum(pv, sv)
        vc = csum_valid[k + 1] - csum_valid[lo]
        aged = (k - first_pair_bar) >= (age_bars - 1)
        is_elig = pair_tradable[k] & aged & (vc >= min_req_valid) & (min_v > 0.0)
        rolling_vol[k] = np.where(is_elig, min_v, np.nan)
        eligible[k] = is_elig

    fr_clean = np.nan_to_num(panel.perp.funding_rate_sum, nan=0.0)
    fr_cumsum = np.zeros((t_len + 1, s_len), dtype=np.float64)
    fr_cumsum[1:] = np.cumsum(fr_clean, axis=0)

    return SpotPerpContext(
        panel=panel,
        pair_tradable=pair_tradable,
        rolling_30d_pair_vol=rolling_vol,
        eligible_pair_universe=eligible,
        funding_rate_sum_cumsum=fr_cumsum,
        premium_close_clean=panel.perp.premium_close,
    )


def _pair_filter_params(
    panel: SpotPerpAlignedPanel,
    venue: SpotPerpVenueConfig,
    sym: str,
) -> tuple[float, float, float]:
    """Return `(joint_qty_step, effective_min_notional_usd, maint_margin_rate)` for `sym`."""
    pf = panel.perp.exchange_filters.get(sym)
    sf = panel.spot_filters.get(sym)
    mmr = max(venue.maint_margin_rate_floor, pf.tier1_maint_margin_rate if pf else 0.0)
    if not venue.enforce_exchange_lot_filters:
        return (0.0, venue.min_order_notional_usd, mmr)
    p_step = pf.qty_step_size if pf is not None else 0.0
    s_step = sf.qty_step_size if sf is not None else 0.0
    joint_step = compute_joint_qty_step(s_step, p_step)
    eff_min = max(
        venue.min_order_notional_usd,
        pf.exchange_min_notional_usd if pf is not None else 0.0,
        sf.exchange_min_notional_usd if sf is not None else 0.0,
    )
    return (joint_step, eff_min, mmr)


def run_spot_perp_simulation(
    *,
    panel: SpotPerpAlignedPanel,
    strategy: SpotPerpStrategy,
    venue: SpotPerpVenueConfig,
    friction: SpotPerpFrictionPair,
    eval_start_utc: datetime,
    eval_end_utc: datetime | None = None,
    ablate_funding_pnl: bool = False,
    execution_lag_bars: int = 0,
    context: SpotPerpContext | None = None,
) -> SpotPerpSimulationResult:
    """Run causal 4h two-wallet Spot-Perp cash-and-carry simulation with exact accounting.

    Invariants enforced on every bar `k`:
    1. `q_spot[s] == -q_perp[s] == pair_qty[s] >= 0` on exact common lot-step lattice.
    2. `spot_cash_usd >= -1e-9` (no imaginary Spot margin borrowing).
    3. Intra-bar `mark_high` liquidation checked strictly against `futures_equity_usd`.
    4. Exact 4-term PnL telescoping identity (`< 1e-9` USD):
       `delta(spot_cash + spot_holdings + futures_equity) == price_pnl + funding_pnl - fees - slippage`.
    """
    if execution_lag_bars < 0:
        raise ValueError("execution_lag_bars must be >= 0")

    ctx = context if context is not None else build_spot_perp_context(panel, venue)
    pair_tradable = ctx.pair_tradable
    spot_tradable = panel.is_spot_tradable_bar()
    perp_tradable = panel.perp.is_tradable_bar()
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

    # Pre-cache per-symbol joint lot filters & MMR
    sym_steps = np.zeros(s_len, dtype=np.float64)
    sym_min_not = np.zeros(s_len, dtype=np.float64)
    sym_mmr = np.zeros(s_len, dtype=np.float64)
    for s_i, sym in enumerate(panel.symbols):
        st, mn, mmr = _pair_filter_params(panel, venue, sym)
        sym_steps[s_i] = st
        sym_min_not[s_i] = mn
        sym_mmr[s_i] = mmr

    # Output arrays
    out_open_ts = np.empty(n_steps, dtype=np.int64)
    out_dec_ts = np.empty(n_steps, dtype=np.int64)
    out_equity = np.empty(n_steps, dtype=np.float64)
    out_spot_cash = np.empty(n_steps, dtype=np.float64)
    out_fut_eq = np.empty(n_steps, dtype=np.float64)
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

    pair_qty = np.zeros(s_len, dtype=np.float64)
    last_spot_close = np.full(s_len, np.nan, dtype=np.float64)
    last_perp_close = np.full(s_len, np.nan, dtype=np.float64)
    last_mark_close = np.full(s_len, np.nan, dtype=np.float64)

    for b in range(start_bar):
        sm = spot_tradable[b]
        pm = perp_tradable[b]
        last_spot_close[sm] = panel.spot_close[b, sm]
        last_perp_close[pm] = panel.perp.close[b, pm]
        mm = pm & np.isfinite(panel.perp.mark_close[b])
        last_mark_close[mm] = panel.perp.mark_close[b, mm]

    spot_cash = float(venue.initial_capital_usd)
    futures_eq = 0.0
    prev_total_equity = float(venue.initial_capital_usd)

    rebalance_count = 0
    orders_executed = 0
    skipped_deadband = 0
    skipped_min_notional = 0
    reduce_only_small = 0
    internal_transfers = 0
    margin_trims = 0
    cash_parked_bars = 0
    total_spot_fee = 0.0
    total_perp_fee = 0.0
    total_spot_slip = 0.0
    total_perp_slip = 0.0
    min_fut_margin_buf = float("inf")
    max_abs_unit_delta_pct = 0.0
    delist_events: list[DelistEvent] = []
    liquidation_events: list[LiquidationEvent] = []

    spot_f_rate = friction.spot.fee_rate
    spot_s_rate = friction.spot.slippage_rate
    perp_f_rate = friction.perp.fee_rate
    perp_s_rate = friction.perp.slippage_rate
    target_margin_ratio = venue.target_futures_margin_ratio
    rebal_floor_ratio = venue.margin_rebal_floor_ratio

    def _exec_pair_delta(
        s_idx: int,
        dq: float,
        s_px: float,
        p_px: float,
    ) -> tuple[float, float, float, float, float]:
        """Execute matched `+dq` Spot and `-dq` Perp at `(s_px, p_px)`; returns `(turn, s_fee, p_fee, s_slip, p_slip)`."""
        nonlocal spot_cash, futures_eq, orders_executed
        abs_dq = abs(dq)
        s_not = abs_dq * s_px
        p_not = abs_dq * p_px

        s_slip = s_not * spot_s_rate
        s_exec = s_px * (1.0 + math.copysign(spot_s_rate, dq))
        s_fee = abs_dq * max(0.0, s_exec) * spot_f_rate

        p_slip = p_not * perp_s_rate
        # Perp trade direction is -dq
        p_exec = p_px * (1.0 + math.copysign(perp_s_rate, -dq))
        p_fee = abs_dq * max(0.0, p_exec) * perp_f_rate

        spot_cash -= dq * s_px + s_slip + s_fee
        futures_eq -= p_slip + p_fee
        pair_qty[s_idx] = max(0.0, pair_qty[s_idx] + dq)
        orders_executed += 2  # 1 Spot order + 1 Perp order
        return (s_not + p_not, s_fee, p_fee, s_slip, p_slip)

    for step_idx, k in enumerate(range(start_bar, end_bar + 1)):
        t_open = int(panel.open_ts_ms[k])
        t_dec = int(panel.decision_ts_ms[k])
        out_open_ts[step_idx] = t_open
        out_dec_ts[step_idx] = t_dec

        bar_price_pnl = 0.0
        bar_spot_fee = 0.0
        bar_perp_fee = 0.0
        bar_spot_slip = 0.0
        bar_perp_slip = 0.0
        bar_turnover = 0.0

        # 1. Carry-over gap PnL & forced delisting settlement if either Spot or Perp halts
        for s in np.flatnonzero(pair_qty > 0.0):
            q = float(pair_qty[s])
            if not bool(pair_tradable[k, s]):
                s_settle = (
                    float(panel.spot_open[k, s])
                    if bool(spot_tradable[k, s])
                    else float(last_spot_close[s])
                )
                p_settle = (
                    float(panel.perp.open[k, s])
                    if bool(perp_tradable[k, s])
                    else (
                        float(last_mark_close[s])
                        if np.isfinite(last_mark_close[s])
                        else float(last_perp_close[s])
                    )
                )
                s_gap = q * (s_settle - float(last_spot_close[s])) if np.isfinite(last_spot_close[s]) else 0.0
                p_gap = -q * (p_settle - float(last_perp_close[s])) if np.isfinite(last_perp_close[s]) else 0.0
                bar_price_pnl += s_gap + p_gap
                futures_eq += p_gap

                mult = venue.delist_settlement_slippage_mult
                s_not = q * s_settle
                p_not = q * p_settle
                s_slip = s_not * (spot_s_rate * mult)
                s_fee = q * max(0.0, s_settle * (1.0 - spot_s_rate * mult)) * spot_f_rate
                p_slip = p_not * (perp_s_rate * mult)
                p_fee = q * max(0.0, p_settle * (1.0 + perp_s_rate * mult)) * perp_f_rate

                spot_cash += q * s_settle - s_slip - s_fee
                futures_eq -= p_slip + p_fee
                pair_qty[s] = 0.0
                bar_turnover += s_not + p_not
                bar_spot_fee += s_fee
                bar_perp_fee += p_fee
                bar_spot_slip += s_slip
                bar_perp_slip += p_slip
                orders_executed += 2
                delist_events.append(
                    DelistEvent(
                        bar_idx=k,
                        open_ts_ms=t_open,
                        symbol=panel.symbols[int(s)],
                        settled_qty=q,
                        settlement_price=p_settle,
                        notional_usd=p_not,
                        fee_usd=s_fee + p_fee,
                        slippage_usd=s_slip + p_slip,
                    )
                )
            else:
                s_o = float(panel.spot_open[k, s])
                p_o = float(panel.perp.open[k, s])
                s_gap = q * (s_o - float(last_spot_close[s])) if np.isfinite(last_spot_close[s]) else 0.0
                p_gap = -q * (p_o - float(last_perp_close[s])) if np.isfinite(last_perp_close[s]) else 0.0
                bar_price_pnl += s_gap + p_gap
                futures_eq += p_gap

        spot_holdings_open = float(
            sum(
                float(pair_qty[s]) * float(panel.spot_open[k, s])
                for s in np.flatnonzero(pair_qty > 0.0)
            )
        )
        equity_at_open = spot_cash + spot_holdings_open + futures_eq

        # 2. Scheduled strategy rebalance at bar k open (signal strictly from sig_bar < k)
        sig_bar = k - 1 - execution_lag_bars
        if sig_bar >= 0 and equity_at_open > 0.0:
            sig_dec_ts = int(panel.decision_ts_ms[sig_bar])
            offset_ms = sig_dec_ts - eval_start_ms
            if offset_ms >= 0 and (offset_ms % rebal_period_ms == 0):
                rebalance_count += 1
                max_deploy = venue.max_pair_notional_fraction * equity_at_open
                target_notionals = strategy.compute_target_pair_notionals(
                    ctx,
                    sig_bar,
                    pair_qty,
                    max_deploy,
                )

                # Phase 2a: Full exits & reductions first to free Spot cash and Futures margin
                for s in range(s_len):
                    q_cur = float(pair_qty[s])
                    tgt_usd = max(0.0, float(target_notionals[s]))
                    if q_cur <= 0.0 or not bool(pair_tradable[k, s]):
                        continue
                    s_px = float(panel.spot_open[k, s])
                    p_px = float(panel.perp.open[k, s])
                    cur_usd = q_cur * s_px
                    step = float(sym_steps[s])
                    eff_min = float(sym_min_not[s])

                    if tgt_usd <= 0.0:
                        if min(q_cur * s_px, q_cur * p_px) < eff_min:
                            if venue.reduce_only_exempts_min_notional:
                                reduce_only_small += 1
                            else:
                                skipped_min_notional += 1
                                continue
                        t_u, sf_u, pf_u, ss_u, ps_u = _exec_pair_delta(s, -q_cur, s_px, p_px)
                        bar_turnover += t_u
                        bar_spot_fee += sf_u
                        bar_perp_fee += pf_u
                        bar_spot_slip += ss_u
                        bar_perp_slip += ps_u
                    elif tgt_usd < cur_usd:
                        eff_db = max(venue.rebalance_deadband_usd, eff_min)
                        if (cur_usd - tgt_usd) < eff_db - 1e-12:
                            skipped_deadband += 1
                            continue
                        dq_mag = _quantize_floor_step((cur_usd - tgt_usd) / s_px, step)
                        if dq_mag <= 0.0 or (dq_mag * min(s_px, p_px)) < eff_db - 1e-12:
                            skipped_deadband += 1
                            continue
                        dq_mag = min(dq_mag, q_cur)
                        t_u, sf_u, pf_u, ss_u, ps_u = _exec_pair_delta(s, -dq_mag, s_px, p_px)
                        bar_turnover += t_u
                        bar_spot_fee += sf_u
                        bar_perp_fee += pf_u
                        bar_spot_slip += ss_u
                        bar_perp_slip += ps_u

                # Sweep surplus Futures USDT back to Spot cash before new entries
                cur_short_not = float(
                    sum(float(pair_qty[s]) * float(panel.perp.open[k, s]) for s in np.flatnonzero(pair_qty > 0.0))
                )
                req_fut = cur_short_not * target_margin_ratio
                if futures_eq > req_fut + 1e-9:
                    sweep = futures_eq - req_fut
                    futures_eq -= sweep
                    spot_cash += sweep
                    internal_transfers += 1

                # Phase 2b: New entries & upsizes respecting exact Spot cash + Futures margin budget
                entry_candidates = [
                    (float(target_notionals[s]), s)
                    for s in range(s_len)
                    if float(target_notionals[s]) > 0.0 and bool(pair_tradable[k, s])
                ]
                entry_candidates.sort(key=lambda item: (-item[0], panel.symbols[item[1]]))

                for tgt_usd, s in entry_candidates:
                    q_cur = float(pair_qty[s])
                    s_px = float(panel.spot_open[k, s])
                    p_px = float(panel.perp.open[k, s])
                    cur_usd = q_cur * s_px
                    if tgt_usd <= cur_usd:
                        continue
                    step = float(sym_steps[s])
                    eff_min = float(sym_min_not[s])
                    eff_db = max(venue.rebalance_deadband_usd, eff_min) if q_cur > 0.0 else eff_min
                    delta_usd = tgt_usd - cur_usd
                    if delta_usd < eff_db - 1e-12:
                        if q_cur > 0.0:
                            skipped_deadband += 1
                        else:
                            skipped_min_notional += 1
                        continue

                    # Cap buy size by available free cash across Spot+Futures after reserving target Futures margin
                    cur_short_not = float(
                        sum(
                            float(pair_qty[j]) * float(panel.perp.open[k, j])
                            for j in np.flatnonzero(pair_qty > 0.0)
                        )
                    )
                    free_cash_pool = spot_cash + max(0.0, futures_eq - cur_short_not * target_margin_ratio)
                    # Total cash needed per +1 unit: Spot px + target Futures margin + Spot/Perp friction
                    unit_spot_cost = s_px * (1.0 + spot_s_rate + (1.0 + spot_s_rate) * spot_f_rate)
                    unit_perp_cost = p_px * (
                        target_margin_ratio + perp_s_rate + (1.0 - perp_s_rate) * perp_f_rate
                    )
                    unit_total_cash = unit_spot_cost + unit_perp_cost
                    if unit_total_cash <= 0.0 or free_cash_pool <= 0.0:
                        skipped_min_notional += 1
                        continue

                    max_affordable_dq = free_cash_pool / unit_total_cash
                    desired_dq = min(delta_usd / s_px, max_affordable_dq)
                    dq = _quantize_floor_step(desired_dq, step)
                    if dq <= 0.0 or (dq * min(s_px, p_px)) < eff_db - 1e-12:
                        if q_cur > 0.0:
                            skipped_deadband += 1
                        else:
                            skipped_min_notional += 1
                        continue

                    # Ensure Spot wallet alone has enough cash for the Spot leg buy (pull surplus from Futures)
                    needed_spot_cash = dq * unit_spot_cost
                    if spot_cash < needed_spot_cash:
                        shortfall = needed_spot_cash - spot_cash
                        avail_fut_xfer = max(0.0, futures_eq - cur_short_not * target_margin_ratio)
                        xfer = min(shortfall, avail_fut_xfer)
                        if xfer > 0.0:
                            futures_eq -= xfer
                            spot_cash += xfer
                            internal_transfers += 1
                    if spot_cash < needed_spot_cash - 1e-9:
                        dq = _quantize_floor_step(max(0.0, spot_cash / unit_spot_cost), step)
                        if dq <= 0.0 or (dq * min(s_px, p_px)) < eff_db - 1e-12:
                            skipped_min_notional += 1
                            continue

                    t_u, sf_u, pf_u, ss_u, ps_u = _exec_pair_delta(s, dq, s_px, p_px)
                    bar_turnover += t_u
                    bar_spot_fee += sf_u
                    bar_perp_fee += pf_u
                    bar_spot_slip += ss_u
                    bar_perp_slip += ps_u

        # 3. Every-4h Segregated Futures Margin Defense (Internal Cash Transfer + Symmetric Pair Trim)
        active_indices = np.flatnonzero(pair_qty > 0.0)
        short_not_open = float(sum(float(pair_qty[s]) * float(panel.perp.open[k, s]) for s in active_indices))

        if short_not_open <= 0.0:
            if abs(futures_eq) > 1e-9 and futures_eq > 0.0:
                spot_cash += futures_eq
                futures_eq = 0.0
                internal_transfers += 1
        else:
            target_fut_eq = short_not_open * target_margin_ratio
            if futures_eq < target_fut_eq - 1e-9 and spot_cash > 1e-9:
                xfer = min(spot_cash, target_fut_eq - futures_eq)
                spot_cash -= xfer
                futures_eq += xfer
                internal_transfers += 1
            elif futures_eq > target_fut_eq * 1.25:
                xfer = futures_eq - target_fut_eq
                futures_eq -= xfer
                spot_cash += xfer
                internal_transfers += 1

            # If still below margin_rebal_floor_ratio after transferring idle Spot cash -> symmetric pair trim
            if short_not_open > 0.0 and (futures_eq / short_not_open) < rebal_floor_ratio:
                # Trim largest open pairs until futures_eq / remaining_short_not >= target_margin_ratio
                open_by_size = sorted(
                    [int(s) for s in active_indices if bool(pair_tradable[k, s])],
                    key=lambda idx: (-float(pair_qty[idx]) * float(panel.perp.open[k, idx]), panel.symbols[idx]),
                )
                for s in open_by_size:
                    short_not_open = float(
                        sum(
                            float(pair_qty[j]) * float(panel.perp.open[k, j])
                            for j in np.flatnonzero(pair_qty > 0.0)
                        )
                    )
                    if short_not_open <= 0.0 or (futures_eq / short_not_open) >= target_margin_ratio:
                        break
                    q_cur = float(pair_qty[s])
                    if q_cur <= 0.0:
                        continue
                    s_px = float(panel.spot_open[k, s])
                    p_px = float(panel.perp.open[k, s])
                    step = float(sym_steps[s])
                    # Selling dq Spot frees ~dq*s_px to Futures while reducing short notional by dq*p_px
                    deficit = target_margin_ratio * short_not_open - futures_eq
                    denom = s_px * (1.0 - spot_s_rate - spot_f_rate) + target_margin_ratio * p_px
                    if denom <= 0.0:
                        continue
                    req_dq = _quantize_ceil_step(deficit / denom, step)
                    trim_dq = min(q_cur, max(step, req_dq))
                    if trim_dq <= 0.0:
                        continue
                    t_u, sf_u, pf_u, ss_u, ps_u = _exec_pair_delta(s, -trim_dq, s_px, p_px)
                    bar_turnover += t_u
                    bar_spot_fee += sf_u
                    bar_perp_fee += pf_u
                    bar_spot_slip += ss_u
                    bar_perp_slip += ps_u
                    margin_trims += 1

                    # Immediately transfer newly freed Spot cash into Futures wallet
                    new_short_not = float(
                        sum(
                            float(pair_qty[j]) * float(panel.perp.open[k, j])
                            for j in np.flatnonzero(pair_qty > 0.0)
                        )
                    )
                    if new_short_not > 0.0 and spot_cash > 0.0:
                        need = max(0.0, new_short_not * target_margin_ratio - futures_eq)
                        xfer = min(spot_cash, need)
                        if xfer > 0.0:
                            spot_cash -= xfer
                            futures_eq += xfer
                            internal_transfers += 1

        # 4. Segregated Intra-Bar Futures Liquidation Audit (Worst-Case mark_high on Short Perp)
        active_after = np.flatnonzero(pair_qty > 0.0)
        if active_after.size > 0:
            worst_perp_pnl = 0.0
            maint_margin = 0.0
            gross_perp_worst = 0.0
            for s in active_after:
                q = float(pair_qty[s])
                p_o = float(panel.perp.open[k, s])
                m_hi = float(panel.perp.mark_high[k, s])
                if not math.isfinite(m_hi) or m_hi <= 0.0:
                    m_hi = p_o
                worst_perp_pnl += -q * (m_hi - p_o)
                not_w = q * m_hi
                gross_perp_worst += not_w
                maint_margin += not_w * float(sym_mmr[s])
            worst_fut_eq = futures_eq + worst_perp_pnl
            buf_ratio = (worst_fut_eq / maint_margin) if maint_margin > 0.0 else float("inf")
            if buf_ratio < min_fut_margin_buf:
                min_fut_margin_buf = buf_ratio
            if gross_perp_worst > 0.0 and worst_fut_eq <= maint_margin:
                liquidation_events.append(
                    LiquidationEvent(
                        bar_idx=k,
                        open_ts_ms=t_open,
                        worst_equity_usd=worst_fut_eq,
                        maint_margin_usd=maint_margin,
                        gross_notional_usd=gross_perp_worst,
                    )
                )
        else:
            cash_parked_bars += 1

        # 5. Intra-bar Spot+Perp Basis Price PnL & Half-Open Perp Funding Accrual (T_k, T_{k+1}]
        bar_funding_pnl = 0.0
        long_notional = 0.0
        short_notional = 0.0
        n_active = int(active_after.size)

        for s in active_after:
            q = float(pair_qty[s])
            s_o = float(panel.spot_open[k, s])
            s_c = float(panel.spot_close[k, s])
            p_o = float(panel.perp.open[k, s])
            p_c = float(panel.perp.close[k, s])
            s_intra = q * (s_c - s_o)
            p_intra = -q * (p_c - p_o)
            bar_price_pnl += s_intra + p_intra
            futures_eq += p_intra

            if not ablate_funding_pnl:
                # Short Perp (q_perp = -q) RECEIVES +q * mark * rate when funding_rate > 0
                f_pnl = q * float(panel.perp.funding_mark_rate_sum[k, s])
                bar_funding_pnl += f_pnl
                futures_eq += f_pnl

            long_notional += q * s_c
            short_notional += q * p_c

        if venue.idle_cash_apr > 0.0 and spot_cash > 0.0:
            cash_yield = spot_cash * (venue.idle_cash_apr / BARS_PER_YEAR_4H)
            spot_cash += cash_yield
            bar_funding_pnl += cash_yield

        bar_fee = bar_spot_fee + bar_perp_fee
        bar_slip = bar_spot_slip + bar_perp_slip
        bar_net_pnl = bar_price_pnl + bar_funding_pnl - bar_fee - bar_slip

        total_spot_fee += bar_spot_fee
        total_perp_fee += bar_perp_fee
        total_spot_slip += bar_spot_slip
        total_perp_slip += bar_perp_slip

        total_equity_end = spot_cash + long_notional + futures_eq
        # Strict two-wallet balance-sheet telescoping & 4-term accounting assertions
        assert abs(bar_net_pnl - (bar_price_pnl + bar_funding_pnl - bar_fee - bar_slip)) < 1e-10
        assert abs((total_equity_end - prev_total_equity) - bar_net_pnl) < 1e-9, (
            f"Two-wallet accounting mismatch at bar {k}: "
            f"dEq={total_equity_end - prev_total_equity:.12f} vs net_pnl={bar_net_pnl:.12f}"
        )
        assert spot_cash >= -1e-7, f"Negative Spot cash detected at bar {k}: {spot_cash:.6f}"
        prev_total_equity = total_equity_end

        # Exact unit delta is strictly 0.0 (q_spot == -q_perp); report USD basis gap in net_exposure_pct
        out_equity[step_idx] = total_equity_end
        out_spot_cash[step_idx] = spot_cash
        out_fut_eq[step_idx] = futures_eq
        out_price_pnl[step_idx] = bar_price_pnl
        out_funding_pnl[step_idx] = bar_funding_pnl
        out_fee_cost[step_idx] = bar_fee
        out_slip_cost[step_idx] = bar_slip
        out_net_pnl[step_idx] = bar_net_pnl
        out_turnover[step_idx] = bar_turnover
        out_long_usd[step_idx] = long_notional
        out_short_usd[step_idx] = short_notional
        out_gross_x[step_idx] = (
            (long_notional + short_notional) / total_equity_end if total_equity_end > 0.0 else 0.0
        )
        out_net_pct[step_idx] = (
            (long_notional - short_notional) / total_equity_end if total_equity_end > 0.0 else 0.0
        )
        out_n_long[step_idx] = n_active
        out_n_short[step_idx] = n_active

        # Update causal last closes at end of bar k
        sm_k = spot_tradable[k]
        pm_k = perp_tradable[k]
        last_spot_close[sm_k] = panel.spot_close[k, sm_k]
        last_perp_close[pm_k] = panel.perp.close[k, pm_k]
        mm_k = pm_k & np.isfinite(panel.perp.mark_close[k])
        last_mark_close[mm_k] = panel.perp.mark_close[k, mm_k]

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
        min_margin_buffer_ratio=min_fut_margin_buf,
        delist_events=delist_events,
        liquidation_events=liquidation_events,
        last_positions_qty=pair_qty.copy(),
    )
    return SpotPerpSimulationResult(
        sim=sim_res,
        spot_cash_usd=out_spot_cash,
        futures_equity_usd=out_fut_eq,
        spot_fee_usd=total_spot_fee,
        perp_fee_usd=total_perp_fee,
        spot_slippage_usd=total_spot_slip,
        perp_slippage_usd=total_perp_slip,
        cash_parked_bars=cash_parked_bars,
        total_bars=n_steps,
        internal_transfer_count=internal_transfers,
        margin_trim_count=margin_trims,
        min_futures_margin_buffer_ratio=min_fut_margin_buf,
        max_abs_unit_delta_pct=max_abs_unit_delta_pct,
    )
