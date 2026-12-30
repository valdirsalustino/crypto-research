"""Causal realized volatility estimation and inverse-volatility water-filling weights."""

from __future__ import annotations

import math

import numpy as np

from crypto_cs.config import VenueConfig

BARS_PER_DAY_4H = 6
BARS_PER_YEAR_4H = BARS_PER_DAY_4H * 365
VOL_FLOOR = 1e-6


def select_buffered_baskets(
    ranked_symbols: list[int],
    current_qty: np.ndarray,
    *,
    long_count: int,
    short_count: int,
    hold_buffer_rank: int | None = None,
    top_universe_size: int = 30,
) -> tuple[list[int], list[int]]:
    """Select exact `long_count` Longs and `short_count` Shorts with optional rank hysteresis.

    `ranked_symbols` is sorted best-Long (#1 at index 0) to best-Short (#N at index N-1).
    When `hold_buffer_rank` is set (e.g. B=14 on Top-30):
    - Computes disjoint effective hold threshold `B_eff = max(K, min(floor(B * N / 30), N // 2))`.
    - Retains incumbent Longs (`current_qty > 0`) inside top `B_eff` ranks first, then fills
      remaining slots up to `long_count` from top-ranked non-incumbents.
    - Symmetrically retains incumbent Shorts (`current_qty < 0`) inside bottom `B_eff` ranks first,
      then fills remaining slots up to `short_count` from bottom-ranked non-incumbents.
    """
    n = len(ranked_symbols)
    if n < long_count + short_count:
        return ([], [])

    if hold_buffer_rank is None:
        return (list(ranked_symbols[:long_count]), list(ranked_symbols[-short_count:]))

    scaled_b = (hold_buffer_rank * n) // max(1, top_universe_size)
    b_eff_long = max(long_count, min(scaled_b, n // 2))
    b_eff_short = max(short_count, min(scaled_b, n // 2))

    long_hold_zone = ranked_symbols[:b_eff_long]
    short_hold_zone = ranked_symbols[n - b_eff_short :]

    # Long basket: retain incumbents in top B_eff first (ordered by best rank), then fill top non-incumbents
    retained_longs = [s for s in long_hold_zone if float(current_qty[s]) > 0.0][:long_count]
    retained_long_set = set(retained_longs)
    needed_longs = long_count - len(retained_longs)
    fill_longs = [s for s in long_hold_zone if s not in retained_long_set][:needed_longs]
    longs = retained_longs + fill_longs

    # Short basket: retain incumbents in bottom B_eff first (ordered by strongest Short rank), then fill
    short_hold_strongest_first = list(reversed(short_hold_zone))
    retained_shorts = [s for s in short_hold_strongest_first if float(current_qty[s]) < 0.0][:short_count]
    retained_short_set = set(retained_shorts)
    needed_shorts = short_count - len(retained_shorts)
    fill_shorts = [s for s in short_hold_strongest_first if s not in retained_short_set][:needed_shorts]
    shorts = retained_shorts + fill_shorts

    return (longs, shorts)


def compute_ex_ante_basket_vol_scale(
    *,
    close: np.ndarray,
    tradable: np.ndarray,
    unit_weights: np.ndarray,
    sig_bar: int,
    vol_lookback_days: int = 14,
    target_ann_vol: float = 0.14,
    min_scale: float = 0.55,
    max_scale: float = 1.00,
) -> tuple[float, float]:
    """Causal Barroso-Santa-Clara ex-ante basket volatility scalar strictly from bars `<= sig_bar`.

    Evaluates the selected `1.0x`-gross target basket's trailing `vol_lookback_days` (84 4h bars)
    realized simple return series to capture cross-correlation breakdowns before execution.
    Returns `(clipped_gross_scale, realized_basket_ann_vol)`.
    """
    win = vol_lookback_days * BARS_PER_DAY_4H
    active = np.flatnonzero(unit_weights != 0.0)
    if active.size == 0 or sig_bar < win:
        return (max_scale, 0.0)

    w_act = unit_weights[active]
    lo = sig_bar - win + 1
    p_cur = close[lo : sig_bar + 1, active]
    p_prev = close[lo - 1 : sig_bar, active]
    valid = tradable[lo : sig_bar + 1, active] & tradable[lo - 1 : sig_bar, active] & (p_prev > 0.0)

    with np.errstate(divide="ignore", invalid="ignore"):
        simple_rets = np.where(valid, (p_cur / p_prev) - 1.0, 0.0)
    simple_rets = np.where(np.isfinite(simple_rets), simple_rets, 0.0)

    basket_rets = simple_rets @ w_act
    if basket_rets.size < 2:
        return (max_scale, 0.0)

    bar_std = float(np.std(basket_rets, ddof=1))
    ann_vol = bar_std * math.sqrt(float(BARS_PER_YEAR_4H))
    if not math.isfinite(ann_vol) or ann_vol <= VOL_FLOOR:
        return (max_scale, 0.0)

    raw_scale = target_ann_vol / ann_vol
    clipped = float(np.clip(raw_scale, min_scale, max_scale))
    return (clipped, ann_vol)


def compute_realized_vol_4h(
    close: np.ndarray,
    tradable: np.ndarray,
    *,
    vol_lookback_days: int = 14,
) -> np.ndarray:
    """Compute strictly causal rolling 4h log-return standard deviation [T, S].

    At bar `k`, uses the `W = vol_lookback_days * 6` completed log returns `ln(close[j]/close[j-1])`
    for `j in [k - W + 1 .. k]` (requiring valid prices across `[k - W .. k]`, `ddof=1`).
    """
    t_len, s_len = close.shape
    win = vol_lookback_days * BARS_PER_DAY_4H
    if win < 2:
        raise ValueError("vol_lookback_days * 6 must be >= 2")

    log_ret = np.full((t_len, s_len), np.nan, dtype=np.float64)
    valid_pair = tradable[1:] & tradable[:-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        lr = np.log(close[1:] / close[:-1])
    log_ret[1:] = np.where(valid_pair & np.isfinite(lr), lr, np.nan)

    vol = np.full((t_len, s_len), np.nan, dtype=np.float64)
    if t_len <= win:
        return vol

    # Fast causal sliding-window view (zero look-ahead: window ends at bar k)
    windows = np.lib.stride_tricks.sliding_window_view(log_ret, window_shape=win, axis=0)
    # windows[m] covers indices [m .. m + win - 1]; corresponds to bar k = m + win - 1
    # Need at least `win - 2` valid returns to tolerate an occasional 1-bar exchange blip
    valid_counts = np.sum(np.isfinite(windows), axis=2)
    min_obs = max(2, win - 2)
    with np.errstate(invalid="ignore"):
        raw_std = np.nanstd(windows, axis=2, ddof=1)
    good = (valid_counts >= min_obs) & np.isfinite(raw_std) & tradable[win - 1 :]
    vol[win - 1 :] = np.where(good, np.maximum(raw_std, VOL_FLOOR), np.nan)
    return vol


def compute_inverse_vol_side_weights(
    vols: np.ndarray,
    *,
    max_weight: float = 0.15,
) -> np.ndarray:
    """Compute inverse-volatility weights summing to 1.0 with iterative water-filling cap.

    Guarantees `0 < w_i <= max_weight` and `sum(w_i) == 1.0` whenever `len(vols) * max_weight >= 1.0`.
    """
    arr = np.asarray(vols, dtype=np.float64)
    n = arr.size
    if n == 0:
        return np.array([], dtype=np.float64)
    if np.any(~np.isfinite(arr)) or np.any(arr <= 0.0):
        raise ValueError("All volatility inputs must be finite and positive")

    eff_cap = max(max_weight, 1.0 / n)
    inv_v = 1.0 / np.maximum(arr, VOL_FLOOR)

    weights = np.zeros(n, dtype=np.float64)
    capped = np.zeros(n, dtype=bool)
    remaining_mass = 1.0

    for _ in range(n + 1):
        free = ~capped
        if not np.any(free):
            break
        free_sum = float(inv_v[free].sum())
        if free_sum <= 0.0:
            weights[free] = remaining_mass / int(free.sum())
            break
        trial = remaining_mass * (inv_v[free] / free_sum)
        over = trial > eff_cap + 1e-12
        if not np.any(over):
            weights[free] = trial
            break
        free_indices = np.flatnonzero(free)
        newly_capped = free_indices[over]
        weights[newly_capped] = eff_cap
        capped[newly_capped] = True
        remaining_mass = max(0.0, 1.0 - float(weights[capped].sum()))

    # Renormalize strictly to 1.0 to eliminate 1e-16 rounding drift
    total = float(weights.sum())
    if total > 0.0:
        weights /= total
    return weights


def allocate_market_neutral_targets(
    *,
    long_indices: list[int],
    short_indices: list[int],
    vols_row: np.ndarray,
    equity_usd: float,
    venue: VenueConfig,
    num_symbols: int,
    gross_scale: float = 1.0,
) -> np.ndarray:
    """Build exact dollar-neutral target notional array [S] for Long and Short baskets."""
    targets = np.zeros(num_symbols, dtype=np.float64)
    if equity_usd <= 0.0 or gross_scale <= 0.0 or not long_indices or not short_indices:
        return targets

    side_notional = 0.5 * venue.target_gross_leverage * gross_scale * equity_usd

    long_vols = np.array([vols_row[i] for i in long_indices], dtype=np.float64)
    short_vols = np.array([vols_row[i] for i in short_indices], dtype=np.float64)

    w_long = compute_inverse_vol_side_weights(long_vols, max_weight=venue.max_single_coin_side_weight)
    w_short = compute_inverse_vol_side_weights(short_vols, max_weight=venue.max_single_coin_side_weight)

    for idx, w in zip(long_indices, w_long, strict=True):
        targets[idx] = +side_notional * float(w)
    for idx, w in zip(short_indices, w_short, strict=True):
        targets[idx] = -side_notional * float(w)

    return targets
