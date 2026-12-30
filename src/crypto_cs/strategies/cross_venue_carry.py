"""Causal regime-gated cross-exchange perpetual funding arbitrage strategies and placebos."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from crypto_cs.config import CrossVenueStrategySpec, CrossVenueVenueConfig
from crypto_cs.engine.cross_venue_simulator import CrossVenueContext
from crypto_cs.engine.spot_perp_simulator import BARS_PER_DAY_4H


def _select_eligible_xv_universe(
    ctx: CrossVenueContext,
    sig_bar: int,
    *,
    top_universe_size: int,
    symbol_whitelist: tuple[str, ...] | None,
) -> list[int]:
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
    vols = ctx.rolling_30d_min_vol[sig_bar, elig]
    order = sorted(range(elig.size), key=lambda j: (-float(vols[j]), symbols[int(elig[j])]))
    return [int(elig[j]) for j in order[:top_universe_size]]


def _trailing_signed_spread_apr(
    ctx: CrossVenueContext,
    sig_bar: int,
    symbol_idx: int,
    lookback_days: int,
) -> float:
    """Annualized signed `(Binance - Bybit)` funding sum over `[sig_bar - 6*W + 1 .. sig_bar]`.

    Positive => Binance pays higher funding => Short Binance (`q_bn < 0`) + Long Bybit (`q_by > 0`).
    Negative => Bybit pays higher funding => Long Binance (`q_bn > 0`) + Short Bybit (`q_by < 0`).
    """
    win_bars = lookback_days * BARS_PER_DAY_4H
    if sig_bar + 1 < win_bars:
        return float("nan")
    lo = sig_bar - win_bars + 1
    bn_s = float(ctx.bn_funding_cumsum[sig_bar + 1, symbol_idx] - ctx.bn_funding_cumsum[lo, symbol_idx])
    by_s = float(ctx.by_funding_cumsum[sig_bar + 1, symbol_idx] - ctx.by_funding_cumsum[lo, symbol_idx])
    return (bn_s - by_s) * (365.0 / float(lookback_days))


def _vol_capped_slot_notional(
    ctx: CrossVenueContext,
    sig_bar: int,
    s_idx: int,
    weaker_eq: float,
    max_pairs: int,
    venue: CrossVenueVenueConfig,
    *,
    use_vol_cap: bool,
) -> float:
    base_slot = (venue.per_venue_target_leverage * weaker_eq) / float(max_pairs)
    if not use_vol_cap:
        return base_slot
    vol_4h = float(ctx.pair_vol_4h[sig_bar, s_idx])
    if not math.isfinite(vol_4h) or vol_4h <= 1e-6:
        return base_slot
    cap = (venue.vol_cap_tail_risk_frac * weaker_eq) / (venue.vol_cap_sigma * vol_4h)
    return min(base_slot, cap)


@dataclass(frozen=True, slots=True)
class RegimeGatedCrossVenueCarryStrategy:
    """Asymmetric hysteresis Binance-vs-Bybit funding spread harvester with 6-sigma vol cap."""

    strategy_id: str
    max_pairs: int = 2
    top_universe_size: int = 30
    symbol_whitelist: tuple[str, ...] | None = None
    rebalance_hours: int = 24
    entry_lookback_days: int = 7
    exit_lookback_days: int = 3
    entry_spread_apr: float = 0.20
    exit_spread_apr: float = 0.02
    rotation_hurdle_apr: float = 0.20
    require_24h_same_sign: bool = True
    require_basis_confirm: bool = True
    min_entry_basis_bps: float = -5.0
    use_vol_cap: bool = True

    def _passes_entry_confirm(
        self,
        ctx: CrossVenueContext,
        sig_bar: int,
        s_idx: int,
        bn_dir: int,
        venue: CrossVenueVenueConfig,
    ) -> bool:
        if self.require_24h_same_sign:
            s_1d = _trailing_signed_spread_apr(ctx, sig_bar, s_idx, 1)
            if not math.isfinite(s_1d):
                return False
            # bn_dir == -1 expects positive (bn - by) spread; bn_dir == +1 expects negative spread
            if (-bn_dir) * s_1d <= 0.0:
                return False
        bn_c = float(ctx.panel.binance.close[sig_bar, s_idx])
        by_c = float(ctx.panel.bybit.close[sig_bar, s_idx])
        if not (math.isfinite(bn_c) and math.isfinite(by_c) and bn_c > 0.0 and by_c > 0.0):
            return False
        if abs(bn_c - by_c) / bn_c > venue.max_entry_abs_basis_bps * 1e-4:
            return False
        if self.require_basis_confirm:
            # Entry basis `(P_short - P_long) / P_long`: positive favors convergence profit
            if bn_dir < 0:
                entry_bps = ((bn_c / by_c) - 1.0) * 1e4
            else:
                entry_bps = ((by_c / bn_c) - 1.0) * 1e4
            if entry_bps < self.min_entry_basis_bps:
                return False
        return True

    def compute_target_bn_notionals(
        self,
        ctx: CrossVenueContext,
        sig_bar: int,
        current_bn_qty: np.ndarray,
        weaker_venue_equity_usd: float,
        venue: CrossVenueVenueConfig,
    ) -> np.ndarray:
        s_len = ctx.panel.num_symbols
        targets = np.zeros(s_len, dtype=np.float64)
        if weaker_venue_equity_usd <= 0.0:
            return targets

        universe = _select_eligible_xv_universe(
            ctx,
            sig_bar,
            top_universe_size=self.top_universe_size,
            symbol_whitelist=self.symbol_whitelist,
        )
        if not universe:
            return targets
        univ_set = set(universe)
        symbols = ctx.panel.symbols

        s_entry = {s: _trailing_signed_spread_apr(ctx, sig_bar, s, self.entry_lookback_days) for s in universe}
        s_exit = {s: _trailing_signed_spread_apr(ctx, sig_bar, s, self.exit_lookback_days) for s in universe}

        # 1. Retain incumbents whose held-direction trailing exit spread >= exit_spread_apr
        incumbents: list[tuple[int, int, float]] = []  # (s_idx, bn_dir, aligned_entry_apr)
        for s in np.flatnonzero(current_bn_qty != 0.0):
            s_i = int(s)
            if s_i not in univ_set:
                continue
            bn_dir = 1 if float(current_bn_qty[s_i]) > 0.0 else -1
            ex_apr = s_exit.get(s_i, float("nan"))
            en_apr = s_entry.get(s_i, float("nan"))
            if not (math.isfinite(ex_apr) and math.isfinite(en_apr)):
                continue
            aligned_ex = (-bn_dir) * ex_apr
            aligned_en = (-bn_dir) * en_apr
            if aligned_ex >= self.exit_spread_apr:
                incumbents.append((s_i, bn_dir, aligned_en))

        incumbents.sort(key=lambda item: (-item[2], -float(ctx.rolling_30d_min_vol[sig_bar, item[0]]), symbols[item[0]]))
        selected = incumbents[: self.max_pairs]
        sel_set = {item[0] for item in selected}

        # 2. Eligible challengers passing |spread| >= entry_spread_apr & entry confirmations
        challengers: list[tuple[int, int, float]] = []
        for s_i in universe:
            if s_i in sel_set:
                continue
            sp = s_entry.get(s_i, float("nan"))
            if not math.isfinite(sp):
                continue
            abs_sp = abs(sp)
            if abs_sp < self.entry_spread_apr:
                continue
            bn_dir = -1 if sp >= 0.0 else 1
            if self._passes_entry_confirm(ctx, sig_bar, s_i, bn_dir, venue):
                challengers.append((s_i, bn_dir, abs_sp))

        challengers.sort(
            key=lambda item: (-item[2], -float(ctx.rolling_30d_min_vol[sig_bar, item[0]]), symbols[item[0]])
        )

        # 3. Fill open slots from cash
        while len(selected) < self.max_pairs and challengers:
            nxt = challengers.pop(0)
            selected.append(nxt)
            sel_set.add(nxt[0])

        # 4. Rotation hurdle: replace weakest incumbent only if challenger beats by >= rotation_hurdle_apr
        if selected and challengers:
            selected.sort(key=lambda item: (item[2], float(ctx.rolling_30d_min_vol[sig_bar, item[0]]), symbols[item[0]]))
            for i in range(len(selected)):
                if not challengers:
                    break
                weak_s, _, weak_apr = selected[i]
                chal_s, chal_dir, chal_apr = challengers[0]
                if (chal_apr - weak_apr) >= self.rotation_hurdle_apr:
                    selected[i] = challengers.pop(0)

        for s_i, bn_dir, _ in selected:
            slot_usd = _vol_capped_slot_notional(
                ctx, sig_bar, s_i, weaker_venue_equity_usd, self.max_pairs, venue, use_vol_cap=self.use_vol_cap
            )
            targets[s_i] = float(bn_dir) * slot_usd
        return targets


@dataclass(frozen=True, slots=True)
class InvertedDirectionCrossVenuePlacebo:
    """Flips Long/Short venue direction on the exact same selected pairs (pays the spread)."""

    base: RegimeGatedCrossVenueCarryStrategy

    @property
    def strategy_id(self) -> str:
        return f"inverted_{self.base.strategy_id}"

    @property
    def rebalance_hours(self) -> int:
        return self.base.rebalance_hours

    @property
    def max_pairs(self) -> int:
        return self.base.max_pairs

    def compute_target_bn_notionals(
        self,
        ctx: CrossVenueContext,
        sig_bar: int,
        current_bn_qty: np.ndarray,
        weaker_venue_equity_usd: float,
        venue: CrossVenueVenueConfig,
    ) -> np.ndarray:
        # Pass negated current_bn_qty so base strategy evaluates held-pair logic symmetrically
        # against the inverted direction, then negate output targets.
        base_targets = self.base.compute_target_bn_notionals(
            ctx, sig_bar, -current_bn_qty, weaker_venue_equity_usd, venue
        )
        return -base_targets


@dataclass(frozen=True, slots=True)
class RandomCrossVenuePlacebo:
    """Matched low-turnover random pair + random direction placebo (30d hold cadence)."""

    seed: int
    max_pairs: int = 2
    top_universe_size: int = 30
    rebalance_hours: int = 720
    use_vol_cap: bool = True

    @property
    def strategy_id(self) -> str:
        return f"placebo_random_xv_seed{self.seed}_k{self.max_pairs}_top{self.top_universe_size}"

    def compute_target_bn_notionals(
        self,
        ctx: CrossVenueContext,
        sig_bar: int,
        current_bn_qty: np.ndarray,
        weaker_venue_equity_usd: float,
        venue: CrossVenueVenueConfig,
    ) -> np.ndarray:
        s_len = ctx.panel.num_symbols
        targets = np.zeros(s_len, dtype=np.float64)
        if weaker_venue_equity_usd <= 0.0:
            return targets

        universe = _select_eligible_xv_universe(
            ctx, sig_bar, top_universe_size=self.top_universe_size, symbol_whitelist=None
        )
        if not universe:
            return targets
        k = min(self.max_pairs, len(universe))
        bar_ts = int(ctx.panel.decision_ts_ms[sig_bar])
        rng = np.random.default_rng([self.seed, bar_ts & 0xFFFFFFFF, (bar_ts >> 32) & 0xFFFFFFFF])
        chosen = rng.choice(universe, size=k, replace=False)
        dirs = rng.choice([-1.0, 1.0], size=k)
        for s_i, d in zip(chosen, dirs, strict=True):
            slot_usd = _vol_capped_slot_notional(
                ctx, sig_bar, int(s_i), weaker_venue_equity_usd, self.max_pairs, venue, use_vol_cap=self.use_vol_cap
            )
            targets[int(s_i)] = float(d) * slot_usd
        return targets


def build_cross_venue_strategy_from_spec(spec: CrossVenueStrategySpec) -> RegimeGatedCrossVenueCarryStrategy:
    if spec.kind == "regime_cross_venue_carry":
        return RegimeGatedCrossVenueCarryStrategy(
            strategy_id=spec.id,
            max_pairs=spec.max_pairs,
            top_universe_size=spec.top_universe_size,
            symbol_whitelist=spec.symbol_whitelist,
            rebalance_hours=spec.rebalance_hours,
            entry_lookback_days=spec.entry_lookback_days,
            exit_lookback_days=spec.exit_lookback_days,
            entry_spread_apr=spec.entry_spread_apr,
            exit_spread_apr=spec.exit_spread_apr,
            rotation_hurdle_apr=spec.rotation_hurdle_apr,
            require_24h_same_sign=spec.require_24h_same_sign,
            require_basis_confirm=spec.require_basis_confirm,
            min_entry_basis_bps=spec.min_entry_basis_bps,
            use_vol_cap=spec.use_vol_cap,
        )
    raise ValueError(f"Unsupported cross-venue strategy kind: {spec.kind}")
