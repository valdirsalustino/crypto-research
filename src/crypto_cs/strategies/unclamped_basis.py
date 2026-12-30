"""Unclamped 4h perpetual-vs-spot premium index carry strategy."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from crypto_cs.strategies.base import StrategyContext

BARS_PER_DAY_4H = 6


@dataclass(frozen=True, slots=True)
class UnclampedBasisCarryStrategy:
    """Rank by negative trailing K-day mean continuous 4h perpetual-spot premium index.

    Resolves cross-sectional carry across all 30 coins even inside Binance's [-4 bps, +6 bps]
    funding-rate deadzone clamp (where settled 8h fundingRate is flattened to +0.01%).
    """

    strategy_id: str = "w3_unclamped_basis_7d_168h"
    lookback_days: int = 7
    rebalance_hours: int = 168
    vol_lookback_days: int = 14

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        win = self.lookback_days * BARS_PER_DAY_4H
        if sig_bar < win - 1:
            return {}
        lo = sig_bar - win + 1
        hi = sig_bar + 1
        min_obs = max(6, win - 3)
        prem = ctx.panel.premium_close

        scores: dict[int, float] = {}
        for s in universe:
            sl = prem[lo:hi, s]
            fin = np.isfinite(sl)
            if int(np.sum(fin)) < min_obs:
                continue
            mean_basis = float(sl[fin].mean())
            if math.isfinite(mean_basis):
                # Negative sign: perp discount / low basis -> LONG; rich crowded premium -> SHORT
                scores[s] = -mean_basis
        return scores
