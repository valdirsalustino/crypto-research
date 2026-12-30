"""Mandatory inverted-sign and 5-seed random cross-sectional rank placebos."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

from crypto_cs.strategies.base import CrossSectionalStrategy, StrategyContext


@dataclass(frozen=True, slots=True)
class InvertedSignStrategy:
    """Flips the ranking sign of an existing strategy (`Top-10 <-> Bottom-10`)."""

    inner: CrossSectionalStrategy
    strategy_id: str = ""

    def __post_init__(self) -> None:
        if not self.strategy_id:
            object.__setattr__(self, "strategy_id", f"placebo_inverted_{self.inner.strategy_id}")

    @property
    def rebalance_hours(self) -> int:
        return self.inner.rebalance_hours

    @property
    def vol_lookback_days(self) -> int:
        return self.inner.vol_lookback_days

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        raw = self.inner.score_universe(ctx, sig_bar, universe)
        return {s: -float(v) for s, v in raw.items()}


@dataclass(frozen=True, slots=True)
class RandomRankPlaceboStrategy:
    """Deterministic timestamp-keyed random cross-sectional ranker (truncation-invariant)."""

    seed: int
    rebalance_hours: int = 24
    vol_lookback_days: int = 14
    strategy_id: str = ""

    def __post_init__(self) -> None:
        if not self.strategy_id:
            object.__setattr__(
                self,
                "strategy_id",
                f"placebo_random_s{self.seed}_{self.rebalance_hours}h",
            )

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        if not universe:
            return {}
        dec_ts = int(ctx.panel.decision_ts_ms[sig_bar])
        # Keyed deterministically by (seed, decision_ts, sorted symbol names) -> 100% truncation-invariant
        ordered_syms = sorted(universe, key=lambda idx: ctx.panel.symbols[idx])
        digest = hashlib.sha256(f"{self.seed}:{dec_ts}".encode()).digest()
        seed_int = int.from_bytes(digest[:8], "little")
        rng = np.random.default_rng(seed_int)
        perm = rng.permutation(len(ordered_syms))
        return {ordered_syms[i]: float(perm[i]) for i in range(len(ordered_syms))}
