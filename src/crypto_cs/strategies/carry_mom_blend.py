"""Zero-fitted-weight 50/50 cross-sectional rank blend of funding carry + vol-adjusted momentum."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import rankdata

from crypto_cs.strategies.base import StrategyContext
from crypto_cs.strategies.funding_carry import FundingCarryStrategy
from crypto_cs.strategies.vol_adj_momentum import VolAdjMomentumStrategy


@dataclass(frozen=True, slots=True)
class CarryMomentumBlendStrategy:
    """Fixed 50/50 percentile-rank average of funding carry and vol-adjusted momentum."""

    strategy_id: str = "cs_carry_mom_blend_72h"
    carry_lookback_days: int = 3
    momentum_lookback_days: int = 7
    rebalance_hours: int = 72
    vol_lookback_days: int = 14
    carry_weight: float = 0.5
    momentum_weight: float = 0.5

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        carry_leg = FundingCarryStrategy(
            strategy_id=f"{self.strategy_id}_carry",
            lookback_days=self.carry_lookback_days,
            rebalance_hours=self.rebalance_hours,
            vol_lookback_days=self.vol_lookback_days,
        )
        mom_leg = VolAdjMomentumStrategy(
            strategy_id=f"{self.strategy_id}_mom",
            lookback_days=self.momentum_lookback_days,
            rebalance_hours=self.rebalance_hours,
            vol_lookback_days=self.vol_lookback_days,
        )
        c_scores = carry_leg.score_universe(ctx, sig_bar, universe)
        m_scores = mom_leg.score_universe(ctx, sig_bar, universe)

        common = [s for s in universe if s in c_scores and s in m_scores]
        if len(common) < 2:
            return {}

        c_arr = np.array([c_scores[s] for s in common], dtype=np.float64)
        m_arr = np.array([m_scores[s] for s in common], dtype=np.float64)

        # Cross-sectional percentile ranks in [0, 1] (higher = stronger LONG signal)
        n = float(len(common))
        c_rank = (rankdata(c_arr, method="average") - 0.5) / n
        m_rank = (rankdata(m_arr, method="average") - 0.5) / n

        blended = self.carry_weight * c_rank + self.momentum_weight * m_rank
        return {s: float(blended[i]) for i, s in enumerate(common)}
