"""Cross-sectional 24h short-term reversal strategy (strict fee-stress test)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from crypto_cs.strategies.base import StrategyContext

BARS_PER_DAY_4H = 6


@dataclass(frozen=True, slots=True)
class ShortTermReversalStrategy:
    """Rank by `-ln(close[t] / close[t - 24h]) / vol_14d[t]`; SHORT 24h winners, LONG oversold."""

    strategy_id: str
    lookback_days: int = 1
    rebalance_hours: int = 24
    vol_lookback_days: int = 14

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        lag_bars = self.lookback_days * BARS_PER_DAY_4H
        if sig_bar < lag_bars:
            return {}
        close = ctx.panel.close
        vol = ctx.vol_14d
        scores: dict[int, float] = {}
        for s in universe:
            p_now = float(close[sig_bar, s])
            p_prev = float(close[sig_bar - lag_bars, s])
            v = float(vol[sig_bar, s])
            if np.isfinite(p_now) and np.isfinite(p_prev) and p_now > 0.0 and p_prev > 0.0 and np.isfinite(v) and v > 0.0:
                # Negative sign: oversold losers -> higher score -> LONG; winners -> SHORT
                scores[s] = -math.log(p_now / p_prev) / v
        return scores
