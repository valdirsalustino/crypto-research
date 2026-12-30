"""Abnormal Aggressive Taker Order-Flow Imbalance Surge strategy."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from crypto_cs.strategies.base import StrategyContext

BARS_PER_DAY_4H = 6
FLOW_VOL_FLOOR = 1e-4


@dataclass(frozen=True, slots=True)
class TakerFlowSurgeStrategy:
    """Self-demeaned studentized taker buy-sell order-flow surge (`7d` vs `30d` baseline).

    Uses `taker_buy_quote_usdt` and `quote_volume_usdt` strictly causally over `[t - 30d, t]`
    so permanent per-coin market-maker quoting skew cancels out.
    """

    strategy_id: str = "w3_taker_flow_7d30d_168h"
    short_window_days: int = 7
    long_window_days: int = 30
    vol_lookback_days: int = 14
    rebalance_hours: int = 168

    def score_universe(
        self,
        ctx: StrategyContext,
        sig_bar: int,
        universe: list[int],
    ) -> dict[int, float]:
        w_short = self.short_window_days * BARS_PER_DAY_4H
        w_long = self.long_window_days * BARS_PER_DAY_4H
        w_vol = self.vol_lookback_days * BARS_PER_DAY_4H
        if sig_bar < max(w_long, w_vol) - 1:
            return {}

        qvol = ctx.panel.quote_volume_usdt
        tbvol = ctx.panel.taker_buy_quote_usdt
        tradable = ctx.tradable

        lo_long = sig_bar - w_long + 1
        lo_short = sig_bar - w_short + 1
        lo_vol = sig_bar - w_vol + 1
        hi = sig_bar + 1
        min_vol_obs = max(10, w_vol - 2)

        scores: dict[int, float] = {}
        for s in universe:
            q_l = qvol[lo_long:hi, s]
            tb_l = tbvol[lo_long:hi, s]
            ok_l = tradable[lo_long:hi, s] & (q_l > 0.0) & np.isfinite(q_l) & np.isfinite(tb_l)
            sum_q_long = float(q_l[ok_l].sum())
            if sum_q_long <= 0.0:
                continue

            q_s = qvol[lo_short:hi, s]
            tb_s = tbvol[lo_short:hi, s]
            ok_s = tradable[lo_short:hi, s] & (q_s > 0.0) & np.isfinite(q_s) & np.isfinite(tb_s)
            sum_q_short = float(q_s[ok_s].sum())
            if sum_q_short <= 0.0:
                continue

            tfi_short = float((2.0 * tb_s[ok_s] - q_s[ok_s]).sum()) / sum_q_short
            tfi_long = float((2.0 * tb_l[ok_l] - q_l[ok_l]).sum()) / sum_q_long

            q_v = qvol[lo_vol:hi, s]
            tb_v = tbvol[lo_vol:hi, s]
            ok_v = tradable[lo_vol:hi, s] & (q_v > 0.0) & np.isfinite(q_v) & np.isfinite(tb_v)
            if int(np.sum(ok_v)) < min_vol_obs:
                continue
            bar_flow = (2.0 * tb_v[ok_v] - q_v[ok_v]) / q_v[ok_v]
            sigma_f = float(np.std(bar_flow, ddof=1))
            score = (tfi_short - tfi_long) / max(sigma_f, FLOW_VOL_FLOOR)
            if math.isfinite(score):
                scores[s] = score

        return scores
