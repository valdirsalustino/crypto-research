"""BTC-Residual (Idiosyncratic) Momentum strategy (Blitz, Huij & Martens 2011)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from crypto_cs.strategies.base import StrategyContext

BARS_PER_DAY_4H = 6
RESID_VOL_FLOOR = 1e-6


@dataclass(frozen=True, slots=True)
class IdioMomentumStrategy:
    """Rank by causal OLS BTC-residual intercept t-statistic over trailing K days (`84` 4h bars).

    Strips out bar-by-bar rolling `beta_{i, BTC} * r_BTC` so dynamic bull/bear beta tilts do not
    contaminate cross-sectional momentum rankings during BTC V-reversals.
    """

    strategy_id: str = "w3_idio_mom_14d_168h"
    lookback_days: int = 14
    rebalance_hours: int = 168
    vol_lookback_days: int = 14
    benchmark_symbol: str = "BTCUSDT"

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        win = self.lookback_days * BARS_PER_DAY_4H
        if sig_bar < win or self.benchmark_symbol not in ctx.panel.symbols:
            return {}

        btc_idx = ctx.panel.symbol_index(self.benchmark_symbol)
        close = ctx.panel.close
        tradable = ctx.tradable

        lo = sig_bar - win + 1
        btc_cur = close[lo : sig_bar + 1, btc_idx]
        btc_prev = close[lo - 1 : sig_bar, btc_idx]
        btc_ok = tradable[lo : sig_bar + 1, btc_idx] & tradable[lo - 1 : sig_bar, btc_idx] & (btc_prev > 0.0) & (btc_cur > 0.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            r_m_full = np.where(btc_ok, np.log(btc_cur / btc_prev), np.nan)

        min_obs = max(10, win - 2)
        scores: dict[int, float] = {}

        for s in universe:
            if s == btc_idx:
                # BTCUSDT has exact zero residual alpha relative to itself (neutral benchmark)
                scores[s] = 0.0
                continue

            c_cur = close[lo : sig_bar + 1, s]
            c_prev = close[lo - 1 : sig_bar, s]
            s_ok = tradable[lo : sig_bar + 1, s] & tradable[lo - 1 : sig_bar, s] & (c_prev > 0.0) & (c_cur > 0.0)
            joint = btc_ok & s_ok
            n_obs = int(np.sum(joint))
            if n_obs < min_obs:
                continue

            r_m = r_m_full[joint]
            r_i = np.log(c_cur[joint] / c_prev[joint])
            if not (np.all(np.isfinite(r_m)) and np.all(np.isfinite(r_i))):
                continue

            rm_mean = float(r_m.mean())
            ri_mean = float(r_i.mean())
            dm = r_m - rm_mean
            di = r_i - ri_mean
            var_m = float(np.dot(dm, dm))
            beta = float(np.dot(di, dm)) / var_m if var_m > 1e-14 else 0.0
            alpha = ri_mean - beta * rm_mean
            resid = r_i - alpha - beta * r_m
            dof = max(1, n_obs - 2)
            sigma_eps = math.sqrt(float(np.dot(resid, resid)) / float(dof))
            t_alpha = math.sqrt(float(n_obs)) * alpha / max(sigma_eps, RESID_VOL_FLOOR)
            if math.isfinite(t_alpha):
                scores[s] = t_alpha

        return scores
