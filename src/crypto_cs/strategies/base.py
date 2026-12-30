"""Abstract protocol for strictly causal cross-sectional strategies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from crypto_cs.config import StrategySpec
from crypto_cs.data.portal import AlignedPanel


@dataclass(slots=True)
class StrategyContext:
    """Precomputed strictly causal arrays exposed to strategies (index `<= sig_bar` ONLY)."""

    panel: AlignedPanel
    tradable: np.ndarray  # bool[T, S]
    rolling_30d_vol: np.ndarray  # float64[T, S]
    eligible_universe: np.ndarray  # bool[T, S]
    vol_14d: np.ndarray  # float64[T, S]


class CrossSectionalStrategy(Protocol):
    """Pure causal cross-sectional ranker: higher score -> LONG, lower score -> SHORT."""

    strategy_id: str
    rebalance_hours: int
    vol_lookback_days: int

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]: ...


def build_strategy_from_spec(spec: StrategySpec) -> CrossSectionalStrategy:
    """Factory converting a frozen StrategySpec from TOML into a concrete strategy instance."""
    from crypto_cs.strategies.carry_mom_blend import CarryMomentumBlendStrategy
    from crypto_cs.strategies.funding_carry import FundingCarryStrategy
    from crypto_cs.strategies.idio_momentum import IdioMomentumStrategy
    from crypto_cs.strategies.multi_horizon_momentum import MultiHorizonMomentumStrategy
    from crypto_cs.strategies.orthogonal_composite import OrthogonalRankCompositeStrategy
    from crypto_cs.strategies.short_term_reversal import ShortTermReversalStrategy
    from crypto_cs.strategies.taker_flow import TakerFlowSurgeStrategy
    from crypto_cs.strategies.unclamped_basis import UnclampedBasisCarryStrategy
    from crypto_cs.strategies.vol_adj_momentum import VolAdjMomentumStrategy

    if spec.kind == "funding_carry":
        assert spec.lookback_days is not None
        return FundingCarryStrategy(
            strategy_id=spec.id,
            lookback_days=spec.lookback_days,
            rebalance_hours=spec.rebalance_hours,
            vol_lookback_days=spec.vol_lookback_days,
        )
    if spec.kind == "vol_adj_momentum":
        assert spec.lookback_days is not None
        return VolAdjMomentumStrategy(
            strategy_id=spec.id,
            lookback_days=spec.lookback_days,
            rebalance_hours=spec.rebalance_hours,
            vol_lookback_days=spec.vol_lookback_days,
        )
    if spec.kind == "multi_horizon_momentum":
        assert spec.lookback_days_list is not None
        return MultiHorizonMomentumStrategy(
            strategy_id=spec.id,
            lookback_days_list=spec.lookback_days_list,
            rebalance_hours=spec.rebalance_hours,
            vol_lookback_days=spec.vol_lookback_days,
        )
    if spec.kind == "short_term_reversal":
        assert spec.lookback_days is not None
        return ShortTermReversalStrategy(
            strategy_id=spec.id,
            lookback_days=spec.lookback_days,
            rebalance_hours=spec.rebalance_hours,
            vol_lookback_days=spec.vol_lookback_days,
        )
    if spec.kind == "carry_mom_blend":
        assert spec.carry_lookback_days is not None
        assert spec.momentum_lookback_days is not None
        return CarryMomentumBlendStrategy(
            strategy_id=spec.id,
            carry_lookback_days=spec.carry_lookback_days,
            momentum_lookback_days=spec.momentum_lookback_days,
            rebalance_hours=spec.rebalance_hours,
            vol_lookback_days=spec.vol_lookback_days,
            carry_weight=spec.carry_weight,
            momentum_weight=spec.momentum_weight,
        )
    if spec.kind == "idio_momentum":
        assert spec.lookback_days is not None
        return IdioMomentumStrategy(
            strategy_id=spec.id,
            lookback_days=spec.lookback_days,
            rebalance_hours=spec.rebalance_hours,
            vol_lookback_days=spec.vol_lookback_days,
        )
    if spec.kind == "taker_flow_surge":
        return TakerFlowSurgeStrategy(
            strategy_id=spec.id,
            short_window_days=spec.short_window_days or 7,
            long_window_days=spec.long_window_days or 30,
            vol_lookback_days=spec.vol_lookback_days,
            rebalance_hours=spec.rebalance_hours,
        )
    if spec.kind == "unclamped_basis_carry":
        return UnclampedBasisCarryStrategy(
            strategy_id=spec.id,
            lookback_days=spec.basis_lookback_days or spec.lookback_days or 7,
            rebalance_hours=spec.rebalance_hours,
            vol_lookback_days=spec.vol_lookback_days,
        )
    if spec.kind == "orthogonal_composite":
        assert spec.components is not None and len(spec.components) >= 2
        pillars: list[CrossSectionalStrategy] = []
        for comp in spec.components:
            if comp == "idio_momentum":
                pillars.append(
                    IdioMomentumStrategy(
                        strategy_id=f"{spec.id}_idio_mom",
                        lookback_days=spec.momentum_lookback_days or 14,
                        rebalance_hours=spec.rebalance_hours,
                        vol_lookback_days=spec.vol_lookback_days,
                    )
                )
            elif comp == "unclamped_basis_carry":
                pillars.append(
                    UnclampedBasisCarryStrategy(
                        strategy_id=f"{spec.id}_basis",
                        lookback_days=spec.basis_lookback_days or 7,
                        rebalance_hours=spec.rebalance_hours,
                        vol_lookback_days=spec.vol_lookback_days,
                    )
                )
            elif comp == "taker_flow_surge":
                pillars.append(
                    TakerFlowSurgeStrategy(
                        strategy_id=f"{spec.id}_tfi",
                        short_window_days=spec.short_window_days or 7,
                        long_window_days=spec.long_window_days or 30,
                        vol_lookback_days=spec.vol_lookback_days,
                        rebalance_hours=spec.rebalance_hours,
                    )
                )
            else:
                raise ValueError(f"Unsupported orthogonal_composite component: {comp}")
        return OrthogonalRankCompositeStrategy(
            strategy_id=spec.id,
            pillars=tuple(pillars),
            rebalance_hours=spec.rebalance_hours,
            vol_lookback_days=spec.vol_lookback_days,
        )
    raise ValueError(f"Unknown strategy kind: {spec.kind}")
