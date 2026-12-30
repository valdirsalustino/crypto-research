"""Causal dynamic Top-30 USDT-M perpetual universe selection strictly from trailing 30d volume."""

from __future__ import annotations

import numpy as np

from crypto_cs.data.portal import AlignedPanel

BARS_PER_DAY_4H = 6


def compute_trailing_quote_volume(
    panel: AlignedPanel,
    *,
    trailing_days: int = 30,
    min_listing_age_days: int = 30,
    max_missing_bars_in_window: int = 6,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute strictly causal trailing-N-day quote volume [T, S] and eligibility mask [T, S].

    At bar index `k` (corresponding to `decision_ts[k]`):
    - Uses ONLY bars `[k - W + 1 .. k]` where `W = trailing_days * 6` (4h bars).
    - Requires the contract to have been live for at least `min_listing_age_days` (`k - first_bar >= age_bars - 1`),
      active on bar `k` itself (`tradable[k, s] == True`), and at most `max_missing_bars_in_window`
      missing/halted 4h bars inside the trailing window (tolerating brief exchange maintenance without
      allowing newly listed or dead contracts).
    """
    t_len, s_len = panel.close.shape
    win_bars = trailing_days * BARS_PER_DAY_4H
    age_bars = min_listing_age_days * BARS_PER_DAY_4H

    tradable = panel.is_tradable_bar()
    qvol = np.where(tradable, np.nan_to_num(panel.quote_volume_usdt, nan=0.0), 0.0)

    # Prefix sums for exact O(T*S) rolling sums without floating-point drift
    csum_vol = np.zeros((t_len + 1, s_len), dtype=np.float64)
    csum_vol[1:] = np.cumsum(qvol, axis=0)

    csum_valid = np.zeros((t_len + 1, s_len), dtype=np.int32)
    csum_valid[1:] = np.cumsum(tradable.astype(np.int32), axis=0)

    rolling_vol = np.full((t_len, s_len), np.nan, dtype=np.float64)
    eligible = np.zeros((t_len, s_len), dtype=bool)

    min_required_valid = max(1, win_bars - max_missing_bars_in_window)

    # Track first active bar index per symbol causally
    first_valid_bar = np.full(s_len, t_len, dtype=np.int64)
    for s in range(s_len):
        nz = np.flatnonzero(tradable[:, s])
        if nz.size > 0:
            first_valid_bar[s] = int(nz[0])

    for k in range(win_bars - 1, t_len):
        lo = k - win_bars + 1
        vol_sum = csum_vol[k + 1] - csum_vol[lo]
        valid_cnt = csum_valid[k + 1] - csum_valid[lo]
        aged_enough = (k - first_valid_bar) >= (age_bars - 1)
        is_elig = tradable[k] & aged_enough & (valid_cnt >= min_required_valid) & (vol_sum > 0.0)
        rolling_vol[k] = np.where(is_elig, vol_sum, np.nan)
        eligible[k] = is_elig

    return rolling_vol, eligible


def select_dynamic_top_universe(
    rolling_vol: np.ndarray,
    eligible: np.ndarray,
    symbols: tuple[str, ...],
    bar_idx: int,
    *,
    top_n: int = 30,
) -> list[int]:
    """Return deterministic symbol indices of the causal Top-N universe at `bar_idx`.

    Tie-breaking: higher trailing 30d quote volume first, then ASCII ascending symbol name.
    """
    elig_indices = np.flatnonzero(eligible[bar_idx])
    if elig_indices.size == 0:
        return []
    vols = rolling_vol[bar_idx, elig_indices]
    order = sorted(
        range(elig_indices.size),
        key=lambda j: (-float(vols[j]), symbols[int(elig_indices[j])]),
    )
    selected = [int(elig_indices[j]) for j in order[:top_n]]
    return selected
