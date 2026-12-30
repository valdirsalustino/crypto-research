"""Zero-fitted multi-horizon cross-sectional volatility-adjusted momentum strategy."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import rankdata

from crypto_cs.strategies.base import StrategyContext
from crypto_cs.strategies.vol_adj_momentum import VolAdjMomentumStrategy


@dataclass(frozen=True, slots=True)
class MultiHorizonMomentumStrategy:
    """Equal-weight cross-sectional percentile-rank composite across multiple return horizons."""

    strategy_id: str = "w2_mhmom_14_28d_168h_buf14_vt14"
    lookback_days_list: tuple[int, ...] = (14, 28)
    rebalance_hours: int = 168
    vol_lookback_days: int = 14

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        if not self.lookback_days_list:
            return {}
        per_horizon: list[dict[int, float]] = []
        for lb in self.lookback_days_list:
            leg = VolAdjMomentumStrategy(
                strategy_id=f"{self.strategy_id}_{lb}d",
                lookback_days=lb,
                rebalance_hours=self.rebalance_hours,
                vol_lookback_days=self.vol_lookback_days,
            )
            per_horizon.append(leg.score_universe(ctx, sig_bar, universe))

        common = [s for s in universe if all(s in h for h in per_horizon)]
        if len(common) < 2:
            return {}

        n = float(len(common))
        rank_sum = np.zeros(len(common), dtype=np.float64)
        for h_scores in per_horizon:
            arr = np.array([h_scores[s] for s in common], dtype=np.float64)
            rank_sum += (rankdata(arr, method="average") - 0.5) / n
        rank_avg = rank_sum / float(len(per_horizon))
        return {s: float(rank_avg[i]) for i, s in enumerate(common)}
