"""Tier-1 causal 5m-OI + 1m Spot-anchored Pepperstone simulator for Priority 4 (OI-Confirmed Momentum/Breakout)."""

from __future__ import annotations

import json
import math
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pyarrow.parquet as pq

from crypto_cs.config import parse_utc_iso
from crypto_cs.data.oiflush_downloader import MS_PER_1M
from crypto_cs.data.schemas import MS_PER_DAY
from crypto_cs.engine.oiflush_simulator import (
    P3EvalMetrics,
    P3GateConfig,
    P3GateResult,
    P3PepperstoneConfig,
    P3Trade,
    _compute_causal_5m_delta_and_z,
    _compute_mt5_lot,
    _metrics_to_dict,
    evaluate_p3_tier1_gates,
)
from crypto_cs.evaluation.metrics import (
    compute_deflated_sharpe_ratio,
    compute_max_drawdown_pct,
    compute_newey_west_t_stat,
)


@dataclass(frozen=True, slots=True)
class P4StrategySpec:
    """Pre-registered Priority 4 OI-Confirmed Momentum / Volatility-Breakout specification."""

    id: str
    role: str
    oi_mode: Literal["none", "breakout_conviction", "impulse_asymmetric", "buildup_squeeze"]
    # Donchian range breakout (0 = disabled, use pure impulse)
    breakout_hours: int = 12
    min_spot_ret_60m_bps: float = 60.0
    # Coin-denominated OI thresholds
    long_oi_60m_min_pct: float = 0.004  # +0.4% OI expansion for LONG conviction
    long_oi_z_min: float = 1.0
    short_oi_flush_60m_pct: float = 0.006  # -0.6% OI flush for SHORT breakdown
    short_oi_flush_z_min: float = 1.0
    short_allow_oi_expand: bool = True  # Also allow fresh shorts (+OI) on breakdown
    short_oi_expand_60m_pct: float = 0.004
    # 4h OI build-up mode (used when oi_mode == "buildup_squeeze")
    buildup_oi_4h_min_pct: float = 0.006
    max_vol_compression_ratio: float = 0.85  # 4h range / 24h range (or ATR ratio)
    # Taker flow & basis alignment
    min_long_taker_15m: float = 0.54
    max_short_taker_15m: float = 0.46
    min_basis_align_bps: float = 1.0  # LONG: basis_dev >= +1bp; SHORT: basis_dev <= -1bp
    # ATR-scaled structural risk & exits
    atr_sl_mult: float = 1.5
    min_sl_pct: float = 0.0080
    max_sl_pct: float = 0.0180
    tp_r_mult: float = 2.5
    use_trailing_stop: bool = False
    trail_activate_r: float = 1.0
    trail_atr_mult: float = 1.8
    max_hold_sec: int = 43200  # 12h
    cooldown_sec: int = 14400  # 4h
    post_sl_cooldown_sec: int = 21600  # 6h


@dataclass(frozen=True, slots=True)
class P4WaveConfig:
    """Full Priority 4 Tier-1 wave configuration loaded from TOML."""

    warmup_days: int
    train_start_utc: datetime
    train_end_utc: datetime
    val_start_utc: datetime
    val_end_utc: datetime
    holdout_start_utc: datetime
    holdout_end_utc: datetime
    pepperstone: P3PepperstoneConfig
    gates: P3GateConfig
    strategies: tuple[P4StrategySpec, ...]

    @classmethod
    def from_toml(cls, path: Path | str) -> P4WaveConfig:
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)
        v = raw["vault"]
        pep = P3PepperstoneConfig(**raw["pepperstone"])
        gates = P3GateConfig(**raw["gates"])
        strats = tuple(P4StrategySpec(**dict(s)) for s in raw["strategies"])
        return cls(
            warmup_days=int(v.get("warmup_days", 5)),
            train_start_utc=parse_utc_iso(v["train_start_utc"]),
            train_end_utc=parse_utc_iso(v["train_end_utc"]),
            val_start_utc=parse_utc_iso(v["val_start_utc"]),
            val_end_utc=parse_utc_iso(v["val_end_utc"]),
            holdout_start_utc=parse_utc_iso(v["holdout_start_utc"]),
            holdout_end_utc=parse_utc_iso(v["holdout_end_utc"]),
            pepperstone=pep,
            gates=gates,
            strategies=strats,
        )


@dataclass(frozen=True, slots=True)
class AlignedP4Dataset:
    """Uniform 1m UTC grid with causal +15s 5m OI (60m & 4h), 15m taker share, 6h/12h Donchian, and 1h ATR."""

    open_ts_ms: np.ndarray
    spot_open: np.ndarray
    spot_high: np.ndarray
    spot_low: np.ndarray
    spot_close: np.ndarray
    perp_open: np.ndarray
    perp_high: np.ndarray
    perp_low: np.ndarray
    perp_close: np.ndarray
    basis_dev_bps: np.ndarray
    taker_share_15m: np.ndarray
    spot_ret_60m_bps: np.ndarray
    atr_1h_pct: np.ndarray
    vol_ratio_4h_24h: np.ndarray
    high_6h_prev: np.ndarray  # strictly prior [i - 360, i)
    low_6h_prev: np.ndarray
    high_12h_prev: np.ndarray  # strictly prior [i - 720, i)
    low_12h_prev: np.ndarray
    oi_fresh: np.ndarray
    oi_delta_60m: np.ndarray
    oi_z_60m: np.ndarray
    oi_delta_4h: np.ndarray
    oi_z_4h: np.ndarray
    is_weekend_utc: np.ndarray
    is_rollover_bar: np.ndarray
    is_wed_rollover: np.ndarray


