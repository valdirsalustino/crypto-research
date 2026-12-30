"""$10 deadband, $10 min notional, reduceOnly exit exemption, and optional exchange lot-step engine."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from crypto_cs.config import VenueConfig
from crypto_cs.data.portal import ExchangeFilter


@dataclass(slots=True)
class RebalanceDecision:
    new_qty: np.ndarray
    delta_qty: np.ndarray
    traded_notional_usd: float
    orders_executed: int
    skipped_deadband_count: int
    skipped_min_notional_count: int
    reduce_only_small_exits: int


def _quantize_toward_zero(qty: float, step: float) -> float:
    if step <= 0.0:
        return qty
    return math.trunc(qty / step) * step


def compute_rebalance_orders(
    *,
    current_qty: np.ndarray,
    target_notional: np.ndarray,
    exec_open_prices: np.ndarray,
    tradable_at_exec: np.ndarray,
    symbols: tuple[str, ...],
    venue: VenueConfig,
    exchange_filters: dict[str, ExchangeFilter] | None = None,
) -> RebalanceDecision:
    """Apply $10 min order, $10 rebalance deadband, and reduceOnly full-exit exemption.

    Rules per symbol `s`:
    - Full Exit (`target == 0`, `current_qty != 0`): Always closes (`reduceOnly=True` exempts min notional)
      when `venue.reduce_only_exempts_min_notional` is True, preventing zombie sub-$10 positions.
    - New Entry (`current_qty == 0`, `target != 0`): Requires `|target| >= effective_min_notional`.
    - Active Adjustment (same sign): Skips trade (`delta_qty = 0`) if `|target - current| < deadband`.
    - Sign Flip (`current * target < 0`): Closes existing leg and opens new leg if `|target| >= eff_min`.
    """
    n = current_qty.shape[0]
    new_qty = current_qty.copy()
    delta_qty = np.zeros(n, dtype=np.float64)

    traded_notional = 0.0
    orders_exec = 0
    skipped_deadband = 0
    skipped_min_notional = 0
    reduce_only_small = 0
    filters = exchange_filters or {}

    for s in range(n):
        q_cur = float(current_qty[s])
        tgt_usd = float(target_notional[s])

        if q_cur == 0.0 and tgt_usd == 0.0:
            continue
        if not bool(tradable_at_exec[s]):
            # Non-tradable bars cannot be entered or traded; open positions are settled by accounting
            continue

        px = float(exec_open_prices[s])
        if not math.isfinite(px) or px <= 0.0:
            continue

        cur_usd = q_cur * px
        sym = symbols[s]
        ef = filters.get(sym)
        step = ef.qty_step_size if (venue.enforce_exchange_lot_filters and ef is not None) else 0.0
        eff_min_notional = (
            max(venue.min_order_notional_usd, ef.exchange_min_notional_usd)
            if (venue.enforce_exchange_lot_filters and ef is not None)
            else venue.min_order_notional_usd
        )

        # Case 1: Full Exit (target == 0)
        if tgt_usd == 0.0:
            if abs(cur_usd) < eff_min_notional:
                if venue.reduce_only_exempts_min_notional:
                    reduce_only_small += 1
                else:
                    skipped_min_notional += 1
                    continue
            dq = -q_cur
            new_qty[s] = 0.0
            delta_qty[s] = dq
            traded_notional += abs(dq) * px
            orders_exec += 1
            continue

        # Case 2: New Entry (q_cur == 0)
        if q_cur == 0.0:
            if abs(tgt_usd) < eff_min_notional - 1e-12:
                skipped_min_notional += 1
                continue
            q_des = _quantize_toward_zero(tgt_usd / px, step)
            if abs(q_des * px) < eff_min_notional - 1e-12 or q_des == 0.0:
                skipped_min_notional += 1
                continue
            new_qty[s] = q_des
            delta_qty[s] = q_des
            traded_notional += abs(q_des) * px
            orders_exec += 1
            continue

        # Case 3a: Sign flip (Long <-> Short)
        if q_cur * tgt_usd < 0.0:
            if abs(tgt_usd) < eff_min_notional - 1e-12:
                # Close existing leg via reduceOnly, skip tiny reverse entry
                if abs(cur_usd) < eff_min_notional and venue.reduce_only_exempts_min_notional:
                    reduce_only_small += 1
                dq = -q_cur
                new_qty[s] = 0.0
                delta_qty[s] = dq
                traded_notional += abs(dq) * px
                orders_exec += 1
                skipped_min_notional += 1
                continue
            q_des = _quantize_toward_zero(tgt_usd / px, step)
            if abs(q_des * px) < eff_min_notional - 1e-12 or q_des == 0.0:
                dq = -q_cur
                new_qty[s] = 0.0
                delta_qty[s] = dq
                traded_notional += abs(dq) * px
                orders_exec += 1
                skipped_min_notional += 1
                continue
            dq = q_des - q_cur
            new_qty[s] = q_des
            delta_qty[s] = dq
            traded_notional += abs(dq) * px
            orders_exec += 1
            continue

        # Case 3b: Continuing leg (same sign) -> enforce $10 rebalance deadband
        delta_usd = tgt_usd - cur_usd
        eff_deadband = max(venue.rebalance_deadband_usd, eff_min_notional)
        if abs(delta_usd) < eff_deadband - 1e-12:
            skipped_deadband += 1
            continue

        dq = _quantize_toward_zero(delta_usd / px, step)
        if dq == 0.0 or abs(dq * px) < eff_deadband - 1e-12:
            skipped_deadband += 1
            continue
        q_des = q_cur + dq
        new_qty[s] = q_des
        delta_qty[s] = dq
        traded_notional += abs(dq) * px
        orders_exec += 1

    return RebalanceDecision(
        new_qty=new_qty,
        delta_qty=delta_qty,
        traded_notional_usd=traded_notional,
        orders_executed=orders_exec,
        skipped_deadband_count=skipped_deadband,
        skipped_min_notional_count=skipped_min_notional,
        reduce_only_small_exits=reduce_only_small,
    )
