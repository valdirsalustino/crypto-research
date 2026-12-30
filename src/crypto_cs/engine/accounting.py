"""Exact perpetual futures PnL decomposition, forced delisting settlement, and margin check."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from crypto_cs.config import FrictionProfile, VenueConfig
from crypto_cs.data.portal import ExchangeFilter


@dataclass(frozen=True, slots=True)
class DelistEvent:
    bar_idx: int
    open_ts_ms: int
    symbol: str
    settled_qty: float
    settlement_price: float
    notional_usd: float
    fee_usd: float
    slippage_usd: float


@dataclass(frozen=True, slots=True)
class LiquidationEvent:
    bar_idx: int
    open_ts_ms: int
    worst_equity_usd: float
    maint_margin_usd: float
    gross_notional_usd: float


def compute_execution_costs(
    delta_qty: np.ndarray,
    open_prices: np.ndarray,
    friction: FrictionProfile,
) -> tuple[float, float, float]:
    """Return `(turnover_usd, fee_cost_usd, slippage_cost_usd)` for trade vector `delta_qty`.

    Slippage is charged on `|delta_q| * P_open * s`.
    Fee is charged on actual slipped notional `|delta_q| * P_open * (1 + sign(delta_q) * s) * f`.
    """
    nonzero = delta_qty != 0.0
    if not np.any(nonzero):
        return (0.0, 0.0, 0.0)

    dq = delta_qty[nonzero]
    px = open_prices[nonzero]
    s_rate = friction.slippage_rate
    f_rate = friction.fee_rate

    abs_notional = np.abs(dq) * px
    turnover_usd = float(abs_notional.sum())
    slippage_cost_usd = float((abs_notional * s_rate).sum())
    exec_prices = px * (1.0 + np.sign(dq) * s_rate)
    fee_cost_usd = float((np.abs(dq) * exec_prices * f_rate).sum())
    return (turnover_usd, fee_cost_usd, slippage_cost_usd)


def check_intraday_cross_margin_liquidation(
    *,
    bar_idx: int,
    open_ts_ms: int,
    qty: np.ndarray,
    open_prices: np.ndarray,
    mark_low: np.ndarray,
    mark_high: np.ndarray,
    equity_after_trades: float,
    symbols: tuple[str, ...],
    venue: VenueConfig,
    exchange_filters: dict[str, ExchangeFilter] | None = None,
) -> tuple[LiquidationEvent | None, float]:
    """Conservative simultaneous worst-case intra-bar Mark Price liquidation check.

    Longs are stressed to `mark_low`; Shorts are stressed simultaneously to `mark_high`.
    Returns `(LiquidationEvent | None, min_margin_buffer_ratio)`.
    """
    nonzero = qty != 0.0
    if not np.any(nonzero):
        return (None, float("inf"))

    filters = exchange_filters or {}
    worst_pnl = 0.0
    maint_margin = 0.0
    gross_notional = 0.0

    for s in np.flatnonzero(nonzero):
        q = float(qty[s])
        o_px = float(open_prices[s])
        worst_px = float(mark_low[s]) if q > 0.0 else float(mark_high[s])
        if not np.isfinite(worst_px) or worst_px <= 0.0:
            worst_px = o_px
        worst_pnl += q * (worst_px - o_px)
        notional = abs(q) * worst_px
        gross_notional += notional
        ef = filters.get(symbols[int(s)])
        mmr = max(venue.maint_margin_rate_floor, ef.tier1_maint_margin_rate if ef else 0.0)
        maint_margin += notional * mmr

    worst_equity = equity_after_trades + worst_pnl
    buffer_ratio = (worst_equity / maint_margin) if maint_margin > 0.0 else float("inf")
    if gross_notional > 0.0 and worst_equity <= maint_margin:
        return (
            LiquidationEvent(
                bar_idx=bar_idx,
                open_ts_ms=open_ts_ms,
                worst_equity_usd=worst_equity,
                maint_margin_usd=maint_margin,
                gross_notional_usd=gross_notional,
            ),
            buffer_ratio,
        )
    return (None, buffer_ratio)