def _strictly_prior_rolling_extrema(arr: np.ndarray, window: int, mode: Literal["max", "min"]) -> np.ndarray:
    """Compute strictly prior rolling max/min over [i - window, i) in O(N) via monotonic deque."""
    from collections import deque

    n = arr.size
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0 or window <= 0:
        return out
    vals = arr.tolist()
    dq: deque[tuple[int, float]] = deque()
    isfinite = math.isfinite
    valid_cnt = 0
    # Track valid finite count in window to avoid firing across huge data gaps
    valid_ring = [0] * n

    for i in range(n):
        # Output uses strictly prior window [i - window, i)
        if i >= window and dq and valid_cnt >= int(window * 0.9):
            out[i] = dq[0][1]

        # Evict index i - window from front when advancing to i + 1
        expire_idx = i - window
        if expire_idx >= 0:
            valid_cnt -= valid_ring[expire_idx]
            while dq and dq[0][0] <= expire_idx:
                dq.popleft()

        v = vals[i]
        if isfinite(v):
            valid_ring[i] = 1
            valid_cnt += 1
            if mode == "max":
                while dq and dq[-1][1] <= v:
                    dq.pop()
            else:
                while dq and dq[-1][1] >= v:
                    dq.pop()
            dq.append((i, v))
    return out


def _rolling_sum_causal(arr: np.ndarray, window: int) -> np.ndarray:
    """Causal rolling sum over [i - window + 1, i] ignoring NaNs."""
    n = arr.size
    safe = np.where(np.isfinite(arr), arr, 0.0)
    cs = np.concatenate(([0.0], np.cumsum(safe)))
    idx = np.arange(n)
    lo = np.maximum(0, idx - window + 1)
    return cs[idx + 1] - cs[lo]


