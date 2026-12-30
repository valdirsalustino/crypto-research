"""Causal regime-gated Spot-vs-Perp cash-and-carry strategies and matched-turnover placebos."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from crypto_cs.config import SpotPerpStrategySpec
from crypto_cs.engine.spot_perp_simulator import BARS_PER_DAY_4H, SpotPerpContext


def _select_eligible_pair_universe(
    ctx: SpotPerpContext,
    sig_bar: int,
    *,
    top_universe_size: int,
    symbol_whitelist: tuple[str, ...] | None,
) -> list[int]:
    """Deterministic causal Top-N Spot+Perp eligible universe at `sig_bar`."""
    symbols = ctx.panel.symbols
    if symbol_whitelist is not None:
        allowed = set(symbol_whitelist)
        return [
            s
            for s, sym in enumerate(symbols)
            if sym in allowed and bool(ctx.eligible_pair_universe[sig_bar, s])
        ]
    elig = np.flatnonzero(ctx.eligible_pair_universe[sig_bar])
    if elig.size == 0:
        return []
    vols = ctx.rolling_30d_pair_vol[sig_bar, elig]
    order = sorted(range(elig.size), key=lambda j: (-float(vols[j]), symbols[int(elig[j])]))
    return [int(elig[j]) for j in order[:top_universe_size]]


def _trailing_annualized_carry(
    ctx: SpotPerpContext,
    sig_bar: int,
    symbol_idx: int,
    lookback_days: int,
) -> float:
    """Strictly causal trailing annualized funding rate over `[sig_bar - 6*W + 1 .. sig_bar]`."""
    win_bars = lookback_days * BARS_PER_DAY_4H
    if sig_bar + 1 < win_bars:
        return float("nan")
    lo = sig_bar - win_bars + 1
    f_sum = float(ctx.funding_rate_sum_cumsum[sig_bar + 1, symbol_idx] - ctx.funding_rate_sum_cumsum[lo, symbol_idx])
    return f_sum * (365.0 / float(lookback_days))


def _trailing_24h_basis_bps(ctx: SpotPerpContext, sig_bar: int, symbol_idx: int) -> float:
    """Causal trailing 24h mean unclamped perp-spot premium in bps (fallback to live Spot/Perp basis)."""
    lo = max(0, sig_bar - BARS_PER_DAY_4H + 1)
    prem_slice = ctx.premium_close_clean[lo : sig_bar + 1, symbol_idx]
    finite_p = prem_slice[np.isfinite(prem_slice)]
    if finite_p.size > 0:
        return float(np.mean(finite_p)) * 1e4
    # Fallback strictly from causal spot_close & perp_close if premium archive missing on bar
    s_c = ctx.panel.spot_close[lo : sig_bar + 1, symbol_idx]
    p_c = ctx.panel.perp.close[lo : sig_bar + 1, symbol_idx]
    ok = np.isfinite(s_c) & np.isfinite(p_c) & (s_c > 0.0)
    if np.any(ok):
        return float(np.mean((p_c[ok] / s_c[ok]) - 1.0)) * 1e4
    return float("nan")


@dataclass(frozen=True, slots=True)
class RegimeGatedSpotPerpCarryStrategy:
    """Asymmetric hysteresis Spot-Perp carry harvester with cash-parking & basis confirmation."""

    strategy_id: str
    max_pairs: int = 2
    top_universe_size: int = 15
    symbol_whitelist: tuple[str, ...] | None = None
    rebalance_hours: int = 24
    entry_lookback_days: int = 7
    exit_lookback_days: int = 3
    entry_carry_apr: float = 0.20
    exit_carry_apr: float = 0.0
    rotation_hurdle_apr: float = 0.25
    require_basis_confirm: bool = True
    min_entry_basis_bps: float = 0.0
    require_24h_positive_funding: bool = True

    def _passes_entry_confirm(self, ctx: SpotPerpContext, sig_bar: int, s_idx: int) -> bool:
        if self.require_24h_positive_funding:
            c_1d = _trailing_annualized_carry(ctx, sig_bar, s_idx, 1)
            if not math.isfinite(c_1d) or c_1d <= 0.0:
                return False
        if self.require_basis_confirm:
            basis_bps = _trailing_24h_basis_bps(ctx, sig_bar, s_idx)
            if not math.isfinite(basis_bps) or basis_bps < self.min_entry_basis_bps:
                return False
        return True

    def compute_target_pair_notionals(
        self,
        ctx: SpotPerpContext,
        sig_bar: int,
        current_pair_qty: np.ndarray,
        max_deployable_notional_usd: float,
    ) -> np.ndarray:
        s_len = ctx.panel.num_symbols
        targets = np.zeros(s_len, dtype=np.float64)
        if max_deployable_notional_usd <= 0.0:
            return targets

        universe = _select_eligible_pair_universe(
            ctx,
            sig_bar,
            top_universe_size=self.top_universe_size,
            symbol_whitelist=self.symbol_whitelist,
        )
        if not universe:
            return targets
        univ_set = set(universe)
        symbols = ctx.panel.symbols

        c_entry = {s: _trailing_annualized_carry(ctx, sig_bar, s, self.entry_lookback_days) for s in universe}
        c_exit = {s: _trailing_annualized_carry(ctx, sig_bar, s, self.exit_lookback_days) for s in universe}

        # 1. Retain incumbent pairs that remain eligible and above exit_carry_apr
        incumbents: list[int] = []
        for s in np.flatnonzero(current_pair_qty > 0.0):
            s_i = int(s)
            if s_i not in univ_set:
                continue
            ce = c_exit.get(s_i, float("nan"))
            if math.isfinite(ce) and ce >= self.exit_carry_apr:
                incumbents.append(s_i)

        # Deterministic sort incumbents highest 7d carry first
        incumbents.sort(
            key=lambda s_i: (
                -c_entry.get(s_i, -1e9),
                -float(ctx.rolling_30d_pair_vol[sig_bar, s_i]),
                symbols[s_i],
            )
        )
        selected = incumbents[: self.max_pairs]
        selected_set = set(selected)

        # 2. Eligible challengers passing entry_carry_apr and basis confirmation
        challengers = [
            s
            for s in universe
            if s not in selected_set
            and math.isfinite(c_entry.get(s, float("nan")))
            and c_entry[s] >= self.entry_carry_apr
            and self._passes_entry_confirm(ctx, sig_bar, s)
        ]
        challengers.sort(
            key=lambda s_i: (
                -c_entry[s_i],
                -float(ctx.rolling_30d_pair_vol[sig_bar, s_i]),
                symbols[s_i],
            )
        )

        # 3. Fill any open slots from cash
        while len(selected) < self.max_pairs and challengers:
            nxt = challengers.pop(0)
            selected.append(nxt)
            selected_set.add(nxt)

        # 4. Pair rotation hurdle: replace weakest incumbent only if challenger beats by >= rotation_hurdle_apr
        if selected and challengers:
            selected.sort(
                key=lambda s_i: (
                    c_entry.get(s_i, -1e9),
                    float(ctx.rolling_30d_pair_vol[sig_bar, s_i]),
                    symbols[s_i],
                )
            )
            for idx_sel in range(len(selected)):
                if not challengers:
                    break
                weak_s = selected[idx_sel]
                best_chal = challengers[0]
                weak_c = c_entry.get(weak_s, -1e9)
                chal_c = c_entry.get(best_chal, -1e9)
                if math.isfinite(weak_c) and math.isfinite(chal_c) and (chal_c - weak_c) >= self.rotation_hurdle_apr:
                    selected[idx_sel] = challengers.pop(0)

        if not selected:
            return targets

        # Fixed per-slot target allocation (`max_deployable / max_pairs`) so unused slots stay in cash
        slot_notional = max_deployable_notional_usd / float(self.max_pairs)
        for s_i in selected:
            targets[s_i] = slot_notional
        return targets


@dataclass(frozen=True, slots=True)
class WorstCarryPairPlaceboStrategy:
    """Inverted-selection placebo: picks the LOWEST (most negative) funding eligible pairs."""

    strategy_id: str
    max_pairs: int = 2
    top_universe_size: int = 15
    symbol_whitelist: tuple[str, ...] | None = None
    rebalance_hours: int = 24
    entry_lookback_days: int = 7
    rotation_hurdle_apr: float = 0.25

    def compute_target_pair_notionals(
        self,
        ctx: SpotPerpContext,
        sig_bar: int,
        current_pair_qty: np.ndarray,
        max_deployable_notional_usd: float,
    ) -> np.ndarray:
        s_len = ctx.panel.num_symbols
        targets = np.zeros(s_len, dtype=np.float64)
        if max_deployable_notional_usd <= 0.0:
            return targets

        universe = _select_eligible_pair_universe(
            ctx,
            sig_bar,
            top_universe_size=self.top_universe_size,
            symbol_whitelist=self.symbol_whitelist,
        )
        if not universe:
            return targets
        univ_set = set(universe)
        symbols = ctx.panel.symbols
        c_7d = {s: _trailing_annualized_carry(ctx, sig_bar, s, self.entry_lookback_days) for s in universe}

        # Retain worst-carry incumbents unless a challenger is worse by >= rotation_hurdle_apr
        incumbents = [int(s) for s in np.flatnonzero(current_pair_qty > 0.0) if int(s) in univ_set]
        incumbents.sort(key=lambda s_i: (c_7d.get(s_i, 1e9), symbols[s_i]))
        selected = incumbents[: self.max_pairs]
        sel_set = set(selected)

        challengers = [s for s in universe if s not in sel_set and math.isfinite(c_7d.get(s, float("nan")))]
        challengers.sort(key=lambda s_i: (c_7d[s_i], symbols[s_i]))  # lowest/most-negative carry first

        while len(selected) < self.max_pairs and challengers:
            nxt = challengers.pop(0)
            selected.append(nxt)
            sel_set.add(nxt)

        if selected and challengers:
            selected.sort(key=lambda s_i: (-c_7d.get(s_i, 1e9), symbols[s_i]))  # highest carry first
            for i in range(len(selected)):
                if not challengers:
                    break
                cur_c = c_7d.get(selected[i], 1e9)
                chal_c = c_7d.get(challengers[0], 1e9)
                if math.isfinite(cur_c) and math.isfinite(chal_c) and (cur_c - chal_c) >= self.rotation_hurdle_apr:
                    selected[i] = challengers.pop(0)

        if not selected:
            return targets
        slot_notional = max_deployable_notional_usd / float(self.max_pairs)
        for s_i in selected:
            targets[s_i] = slot_notional
        return targets


@dataclass(frozen=True, slots=True)
class RandomPairPlaceboStrategy:
    """Matched low-turnover random pair placebo (draws K eligible pairs on a 30d cadence)."""

    seed: int
    max_pairs: int = 2
    top_universe_size: int = 15
    symbol_whitelist: tuple[str, ...] | None = None
    rebalance_hours: int = 720  # 30-day hold cadence to avoid artificial daily random churn

    @property
    def strategy_id(self) -> str:
        return f"placebo_random_sp_seed{self.seed}_k{self.max_pairs}_top{self.top_universe_size}"

    def compute_target_pair_notionals(
        self,
        ctx: SpotPerpContext,
        sig_bar: int,
        current_pair_qty: np.ndarray,
        max_deployable_notional_usd: float,
    ) -> np.ndarray:
        s_len = ctx.panel.num_symbols
        targets = np.zeros(s_len, dtype=np.float64)
        if max_deployable_notional_usd <= 0.0:
            return targets

        universe = _select_eligible_pair_universe(
            ctx,
            sig_bar,
            top_universe_size=self.top_universe_size,
            symbol_whitelist=self.symbol_whitelist,
        )
        if not universe:
            return targets
        k = min(self.max_pairs, len(universe))
        # Purely deterministic hash of (seed, decision_ts_ms[sig_bar]) for exact truncation invariance
        bar_ts = int(ctx.panel.decision_ts_ms[sig_bar])
        rng = np.random.default_rng([self.seed, bar_ts & 0xFFFFFFFF, (bar_ts >> 32) & 0xFFFFFFFF])
        chosen = rng.choice(universe, size=k, replace=False)
        slot_notional = max_deployable_notional_usd / float(self.max_pairs)
        for s_i in chosen:
            targets[int(s_i)] = slot_notional
        return targets


def build_spot_perp_strategy_from_spec(spec: SpotPerpStrategySpec) -> RegimeGatedSpotPerpCarryStrategy:
    if spec.kind == "regime_spot_perp_carry":
        return RegimeGatedSpotPerpCarryStrategy(
            strategy_id=spec.id,
            max_pairs=spec.max_pairs,
            top_universe_size=spec.top_universe_size,
            symbol_whitelist=spec.symbol_whitelist,
            rebalance_hours=spec.rebalance_hours,
            entry_lookback_days=spec.entry_lookback_days,
            exit_lookback_days=spec.exit_lookback_days,
            entry_carry_apr=spec.entry_carry_apr,
            exit_carry_apr=spec.exit_carry_apr,
            rotation_hurdle_apr=spec.rotation_hurdle_apr,
            require_basis_confirm=spec.require_basis_confirm,
            min_entry_basis_bps=spec.min_entry_basis_bps,
            require_24h_positive_funding=spec.require_24h_positive_funding,
        )
    raise ValueError(f"Unsupported Spot-Perp strategy kind: {spec.kind}")
