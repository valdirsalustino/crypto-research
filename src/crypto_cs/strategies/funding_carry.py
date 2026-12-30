"""Cross-sectional funding carry strategy (daily-normalized cumulative funding rate)."""

from __future__ import annotations

from dataclasses import dataclass

from crypto_cs.strategies.base import StrategyContext

BARS_PER_DAY_4H = 6


@dataclass(frozen=True, slots=True)
class FundingCarryStrategy:
    """Rank by daily-normalized trailing K-day cumulative funding rate.

    SHORT highest-funding crowded longs; LONG lowest/negative-funding coins.
    Using daily-normalized sum `(1/K) * sum(r_fund over (t - K*24h, t])` keeps 8h, 4h, and 1h
    dynamic Binance funding intervals 100% comparable on an apples-to-apples daily carry basis.
    """

    strategy_id: str
    lookback_days: int = 3
    rebalance_hours: int = 24
    vol_lookback_days: int = 14

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        win_bars = self.lookback_days * BARS_PER_DAY_4H
        if sig_bar < win_bars - 1:
            return {}
        lo = sig_bar - win_bars + 1
        scores: dict[int, float] = {}
        f_sum = ctx.panel.funding_rate_sum
        for s in universe:
            daily_equiv_funding = float(f_sum[lo : sig_bar + 1, s].sum()) / float(self.lookback_days)
            # Negative sign: lower/negative funding -> higher score -> LONG
            scores[s] = -daily_equiv_funding
        return scores