def build_aligned_p4_dataset(
    *,
    spot_ts_ms: np.ndarray,
    spot_o: np.ndarray,
    spot_h: np.ndarray,
    spot_l: np.ndarray,
    spot_c: np.ndarray,
    perp_ts_ms: np.ndarray,
    perp_o: np.ndarray,
    perp_h: np.ndarray,
    perp_l: np.ndarray,
    perp_c: np.ndarray,
    perp_qvol: np.ndarray,
    perp_tbqvol: np.ndarray,
    metrics_ts_ms: np.ndarray,
    metrics_oi_btc: np.ndarray,
    start_ts_ms: int,
    end_ts_ms: int,
    oi_pub_lag_sec: int = 15,
    max_oi_age_sec: int = 900,
    rollover_utc_hour: int = 22,
    basis_ema_bars: int = 360,
) -> AlignedP4Dataset:
    """Build uniform 1m UTC grid with causal OI momentum & breakout features."""
    start_aligned = (start_ts_ms // MS_PER_1M) * MS_PER_1M
    end_aligned = (end_ts_ms // MS_PER_1M) * MS_PER_1M
    open_ts = np.arange(start_aligned, end_aligned, MS_PER_1M, dtype=np.int64)
    n = open_ts.size

    def _map_to_grid(src_ts: np.ndarray, *arrays: np.ndarray) -> list[np.ndarray]:
        outs = [np.full(n, np.nan, dtype=np.float64) for _ in arrays]
        if src_ts.size == 0 or n == 0:
            return outs
        mask = (src_ts >= start_aligned) & (src_ts < end_aligned) & (((src_ts - start_aligned) % MS_PER_1M) == 0)
        idx = ((src_ts[mask] - start_aligned) // MS_PER_1M).astype(np.int64)
        for out_arr, src_arr in zip(outs, arrays, strict=True):
            out_arr[idx] = src_arr[mask]
        return outs

    s_o, s_h, s_l, s_c = _map_to_grid(spot_ts_ms, spot_o, spot_h, spot_l, spot_c)
    p_o, p_h, p_l, p_c, p_qv, p_tbq = _map_to_grid(
        perp_ts_ms, perp_o, perp_h, perp_l, perp_c, perp_qvol, perp_tbqvol
    )

    # 15m rolling quote-weighted taker buy share
    qv_15 = _rolling_sum_causal(p_qv, 15)
    tb_15 = _rolling_sum_causal(p_tbq, 15)
    with np.errstate(divide="ignore", invalid="ignore"):
        taker_15m = np.where(qv_15 > 0.0, tb_15 / qv_15, np.nan)
        basis_bps = np.where((s_c > 0.0) & np.isfinite(p_c) & np.isfinite(s_c), ((p_c - s_c) / s_c) * 1e4, np.nan)

    # Causal 6h basis EMA deviation
    alpha = 2.0 / (float(basis_ema_bars) + 1.0)
    ema = float("nan")
    b_list = basis_bps.tolist()
    dev_list = [float("nan")] * n
    for i in range(n):
        b = b_list[i]
        if math.isfinite(b):
            ema = b if not math.isfinite(ema) else (alpha * b + (1.0 - alpha) * ema)
            dev_list[i] = b - ema
    basis_dev = np.array(dev_list, dtype=np.float64)

    # 60m Spot return (bps)
    spot_ret_60m = np.full(n, np.nan, dtype=np.float64)
    if n > 60:
        with np.errstate(divide="ignore", invalid="ignore"):
            spot_ret_60m[60:] = ((s_c[60:] / s_c[:-60]) - 1.0) * 1e4

    # Causal 1h realized ATR proxy: sqrt(60) * rolling 60m mean of 1m true range %, plus 4h/24h vol compression ratio
    prev_c = np.concatenate(([np.nan], s_c[:-1]))
    tr_1m = np.maximum(s_h - s_l, np.maximum(np.abs(s_h - prev_c), np.abs(s_l - prev_c)))
    with np.errstate(divide="ignore", invalid="ignore"):
        tr_pct = np.where((s_c > 0.0) & np.isfinite(tr_1m), tr_1m / s_c, np.nan)
    tr_valid = np.isfinite(tr_pct).astype(np.float64)
    tr_cnt_60 = _rolling_sum_causal(tr_valid, 60)
    tr_sum_60 = _rolling_sum_causal(tr_pct, 60)
    with np.errstate(divide="ignore", invalid="ignore"):
        # 1h ATR scales roughly ~ sqrt(60) * mean 1m TR (empirically ~7.75x 1m TR)
        atr_1h_pct = np.where(tr_cnt_60 >= 45, (tr_sum_60 / tr_cnt_60) * math.sqrt(60.0), np.nan)

    # Volatility compression ratio: strictly prior 4h mean 1m TR / strictly prior 24h mean 1m TR
    tr_cnt_240 = _rolling_sum_causal(tr_valid, 240)
    tr_sum_240 = _rolling_sum_causal(tr_pct, 240)
    tr_cnt_1440 = _rolling_sum_causal(tr_valid, 1440)
    tr_sum_1440 = _rolling_sum_causal(tr_pct, 1440)
    with np.errstate(divide="ignore", invalid="ignore"):
        m240 = np.where(tr_cnt_240 >= 200, tr_sum_240 / tr_cnt_240, np.nan)
        m1440 = np.where(tr_cnt_1440 >= 1200, tr_sum_1440 / tr_cnt_1440, np.nan)
        vol_ratio = np.where((m1440 > 0.0) & np.isfinite(m240), m240 / m1440, np.nan)
    # Shift by 60m so vol_ratio reflects PRE-breakout compression (before the breakout bar's 60m move!)
    vol_ratio_pre = np.full(n, np.nan, dtype=np.float64)
    if n > 60:
        vol_ratio_pre[60:] = vol_ratio[:-60]

    # Strictly prior 6h and 12h Spot Donchian High/Low
    high_6h_prev = _strictly_prior_rolling_extrema(s_h, 360, "max")
    low_6h_prev = _strictly_prior_rolling_extrema(s_l, 360, "min")
    high_12h_prev = _strictly_prior_rolling_extrema(s_h, 720, "max")
    low_12h_prev = _strictly_prior_rolling_extrema(s_l, 720, "min")

    # Strictly causal +15s 5m OI (60m and 4h = 240m)
    m_d60, m_z60 = _compute_causal_5m_delta_and_z(metrics_ts_ms, metrics_oi_btc, horizon_min=60)
    m_d4h, m_z4h = _compute_causal_5m_delta_and_z(metrics_ts_ms, metrics_oi_btc, horizon_min=240)

    oi_fresh = np.zeros(n, dtype=np.bool_)
    oi_d60 = np.full(n, np.nan, dtype=np.float64)
    oi_z60 = np.full(n, np.nan, dtype=np.float64)
    oi_d4h = np.full(n, np.nan, dtype=np.float64)
    oi_z4h = np.full(n, np.nan, dtype=np.float64)

    if metrics_ts_ms.size > 0 and n > 0:
        avail_ms = metrics_ts_ms + int(oi_pub_lag_sec) * 1000
        decision_ts = open_ts + MS_PER_1M
        m_idx = np.searchsorted(avail_ms, decision_ts, side="right") - 1
        valid_m = m_idx >= 0
        safe_idx = np.maximum(m_idx, 0)
        age_sec = (decision_ts - metrics_ts_ms[safe_idx]) / 1000.0
        fresh_mask = (
            valid_m
            & (age_sec >= 0.0)
            & (age_sec <= float(max_oi_age_sec))
            & np.isfinite(metrics_oi_btc[safe_idx])
            & (metrics_oi_btc[safe_idx] > 0.0)
        )
        oi_fresh = fresh_mask
        oi_d60 = np.where(fresh_mask, m_d60[safe_idx], np.nan)
        oi_z60 = np.where(fresh_mask, m_z60[safe_idx], np.nan)
        oi_d4h = np.where(fresh_mask, m_d4h[safe_idx], np.nan)
        oi_z4h = np.where(fresh_mask, m_z4h[safe_idx], np.nan)

    day_idx = open_ts // MS_PER_DAY
    weekday = (day_idx + 3) % 7
    is_weekend = weekday >= 5
    minute_of_day = ((open_ts % MS_PER_DAY) // MS_PER_1M).astype(np.int64)
    rollover_min = int(rollover_utc_hour) * 60
    is_rollover = minute_of_day == rollover_min
    is_wed_rollover = is_rollover & (weekday == 2)

    return AlignedP4Dataset(
        open_ts_ms=open_ts,
        spot_open=s_o,
        spot_high=s_h,
        spot_low=s_l,
        spot_close=s_c,
        perp_open=p_o,
        perp_high=p_h,
        perp_low=p_l,
        perp_close=p_c,
        basis_dev_bps=basis_dev,
        taker_share_15m=taker_15m,
        spot_ret_60m_bps=spot_ret_60m,
        atr_1h_pct=atr_1h_pct,
        vol_ratio_4h_24h=vol_ratio_pre,
        high_6h_prev=high_6h_prev,
        low_6h_prev=low_6h_prev,
        high_12h_prev=high_12h_prev,
        low_12h_prev=low_12h_prev,
        oi_fresh=oi_fresh,
        oi_delta_60m=oi_d60,
        oi_z_60m=oi_z60,
        oi_delta_4h=oi_d4h,
        oi_z_4h=oi_z4h,
        is_weekend_utc=is_weekend,
        is_rollover_bar=is_rollover,
        is_wed_rollover=is_wed_rollover,
    )


def load_p4_dataset_from_parquet(
    *,
    data_root: Path,
    symbol: str,
    eval_start_utc: datetime,
    eval_end_utc: datetime,
    warmup_days: int = 5,
    pepperstone: P3PepperstoneConfig | None = None,
) -> AlignedP4Dataset:
    """Load cached 5m OI + 1m Spot/Perp Parquet files and build causal P4 momentum dataset."""
    pep = pepperstone or P3PepperstoneConfig()
    cdir = data_root / "curated" / "p3_oiflush" / symbol
    warmup_start_ms = int((eval_start_utc - timedelta(days=warmup_days)).timestamp() * 1000)
    end_ms = int(eval_end_utc.timestamp() * 1000)
    metrics_load_start_ms = warmup_start_ms - 4 * MS_PER_DAY

    spot_t = pq.read_table(cdir / "spot_1m.parquet")
    perp_t = pq.read_table(cdir / "perp_1m.parquet")
    met_t = pq.read_table(cdir / "metrics_5m.parquet")

    s_ts = spot_t["open_ts_ms"].to_numpy(zero_copy_only=False)
    s_mask = (s_ts >= warmup_start_ms) & (s_ts < end_ms)
    p_ts = perp_t["open_ts_ms"].to_numpy(zero_copy_only=False)
    p_mask = (p_ts >= warmup_start_ms) & (p_ts < end_ms)
    m_ts = met_t["ts_ms"].to_numpy(zero_copy_only=False)
    m_mask = (m_ts >= metrics_load_start_ms) & (m_ts < end_ms)

    return build_aligned_p4_dataset(
        spot_ts_ms=s_ts[s_mask],
        spot_o=spot_t["open"].to_numpy(zero_copy_only=False)[s_mask],
        spot_h=spot_t["high"].to_numpy(zero_copy_only=False)[s_mask],
        spot_l=spot_t["low"].to_numpy(zero_copy_only=False)[s_mask],
        spot_c=spot_t["close"].to_numpy(zero_copy_only=False)[s_mask],
        perp_ts_ms=p_ts[p_mask],
        perp_o=perp_t["open"].to_numpy(zero_copy_only=False)[p_mask],
        perp_h=perp_t["high"].to_numpy(zero_copy_only=False)[p_mask],
        perp_l=perp_t["low"].to_numpy(zero_copy_only=False)[p_mask],
        perp_c=perp_t["close"].to_numpy(zero_copy_only=False)[p_mask],
        perp_qvol=perp_t["quote_volume_usdt"].to_numpy(zero_copy_only=False)[p_mask],
        perp_tbqvol=perp_t["taker_buy_quote_usdt"].to_numpy(zero_copy_only=False)[p_mask],
        metrics_ts_ms=m_ts[m_mask],
        metrics_oi_btc=met_t["sum_open_interest"].to_numpy(zero_copy_only=False)[m_mask],
        start_ts_ms=warmup_start_ms,
        end_ts_ms=end_ms,
        oi_pub_lag_sec=pep.oi_pub_lag_sec,
        max_oi_age_sec=pep.max_oi_age_sec,
        rollover_utc_hour=pep.rollover_utc_hour,
    )


def run_p4_simulation(
    *,
    dataset: AlignedP4Dataset,
    spec: P4StrategySpec,
    pepperstone: P3PepperstoneConfig,
    eval_start_utc: datetime,
    eval_end_utc: datetime,
    spread_usd: float,
    quote_reference: Literal["spot", "perp"] = "spot",
    num_trials: int = 4,
) -> P3EvalMetrics:
    """Run strictly causal Tier-1 OI-Confirmed Momentum/Breakout simulation with Pepperstone CFD friction."""
    eval_start_ms = int(eval_start_utc.timestamp() * 1000)
    eval_end_ms = int(eval_end_utc.timestamp() * 1000)

    ts = dataset.open_ts_ms.tolist()
    n = len(ts)
    if n < 2:
        raise ValueError("AlignedP4Dataset is empty or too short.")

    if quote_reference == "spot":
        ref_o = dataset.spot_open.tolist()
        ref_h = dataset.spot_high.tolist()
        ref_l = dataset.spot_low.tolist()
        ref_c = dataset.spot_close.tolist()
    else:
        ref_o = dataset.perp_open.tolist()
        ref_h = dataset.perp_high.tolist()
        ref_l = dataset.perp_low.tolist()
        ref_c = dataset.perp_close.tolist()

    s_c = dataset.spot_close.tolist()
    b_dev = dataset.basis_dev_bps.tolist()
    tk15 = dataset.taker_share_15m.tolist()
    sr60 = dataset.spot_ret_60m_bps.tolist()
    atr1h = dataset.atr_1h_pct.tolist()
    vrat = dataset.vol_ratio_4h_24h.tolist()
    if spec.breakout_hours == 6:
        hi_prev = dataset.high_6h_prev.tolist()
        lo_prev = dataset.low_6h_prev.tolist()
    else:
        hi_prev = dataset.high_12h_prev.tolist()
        lo_prev = dataset.low_12h_prev.tolist()

    oi_fr = dataset.oi_fresh.tolist()
    oid60 = dataset.oi_delta_60m.tolist()
    oiz60 = dataset.oi_z_60m.tolist()
    oid4h = dataset.oi_delta_4h.tolist()
    wknd = dataset.is_weekend_utc.tolist()
    roll = dataset.is_rollover_bar.tolist()
    wed_roll = dataset.is_wed_rollover.tolist()

    half_spread = spread_usd * 0.5
    slip_rate = pepperstone.slippage_bps * 1e-4
    max_hold_ms = spec.max_hold_sec * 1000
    cd_ms = spec.cooldown_sec * 1000
    sl_cd_ms = spec.post_sl_cooldown_sec * 1000
    use_breakout = spec.breakout_hours > 0

    equity = float(pepperstone.initial_capital_usd)
    peak_equity = equity
    max_dd = 0.0
    day_eod_eq: dict[int, float] = {}
    day_pnl: dict[int, float] = {}

    pos_side = 0
    pos_qty = 0.0
    pos_entry_px = 0.0
    pos_entry_mid = 0.0
    pos_entry_ts = 0
    pos_sl_px = 0.0
    pos_tp_px = 0.0
    pos_sl_dist_px = 0.0
    pos_atr_px = 0.0
    pos_best_px = 0.0
    pos_risk_budget = 0.0
    pos_swap_acc = 0.0
    pos_oid = 0.0
    pos_oiz = 0.0
    pos_bdev = 0.0

    pending_side = 0
    pending_atr_pct = 0.01
    pending_oid = 0.0
    pending_oiz = 0.0
    pending_bdev = 0.0

    cooldown_until_ms = 0
    lot_floor_skips = 0
    signal_count = 0
    trades: list[P3Trade] = []
    isfinite = math.isfinite

    for i in range(n):
        t_ms = ts[i]
        if t_ms >= eval_end_ms:
            break
        in_eval = t_ms >= eval_start_ms
        ro = ref_o[i]
        rh = ref_h[i]
        rl = ref_l[i]
        rc = ref_c[i]
        ref_valid = isfinite(ro) and isfinite(rh) and isfinite(rl) and isfinite(rc) and ro > 0.0

        # 1) Execute pending entry at bar i open (decided at bar i-1 close)
        if pending_side != 0:
            if in_eval and ref_valid and pos_side == 0:
                slip_entry = ro * slip_rate
                entry_px = (ro + half_spread + slip_entry) if pending_side == 1 else (ro - half_spread - slip_entry)
                sl_pct = min(spec.max_sl_pct, max(spec.min_sl_pct, pending_atr_pct * spec.atr_sl_mult))
                qty, risk_budget = _compute_mt5_lot(equity, entry_px, sl_pct, pepperstone)
                if qty > 0.0:
                    pos_side = pending_side
                    pos_qty = qty
                    pos_entry_px = entry_px
                    pos_entry_mid = ro
                    pos_entry_ts = t_ms
                    pos_risk_budget = risk_budget
                    pos_swap_acc = 0.0
                    pos_sl_dist_px = entry_px * sl_pct
                    pos_atr_px = entry_px * pending_atr_pct
                    pos_best_px = entry_px
                    pos_oid = pending_oid
                    pos_oiz = pending_oiz
                    pos_bdev = pending_bdev
                    if pos_side == 1:
                        pos_sl_px = entry_px - pos_sl_dist_px
                        pos_tp_px = entry_px + spec.tp_r_mult * pos_sl_dist_px
                    else:
                        pos_sl_px = entry_px + pos_sl_dist_px
                        pos_tp_px = entry_px - spec.tp_r_mult * pos_sl_dist_px
                else:
                    lot_floor_skips += 1
            pending_side = 0

        # 2) Manage open position on bar i
        if pos_side != 0 and ref_valid:
            if roll[i] and t_ms > pos_entry_ts:
                mult = 3.0 if (pepperstone.wednesday_triple_swap and wed_roll[i]) else 1.0
                pos_swap_acc += pepperstone.swap_per_lot_usd * pos_qty * mult

            exit_reason: Literal["SL", "TP", "MAX_HOLD", "EOD_CLOSE"] | None = None
            exit_px = 0.0
            exit_mid = rc
            slip_exit = rc * slip_rate

            if pos_side == 1:
                bid_low = rl - half_spread
                bid_high = rh - half_spread
                if bid_low <= pos_sl_px:
                    exit_reason = "SL"
                    exit_px = pos_sl_px - (pos_sl_px * slip_rate)
                    exit_mid = pos_sl_px + half_spread
                elif bid_high >= pos_tp_px:
                    exit_reason = "TP"
                    exit_px = pos_tp_px - (pos_tp_px * slip_rate)
                    exit_mid = pos_tp_px + half_spread
                elif (t_ms - pos_entry_ts) >= max_hold_ms:
                    exit_reason = "MAX_HOLD"
                    exit_px = rc - half_spread - slip_exit
                    exit_mid = rc
                elif spec.use_trailing_stop:
                    # Causal end-of-bar trailing ratchet for next bar (never tightens retroactively on current bar!)
                    bid_c = rc - half_spread
                    if bid_c > pos_best_px:
                        pos_best_px = bid_c
                    if (pos_best_px - pos_entry_px) >= spec.trail_activate_r * pos_sl_dist_px:
                        trail_sl = pos_best_px - spec.trail_atr_mult * pos_atr_px
                        if trail_sl > pos_sl_px:
                            pos_sl_px = trail_sl
            else:
                ask_high = rh + half_spread
                ask_low = rl + half_spread
                if ask_high >= pos_sl_px:
                    exit_reason = "SL"
                    exit_px = pos_sl_px + (pos_sl_px * slip_rate)
                    exit_mid = pos_sl_px - half_spread
                elif ask_low <= pos_tp_px:
                    exit_reason = "TP"
                    exit_px = pos_tp_px + (pos_tp_px * slip_rate)
                    exit_mid = pos_tp_px - half_spread
                elif (t_ms - pos_entry_ts) >= max_hold_ms:
                    exit_reason = "MAX_HOLD"
                    exit_px = rc + half_spread + slip_exit
                    exit_mid = rc
                elif spec.use_trailing_stop:
                    ask_c = rc + half_spread
                    if ask_c < pos_best_px:
                        pos_best_px = ask_c
                    if (pos_entry_px - pos_best_px) >= spec.trail_activate_r * pos_sl_dist_px:
                        trail_sl = pos_best_px + spec.trail_atr_mult * pos_atr_px
                        if trail_sl < pos_sl_px:
                            pos_sl_px = trail_sl

            if exit_reason is None:
                mtm_px = (rl - half_spread) if pos_side == 1 else (rh + half_spread)
                mtm_eq = equity + pos_side * (mtm_px - pos_entry_px) * pos_qty + pos_swap_acc
                if mtm_eq < peak_equity and peak_equity > 0.0:
                    dd_now = 1.0 - (mtm_eq / peak_equity)
                    if dd_now > max_dd:
                        max_dd = dd_now
            else:
                gross_pnl = pos_side * (exit_mid - pos_entry_mid) * pos_qty
                net_before_swap = pos_side * (exit_px - pos_entry_px) * pos_qty
                spread_slip_usd = gross_pnl - net_before_swap
                net_pnl = net_before_swap + pos_swap_acc
                r_mult = (net_pnl / pos_risk_budget) if pos_risk_budget > 0.0 else 0.0
                equity += net_pnl
                if equity > peak_equity:
                    peak_equity = equity
                elif peak_equity > 0.0:
                    dd_now = 1.0 - (equity / peak_equity)
                    if dd_now > max_dd:
                        max_dd = dd_now

                dk = t_ms // MS_PER_DAY
                day_pnl[dk] = day_pnl.get(dk, 0.0) + net_pnl
                trades.append(
                    P3Trade(
                        side=pos_side,
                        horizon_min=60,
                        entry_ts_ms=pos_entry_ts,
                        exit_ts_ms=t_ms,
                        entry_px=pos_entry_px,
                        exit_px=exit_px,
                        sl_px=pos_sl_px,
                        tp_px=pos_tp_px,
                        qty_btc=pos_qty,
                        risk_budget_usd=pos_risk_budget,
                        gross_pnl_usd=gross_pnl,
                        spread_slip_usd=spread_slip_usd,
                        swap_usd=pos_swap_acc,
                        net_pnl_usd=net_pnl,
                        r_multiple=r_mult,
                        exit_reason=exit_reason,
                        arm_oi_delta=pos_oid,
                        arm_oi_z=pos_oiz,
                        arm_basis_dev_bps=pos_bdev,
                    )
                )
                is_loss = net_pnl < 0.0
                cooldown_until_ms = t_ms + (sl_cd_ms if (exit_reason == "SL" and is_loss) else cd_ms)
                pos_side = 0
                pos_qty = 0.0

        if in_eval:
            dk = t_ms // MS_PER_DAY
            if pos_side != 0 and ref_valid:
                mtm_close = (rc - half_spread) if pos_side == 1 else (rc + half_spread)
                day_eod_eq[dk] = equity + pos_side * (mtm_close - pos_entry_px) * pos_qty + pos_swap_acc
            else:
                day_eod_eq[dk] = equity

        # 3) Signal evaluation at bar i close (outside Sat/Sun UTC blackout & cooldown)
        if not in_eval or pos_side != 0 or i + 1 >= n:
            continue
        if t_ms < cooldown_until_ms:
            continue
        if pepperstone.pause_weekends_utc and wknd[i]:
            continue

        sc = s_c[i]
        sr = sr60[i]
        tk = tk15[i]
        bd = b_dev[i]
        atr = atr1h[i]
        if not (isfinite(sc) and isfinite(sr) and isfinite(tk) and isfinite(bd) and isfinite(atr) and sc > 0.0):
            continue

        # Range breakout check (if enabled)
        long_brk = True
        short_brk = True
        if use_breakout:
            hp = hi_prev[i]
            lp = lo_prev[i]
            if not (isfinite(hp) and isfinite(lp)):
                continue
            long_brk = sc > hp
            short_brk = sc < lp

        # Check LONG momentum/breakout
        long_price_flow = (
            long_brk
            and (sr >= spec.min_spot_ret_60m_bps)
            and (tk >= spec.min_long_taker_15m)
            and (bd >= spec.min_basis_align_bps)
        )
        short_price_flow = (
            short_brk
            and (sr <= -spec.min_spot_ret_60m_bps)
            and (tk <= spec.max_short_taker_15m)
            and (bd <= -spec.min_basis_align_bps)
        )
        if not (long_price_flow or short_price_flow):
            continue

        # OI confirmation filter by mode
        oid = oid60[i]
        oiz = oiz60[i]
        o4 = oid4h[i]
        vr = vrat[i]
        fire_side = 0

        if spec.oi_mode == "none":
            fire_side = 1 if long_price_flow else -1
        else:
            if not (oi_fr[i] and isfinite(oid) and isfinite(oiz)):
                continue
            if spec.oi_mode == "breakout_conviction":
                if long_price_flow and (oid >= spec.long_oi_60m_min_pct) and (oiz >= spec.long_oi_z_min):
                    fire_side = 1
                elif short_price_flow:
                    flush_ok = (oid <= -spec.short_oi_flush_60m_pct) and (oiz <= -spec.short_oi_flush_z_min)
                    expand_ok = spec.short_allow_oi_expand and (oid >= spec.short_oi_expand_60m_pct) and (oiz >= spec.long_oi_z_min)
                    if flush_ok or expand_ok:
                        fire_side = -1
            elif spec.oi_mode == "impulse_asymmetric":
                if long_price_flow and (oid >= spec.long_oi_60m_min_pct) and (oiz >= spec.long_oi_z_min):
                    fire_side = 1
                elif short_price_flow and (oid <= -spec.short_oi_flush_60m_pct) and (oiz <= -spec.short_oi_flush_z_min):
                    fire_side = -1
            elif spec.oi_mode == "buildup_squeeze":
                if isfinite(o4) and isfinite(vr) and (vr <= spec.max_vol_compression_ratio):
                    if o4 >= spec.buildup_oi_4h_min_pct or oid >= spec.long_oi_60m_min_pct:
                        fire_side = 1 if long_price_flow else -1

        if fire_side != 0:
            signal_count += 1
            pending_side = fire_side
            pending_atr_pct = atr
            pending_oid = oid if isfinite(oid) else 0.0
            pending_oiz = oiz if isfinite(oiz) else 0.0
            pending_bdev = bd

    # Force close at end of window
    if pos_side != 0:
        last_idx = n - 1
        while last_idx >= 0 and (ts[last_idx] >= eval_end_ms or not isfinite(ref_c[last_idx])):
            last_idx -= 1
        if last_idx >= 0:
            rc = ref_c[last_idx]
            slip_exit = rc * slip_rate
            exit_px = (rc - half_spread - slip_exit) if pos_side == 1 else (rc + half_spread + slip_exit)
            gross_pnl = pos_side * (rc - pos_entry_mid) * pos_qty
            net_before_swap = pos_side * (exit_px - pos_entry_px) * pos_qty
            net_pnl = net_before_swap + pos_swap_acc
            equity += net_pnl
            dk = ts[last_idx] // MS_PER_DAY
            day_pnl[dk] = day_pnl.get(dk, 0.0) + net_pnl
            day_eod_eq[dk] = equity
            trades.append(
                P3Trade(
                    side=pos_side,
                    horizon_min=60,
                    entry_ts_ms=pos_entry_ts,
                    exit_ts_ms=ts[last_idx],
                    entry_px=pos_entry_px,
                    exit_px=exit_px,
                    sl_px=pos_sl_px,
                    tp_px=pos_tp_px,
                    qty_btc=pos_qty,
                    risk_budget_usd=pos_risk_budget,
                    gross_pnl_usd=gross_pnl,
                    spread_slip_usd=gross_pnl - net_before_swap,
                    swap_usd=pos_swap_acc,
                    net_pnl_usd=net_pnl,
                    r_multiple=(net_pnl / pos_risk_budget) if pos_risk_budget > 0.0 else 0.0,
                    exit_reason="EOD_CLOSE",
                    arm_oi_delta=pos_oid,
                    arm_oi_z=pos_oiz,
                    arm_basis_dev_bps=pos_bdev,
                )
            )

    sorted_days = sorted(day_eod_eq.keys())
    eod_eq_arr = np.array([day_eod_eq[d] for d in sorted_days], dtype=np.float64)
    daily_rets = np.zeros(len(sorted_days), dtype=np.float64)
    prev_eq = float(pepperstone.initial_capital_usd)
    yearly_pnl: dict[int, float] = {}
    for idx_d, dk in enumerate(sorted_days):
        eq_now = float(day_eod_eq[dk])
        daily_rets[idx_d] = ((eq_now - prev_eq) / prev_eq) if prev_eq > 0.0 else 0.0
        prev_eq = eq_now
        yr = datetime.fromtimestamp(int(dk) * 86400, tz=UTC).year
        yearly_pnl[yr] = yearly_pnl.get(yr, 0.0) + day_pnl.get(dk, 0.0)

    n_days = daily_rets.size
    if n_days >= 2:
        mean_r = float(daily_rets.mean())
        std_r = float(daily_rets.std(ddof=1))
        sharpe_ann = (math.sqrt(365.0) * mean_r / std_r) if std_r > 1e-18 else 0.0
        t_iid = (math.sqrt(n_days) * mean_r / std_r) if std_r > 1e-18 else 0.0
        t_hac = compute_newey_west_t_stat(daily_rets, maxlags=5)
        t_cons = min(t_iid, t_hac) if mean_r >= 0.0 else max(t_iid, t_hac)
        dsr = compute_deflated_sharpe_ratio(daily_rets, num_trials=num_trials)
    else:
        sharpe_ann = t_iid = t_hac = t_cons = dsr = 0.0

    max_dd = max(max_dd, compute_max_drawdown_pct(pepperstone.initial_capital_usd, eod_eq_arr))

    tc = len(trades)
    wins = sum(1 for tr in trades if tr.net_pnl_usd > 0.0)
    win_rate_pct = (100.0 * wins / tc) if tc > 0 else 0.0
    gross_wins = sum(tr.net_pnl_usd for tr in trades if tr.net_pnl_usd > 0.0)
    gross_losses = sum(abs(tr.net_pnl_usd) for tr in trades if tr.net_pnl_usd < 0.0)
    pf_trades = (gross_wins / gross_losses) if gross_losses > 1e-12 else (float("inf") if gross_wins > 1e-12 else 0.0)

    net_pnl_total = equity - pepperstone.initial_capital_usd
    expectancy_usd = (net_pnl_total / tc) if tc > 0 else 0.0
    expectancy_r = (sum(tr.r_multiple for tr in trades) / tc) if tc > 0 else 0.0
    avg_hold_min = (sum((tr.exit_ts_ms - tr.entry_ts_ms) / 60_000.0 for tr in trades) / tc) if tc > 0 else 0.0

    longs = [tr for tr in trades if tr.side == 1]
    shorts = [tr for tr in trades if tr.side == -1]
    long_pnl = sum(tr.net_pnl_usd for tr in longs)
    short_pnl = sum(tr.net_pnl_usd for tr in shorts)

    return P3EvalMetrics(
        strategy_id=spec.id,
        quote_reference=quote_reference,
        spread_usd=spread_usd,
        initial_capital_usd=pepperstone.initial_capital_usd,
        final_equity_usd=equity,
        net_pnl_usd=net_pnl_total,
        total_return_pct=(net_pnl_total / pepperstone.initial_capital_usd) * 100.0,
        sharpe_ann=sharpe_ann,
        t_stat_iid=t_iid,
        t_stat_hac=t_hac,
        t_stat_conservative=t_cons,
        deflated_sharpe_prob=dsr,
        max_dd_pct=max_dd,
        trade_count=tc,
        win_rate_pct=win_rate_pct,
        pf_trades=pf_trades,
        expectancy_usd=expectancy_usd,
        expectancy_r=expectancy_r,
        avg_hold_min=avg_hold_min,
        long_count=len(longs),
        long_win_rate_pct=(100.0 * sum(1 for tr in longs if tr.net_pnl_usd > 0.0) / len(longs)) if longs else 0.0,
        long_expectancy_usd=(long_pnl / len(longs)) if longs else 0.0,
        long_net_pnl_usd=long_pnl,
        short_count=len(shorts),
        short_win_rate_pct=(100.0 * sum(1 for tr in shorts if tr.net_pnl_usd > 0.0) / len(shorts)) if shorts else 0.0,
        short_expectancy_usd=(short_pnl / len(shorts)) if shorts else 0.0,
        short_net_pnl_usd=short_pnl,
        gross_pnl_usd=sum(tr.gross_pnl_usd for tr in trades),
        spread_slip_cost_usd=sum(tr.spread_slip_usd for tr in trades),
        swap_cost_usd=sum(tr.swap_usd for tr in trades),
        lot_floor_skips=lot_floor_skips,
        arm_count=signal_count,
        yearly_net_pnl_usd=yearly_pnl,
        trades=tuple(trades),
    )


def write_p4_scorecard(
    *,
    report_path: Path,
    json_path: Path,
    stage_title: str,
    window_label: str,
    code_sha256: str,
    bundles: list[dict[str, Any]],
) -> None:
    """Write Markdown & JSON Tier-1 Priority 4 OI-Momentum scorecard."""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [
        f"# {stage_title}",
        "",
        f"- **Evaluation Window:** `{window_label}`",
        f"- **Codebase SHA-256:** `{code_sha256[:16]}`",
        "- **Primary Truth Gate:** Spot-anchored (`quote_reference=\"spot\"`) Pepperstone CFD fills at **`$25` stress spread + `0.5 bps` slip + `-$24.17/lot` rollover swap + Sat/Sun UTC blackout**",
        "",
        "## Summary Table — Spot-Anchored Pepperstone (`$15` Base vs. `$25` Stress) & Perp Audit",
        "",
        "| Strategy | Trades (L/S) | Spot `$15` Net | Spot `$25` Net | Spot `$25` PF | Spot `$25` Sharpe | `t_cons` | DSR | MaxDD | Long Exp | Short Exp | Perp `$25` Net | Gate |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    json_payload: dict[str, Any] = {
        "stage_title": stage_title,
        "window_label": window_label,
        "code_sha256": code_sha256,
        "strategies": {},
    }

    for b in bundles:
        s15: P3EvalMetrics = b["spot_15"]
        s25: P3EvalMetrics = b["spot_25"]
        p25: P3EvalMetrics = b["perp_25"]
        gate: P3GateResult = b["gate"]
        gate_str = "**PASS**" if gate.all_passed else f"FAIL ({sum(gate.checks.values())}/{len(gate.checks)})"
        pf_s = f"{s25.pf_trades:.2f}" if math.isfinite(s25.pf_trades) else "inf"
        lines.append(
            f"| `{s25.strategy_id}` | {s25.trade_count} ({s25.long_count}/{s25.short_count}) "
            f"| ${s15.net_pnl_usd:+.2f} | ${s25.net_pnl_usd:+.2f} | {pf_s} | {s25.sharpe_ann:.2f} "
            f"| {s25.t_stat_conservative:.2f} | {s25.deflated_sharpe_prob*100:.1f}% | {s25.max_dd_pct*100:.2f}% "
            f"| ${s25.long_expectancy_usd:+.2f} | ${s25.short_expectancy_usd:+.2f} "
            f"| ${p25.net_pnl_usd:+.2f} | {gate_str} |"
        )
        json_payload["strategies"][s25.strategy_id] = {
            "spot_15": _metrics_to_dict(s15),
            "spot_25": _metrics_to_dict(s25),
            "perp_25": _metrics_to_dict(p25),
            "gate": {
                "all_passed": gate.all_passed,
                "checks": gate.checks,
                "details": gate.details,
            },
        }

    lines.extend(
        [
            "",
            "## Cost Decomposition, Sizing & Yearly Breakdown (Spot `$25` Stress)",
            "",
            "| Strategy | WinRate | Avg R | Avg Hold (m) | Gross PnL | Spread+Slip | Rollover Swap | Lot-Floor Skips | Yearly Net PnL | Failed Checks |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |",
        ]
    )
    for b in bundles:
        s25: P3EvalMetrics = b["spot_25"]
        gate: P3GateResult = b["gate"]
        yr_str = ", ".join(f"{yr}: ${val:+.2f}" for yr, val in sorted(s25.yearly_net_pnl_usd.items()))
        failed = [k for k, v in gate.checks.items() if not v]
        failed_str = ", ".join(failed) if failed else "None"
        lines.append(
            f"| `{s25.strategy_id}` | {s25.win_rate_pct:.1f}% | {s25.expectancy_r:+.3f}R | {s25.avg_hold_min:.1f}m "
            f"| ${s25.gross_pnl_usd:+.2f} | -${s25.spread_slip_cost_usd:.2f} | ${s25.swap_cost_usd:+.2f} "
            f"| {s25.lot_floor_skips} | {yr_str} | {failed_str} |"
        )

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    json_path.write_text(json.dumps(json_payload, indent=2), encoding="utf-8")


__all__ = [
    "AlignedP4Dataset",
    "P4StrategySpec",
    "P4WaveConfig",
    "build_aligned_p4_dataset",
    "evaluate_p3_tier1_gates",
    "load_p4_dataset_from_parquet",
    "run_p4_simulation",
    "write_p4_scorecard",
]
