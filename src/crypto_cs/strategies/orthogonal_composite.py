"""Zero-fitted equal-weight cross-sectional percentile-rank composite across orthogonal pillars."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import rankdata

from crypto_cs.strategies.base import CrossSectionalStrategy, StrategyContext


@dataclass(frozen=True, slots=True)
class OrthogonalRankCompositeStrategy:
    """Equal-weight (1/K) cross-sectional percentile-rank average across K orthogonal strategies."""

    strategy_id: str
    pillars: tuple[CrossSectionalStrategy, ...]
    rebalance_hours: int = 168
    vol_lookback_days: int = 14

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        if not self.pillars:
            return {}
        pillar_scores = [p.score_universe(ctx, sig_bar, universe) for p in self.pillars]
        common = [s for s in universe if all(s in ps for ps in pillar_scores)]
        if len(common) < 2:
            return {}

        n = float(len(common))
        rank_sum = np.zeros(len(common), dtype=np.float64)
        for ps in pillar_scores:
            arr = np.array([ps[s] for s in common], dtype=np.float64)
            rank_sum += (rankdata(arr, method="average") - 0.5) / n
        avg_rank = rank_sum / float(len(self.pillars))
        return {s: float(avg_rank[i]) for i, s in enumerate(common)}
