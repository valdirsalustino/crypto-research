"""Pre-registered cross-sectional strategies and deterministic placebos."""

from crypto_cs.strategies.base import (
    CrossSectionalStrategy,
    StrategyContext,
    build_strategy_from_spec,
)
from crypto_cs.strategies.carry_mom_blend import CarryMomentumBlendStrategy
from crypto_cs.strategies.funding_carry import FundingCarryStrategy
from crypto_cs.strategies.idio_momentum import IdioMomentumStrategy
from crypto_cs.strategies.multi_horizon_momentum import MultiHorizonMomentumStrategy
from crypto_cs.strategies.orthogonal_composite import OrthogonalRankCompositeStrategy
from crypto_cs.strategies.placebos import InvertedSignStrategy, RandomRankPlaceboStrategy
from crypto_cs.strategies.short_term_reversal import ShortTermReversalStrategy
from crypto_cs.strategies.taker_flow import TakerFlowSurgeStrategy
from crypto_cs.strategies.unclamped_basis import UnclampedBasisCarryStrategy
from crypto_cs.strategies.vol_adj_momentum import VolAdjMomentumStrategy

__all__ = [
    "CarryMomentumBlendStrategy",
    "CrossSectionalStrategy",
    "FundingCarryStrategy",
    "IdioMomentumStrategy",
    "InvertedSignStrategy",
    "MultiHorizonMomentumStrategy",
    "OrthogonalRankCompositeStrategy",
    "RandomRankPlaceboStrategy",
    "ShortTermReversalStrategy",
    "StrategyContext",
    "TakerFlowSurgeStrategy",
    "UnclampedBasisCarryStrategy",
    "VolAdjMomentumStrategy",
    "build_strategy_from_spec",
]
