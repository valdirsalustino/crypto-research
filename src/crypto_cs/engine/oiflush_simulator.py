"""Tier-1 causal 5m-OI + 1m Spot-anchored Pepperstone simulator for Priority 3 (OI-Flush Reclaim)."""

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
from crypto_cs.evaluation.metrics import (
    compute_deflated_sharpe_ratio,
    compute_max_drawdown_pct,
    compute_newey_west_t_stat,
)


@dataclass(frozen=True, slots=True)
class P3PepperstoneConfig:
    """Pepperstone MT5 BTCUSD CFD execution & risk parameters for Tier-1 screening."""

    initial_capital_usd: float = 1000.0
    risk_pct: float = 0.01
    min_lot: float = 0.01
    lot_step: float = 0.01
    overrun_cap: float = 1.08
    baseline_spread_usd: float = 15.0
    stress_spread_usd: float = 25.0
    slippage_bps: float = 0.5
    swap_per_lot_usd: float = -24.17
    wednesday_triple_swap: bool = True
    rollover_utc_hour: int = 22  # 00:00 UTC+2 server rollover
    pause_weekends_utc: bool = True
    oi_pub_lag_sec: int = 15
    max_oi_age_sec: int = 900


@dataclass(frozen=True, slots=True)
class P3StrategySpec:
    """Pre-registered Priority 3 OI-Flush + Basis Dislocation Reclaim hypothesis."""

    id: str
    role: str
    horizons_min: tuple[int, ...] = (15,)
    require_oi_flush: bool = True
    # Horizon-specific thresholds (15m and 60m)
    oi_flush_15m_pct: float = 0.006
    oi_flush_60m_pct: float = 0.010
    min_oi_z: float = 2.0
    spot_move_15m_bps: float = 80.0
    spot_move_60m_bps: float = 120.0
    basis_dev_15m_bps: float = 8.0
    basis_dev_60m_bps: float = 10.0
    require_retail_confirm: bool = False
    # Stage-2 Reclaim trigger
    arm_expiry_min: int = 45
    basis_reclaim_bps: float = 5.0
    basis_max_residual_bps: float = 4.0
    price_reclaim_bps: float = 20.0
    max_retrace_frac: float = 0.65
    min_long_taker_share: float = 0.52
    max_short_taker_share: float = 0.48
    # Structural barriers & exits
    sl_buffer_pct: float = 0.0010
    min_sl_pct: float = 0.0075
    max_sl_pct: float = 0.0135
    tp_r_mult: float = 2.0
    max_hold_sec: int = 14400
    cooldown_sec: int = 3600
    post_sl_cooldown_sec: int = 7200


@dataclass(frozen=True, slots=True)
class P3GateConfig:
    """Hard Tier-1 Train pass/fail gates (under $25 Spot-anchored stress spread)."""

    min_trades: int = 40
    min_pf: float = 1.30
    min_t_stat_conservative: float = 2.0
    max_dd_pct: float = 0.08
    min_side_trades: int = 10
    require_both_sides_positive: bool = True
    control_strategy_id: str = "p3_price_basis_no_oi_control"
    family_trials: int = 4


@dataclass(frozen=True, slots=True)
class P3WaveConfig:
    """Full Priority 3 Tier-1 wave configuration loaded from TOML."""

    warmup_days: int
    train_start_utc: datetime
    train_end_utc: datetime
    val_start_utc: datetime
    val_end_utc: datetime
    holdout_start_utc: datetime
    holdout_end_utc: datetime
    pepperstone: P3PepperstoneConfig
    gates: P3GateConfig
    strategies: tuple[P3StrategySpec, ...]

    @classmethod
    def from_toml(cls, path: Path | str) -> P3WaveConfig:
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)
        v = raw["vault"]
        pep = P3PepperstoneConfig(**raw["pepperstone"])
        gates = P3GateConfig(**raw["gates"])
        strats: list[P3StrategySpec] = []
        for s in raw["strategies"]:
            sd = dict(s)
            sd["horizons_min"] = tuple(int(h) for h in sd["horizons_min"])
            strats.append(P3StrategySpec(**sd))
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
            strategies=tuple(strats),
        )


@dataclass(frozen=True, slots=True)
class AlignedP3Dataset:
    """Uniform 1m UTC grid with strictly causal +15s 5m OI features and 6h EMA basis deviation."""

    open_ts_ms: np.ndarray  # int64 (N,)
    spot_open: np.ndarray
    spot_high: np.ndarray
    spot_low: np.ndarray
    spot_close: np.ndarray
    perp_open: np.ndarray
    perp_high: np.ndarray
    perp_low: np.ndarray
    perp_close: np.ndarray
    perp_taker_buy_share: np.ndarray
    basis_bps: np.ndarray
    basis_dev_bps: np.ndarray
    spot_ret_15m_bps: np.ndarray
    spot_ret_60m_bps: np.ndarray
    oi_fresh: np.ndarray  # bool (N,)
    oi_delta_15m: np.ndarray
    oi_z_15m: np.ndarray
    oi_delta_60m: np.ndarray
    oi_z_60m: np.ndarray
    retail_delta_15m: np.ndarray
    retail_delta_60m: np.ndarray
    is_weekend_utc: np.ndarray  # bool (N,)
    is_rollover_bar: np.ndarray  # bool (N,)
    is_wed_rollover: np.ndarray  # bool (N,)


@dataclass(frozen=True, slots=True)
class P3Trade:
    side: int  # +1 LONG, -1 SHORT
    horizon_min: int
    entry_ts_ms: int
    exit_ts_ms: int
    entry_px: float
    exit_px: float
    sl_px: float
    tp_px: float
    qty_btc: float
    risk_budget_usd: float
    gross_pnl_usd: float
    spread_slip_usd: float
    swap_usd: float
    net_pnl_usd: float
    r_multiple: float
    exit_reason: Literal["SL", "TP", "MAX_HOLD", "EOD_CLOSE"]
    arm_oi_delta: float
    arm_oi_z: float
    arm_basis_dev_bps: float


@dataclass(frozen=True, slots=True)
class P3EvalMetrics:
    strategy_id: str
    quote_reference: Literal["spot", "perp"]
    spread_usd: float
    initial_capital_usd: float
    final_equity_usd: float
    net_pnl_usd: float
    total_return_pct: float
    sharpe_ann: float
    t_stat_iid: float
    t_stat_hac: float
    t_stat_conservative: float
    deflated_sharpe_prob: float
    max_dd_pct: float
    trade_count: int
    win_rate_pct: float
    pf_trades: float
    expectancy_usd: float
    expectancy_r: float
    avg_hold_min: float
    long_count: int
    long_win_rate_pct: float
    long_expectancy_usd: float
    long_net_pnl_usd: float
    short_count: int
    short_win_rate_pct: float
    short_expectancy_usd: float
    short_net_pnl_usd: float
    gross_pnl_usd: float
    spread_slip_cost_usd: float
    swap_cost_usd: float
    lot_floor_skips: int
    arm_count: int
    yearly_net_pnl_usd: dict[int, float]
    trades: tuple[P3Trade, ...]


@dataclass(frozen=True, slots=True)
class P3GateResult:
    strategy_id: str
    all_passed: bool
    checks: dict[str, bool]
    details: dict[str, Any]


def _compute_causal_5m_delta_and_z(
    m_ts_ms: np.ndarray,
    values: np.ndarray,
    horizon_min: int,
    z_window_bars: int = 864,  # 72h * 12 bars/h
    min_valid_bars: int = 144,  # 12h minimum warmup
) -> tuple[np.ndarray, np.ndarray]:
    """Compute strictly causal percentage delta over `horizon_min` and prior-only rolling Z-score."""
    n = m_ts_ms.size
    delta = np.full(n, np.nan, dtype=np.float64)
    z_score = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return delta, z_score

    target_lag_ms = horizon_min * MS_PER_1M
    prev_idxs = np.searchsorted(m_ts_ms, m_ts_ms - target_lag_ms, side="left")
    for k in range(n):
        p = int(prev_idxs[k])
        if p < k and abs((int(m_ts_ms[k]) - int(m_ts_ms[p])) - target_lag_ms) <= 10_000:
            v_now = float(values[k])
            v_prev = float(values[p])
            if math.isfinite(v_now) and math.isfinite(v_prev) and v_prev > 0.0:
                delta[k] = (v_now - v_prev) / v_prev

    # Strictly prior-only [k - z_window_bars, k) rolling mean/std via prefix sums
    valid = np.isfinite(delta).astype(np.int64)
    safe_d = np.where(np.isfinite(delta), delta, 0.0)
    cs_cnt = np.concatenate(([0], np.cumsum(valid)))
    cs_sum = np.concatenate(([0.0], np.cumsum(safe_d)))
    cs_sq = np.concatenate(([0.0], np.cumsum(safe_d * safe_d)))

    for k in range(n):
        if not math.isfinite(delta[k]):
            continue
        lo = max(0, k - z_window_bars)
        cnt = int(cs_cnt[k] - cs_cnt[lo])
        if cnt < min_valid_bars:
            continue
        s1 = float(cs_sum[k] - cs_sum[lo])
        s2 = float(cs_sq[k] - cs_sq[lo])
        mean = s1 / cnt
        var = max(0.0, (s2 / cnt) - (mean * mean))
        std = math.sqrt(var)
        if std > 1e-12:
            z_score[k] = (float(delta[k]) - mean) / std
    return delta, z_score


def _compute_causal_5m_diff(
    m_ts_ms: np.ndarray,
    values: np.ndarray,
    horizon_min: int,
) -> np.ndarray:
    """Compute strictly causal level difference `v[t] - v[t - horizon_min]` on 5m metrics."""
    n = m_ts_ms.size
    diff = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return diff
    target_lag_ms = horizon_min * MS_PER_1M
    prev_idxs = np.searchsorted(m_ts_ms, m_ts_ms - target_lag_ms, side="left")
    for k in range(n):
        p = int(prev_idxs[k])
        if p < k and abs((int(m_ts_ms[k]) - int(m_ts_ms[p])) - target_lag_ms) <= 10_000:
            v_now = float(values[k])
            v_prev = float(values[p])
            if math.isfinite(v_now) and math.isfinite(v_prev):
                diff[k] = v_now - v_prev
    return diff


def build_aligned_p3_dataset(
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
    metrics_retail_ls: np.ndarray,
    start_ts_ms: int,
    end_ts_ms: int,
    oi_pub_lag_sec: int = 15,
    max_oi_age_sec: int = 900,
    rollover_utc_hour: int = 22,
    basis_ema_bars: int = 360,
) -> AlignedP3Dataset:
    """Build uniform 1m UTC grid with strictly causal +15s 5m OI join and 6h basis EMA."""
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

    with np.errstate(divide="ignore", invalid="ignore"):
        taker_share = np.where((p_qv > 0.0) & np.isfinite(p_tbq), p_tbq / p_qv, np.nan)
        basis_bps = np.where((s_c > 0.0) & np.isfinite(p_c) & np.isfinite(s_c), ((p_c - s_c) / s_c) * 1e4, np.nan)

    # Causal 6h EMA of basis_bps
    basis_dev = np.full(n, np.nan, dtype=np.float64)
    alpha = 2.0 / (float(basis_ema_bars) + 1.0)
    ema = float("nan")
    b_list = basis_bps.tolist()
    dev_list = [float("nan")] * n
    for i in range(n):
        b = b_list[i]
        if math.isfinite(b):
            if not math.isfinite(ema):
                ema = b
            else:
                ema = alpha * b + (1.0 - alpha) * ema
            dev_list[i] = b - ema
    basis_dev = np.array(dev_list, dtype=np.float64)

    # Causal 15m and 60m Spot returns (bps)
    spot_ret_15m = np.full(n, np.nan, dtype=np.float64)
    spot_ret_60m = np.full(n, np.nan, dtype=np.float64)
    if n > 15:
        with np.errstate(divide="ignore", invalid="ignore"):
            spot_ret_15m[15:] = ((s_c[15:] / s_c[:-15]) - 1.0) * 1e4
    if n > 60:
        with np.errstate(divide="ignore", invalid="ignore"):
            spot_ret_60m[60:] = ((s_c[60:] / s_c[:-60]) - 1.0) * 1e4

    # Strictly causal 5m OI features computed on the 5m metrics timeline, then mapped with +15s lag
    m_d15, m_z15 = _compute_causal_5m_delta_and_z(metrics_ts_ms, metrics_oi_btc, horizon_min=15)
    m_d60, m_z60 = _compute_causal_5m_delta_and_z(metrics_ts_ms, metrics_oi_btc, horizon_min=60)
    m_rd15 = _compute_causal_5m_diff(metrics_ts_ms, metrics_retail_ls, horizon_min=15)
    m_rd60 = _compute_causal_5m_diff(metrics_ts_ms, metrics_retail_ls, horizon_min=60)

    oi_fresh = np.zeros(n, dtype=np.bool_)
    oi_d15 = np.full(n, np.nan, dtype=np.float64)
    oi_z15 = np.full(n, np.nan, dtype=np.float64)
    oi_d60 = np.full(n, np.nan, dtype=np.float64)
    oi_z60 = np.full(n, np.nan, dtype=np.float64)
    r_d15 = np.full(n, np.nan, dtype=np.float64)
    r_d60 = np.full(n, np.nan, dtype=np.float64)

    if metrics_ts_ms.size > 0 and n > 0:
        # Bar i completes at open_ts[i] + 60_000; metrics snapshot m_ts becomes available at m_ts + lag_ms
        avail_ms = metrics_ts_ms + int(oi_pub_lag_sec) * 1000
        decision_ts = open_ts + MS_PER_1M
        m_idx = np.searchsorted(avail_ms, decision_ts, side="right") - 1
        valid_m = m_idx >= 0
        safe_idx = np.maximum(m_idx, 0)
        age_sec = (decision_ts - metrics_ts_ms[safe_idx]) / 1000.0
        fresh_mask = valid_m & (age_sec >= 0.0) & (age_sec <= float(max_oi_age_sec)) & np.isfinite(metrics_oi_btc[safe_idx]) & (metrics_oi_btc[safe_idx] > 0.0)
        oi_fresh = fresh_mask
        oi_d15 = np.where(fresh_mask, m_d15[safe_idx], np.nan)
        oi_z15 = np.where(fresh_mask, m_z15[safe_idx], np.nan)
        oi_d60 = np.where(fresh_mask, m_d60[safe_idx], np.nan)
        oi_z60 = np.where(fresh_mask, m_z60[safe_idx], np.nan)
        r_d15 = np.where(fresh_mask, m_rd15[safe_idx], np.nan)
        r_d60 = np.where(fresh_mask, m_rd60[safe_idx], np.nan)

    # UTC weekday (1970-01-01 was Thursday = 3; Monday = 0, Saturday = 5, Sunday = 6)
    day_idx = open_ts // MS_PER_DAY
    weekday = (day_idx + 3) % 7
    is_weekend = weekday >= 5
    minute_of_day = ((open_ts % MS_PER_DAY) // MS_PER_1M).astype(np.int64)
    rollover_min = int(rollover_utc_hour) * 60
    is_rollover = minute_of_day == rollover_min
    is_wed_rollover = is_rollover & (weekday == 2)

    return AlignedP3Dataset(
        open_ts_ms=open_ts,
        spot_open=s_o,
        spot_high=s_h,
        spot_low=s_l,
        spot_close=s_c,
        perp_open=p_o,
        perp_high=p_h,
        perp_low=p_l,
        perp_close=p_c,
        perp_taker_buy_share=taker_share,
        basis_bps=basis_bps,
        basis_dev_bps=basis_dev,
        spot_ret_15m_bps=spot_ret_15m,
        spot_ret_60m_bps=spot_ret_60m,
        oi_fresh=oi_fresh,
        oi_delta_15m=oi_d15,
        oi_z_15m=oi_z15,
        oi_delta_60m=oi_d60,
        oi_z_60m=oi_z60,
        retail_delta_15m=r_d15,
        retail_delta_60m=r_d60,
        is_weekend_utc=is_weekend,
        is_rollover_bar=is_rollover,
        is_wed_rollover=is_wed_rollover,
    )


def load_p3_dataset_from_parquet(
    *,
    data_root: Path,
    symbol: str,
    eval_start_utc: datetime,
    eval_end_utc: datetime,
    warmup_days: int = 5,
    pepperstone: P3PepperstoneConfig | None = None,
) -> AlignedP3Dataset:
    """Load curated Parquet files from `data/curated/p3_oiflush/<symbol>/` and build causal 1m dataset."""
    pep = pepperstone or P3PepperstoneConfig()
    cdir = data_root / "curated" / "p3_oiflush" / symbol
    warmup_start_ms = int((eval_start_utc - timedelta(days=warmup_days)).timestamp() * 1000)
    end_ms = int(eval_end_utc.timestamp() * 1000)
    # Load 4 extra days of metrics before warmup_start so 72h OI Z-score is warm from bar 0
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

    return build_aligned_p3_dataset(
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
        metrics_retail_ls=met_t["count_long_short_ratio"].to_numpy(zero_copy_only=False)[m_mask],
        start_ts_ms=warmup_start_ms,
        end_ts_ms=end_ms,
        oi_pub_lag_sec=pep.oi_pub_lag_sec,
        max_oi_age_sec=pep.max_oi_age_sec,
        rollover_utc_hour=pep.rollover_utc_hour,
    )


def _compute_mt5_lot(
    equity_usd: float,
    entry_px: float,
    sl_pct: float,
    pep: P3PepperstoneConfig,
) -> tuple[float, float]:
    """Mirror PepperstoneScalpingEA.mq5 ComputeTradeVolume() with 0.01-lot floor & 1.08x overrun cap."""
    risk_budget = equity_usd * pep.risk_pct
    risk_per_btc = entry_px * sl_pct
    if risk_budget <= 0.0 or risk_per_btc <= 0.0:
        return 0.0, risk_budget
    raw_qty = risk_budget / risk_per_btc
    steps = math.floor(raw_qty / pep.lot_step)
    qty = steps * pep.lot_step
    if qty < pep.min_lot:
        min_risk = pep.min_lot * risk_per_btc
        if min_risk <= risk_budget * pep.overrun_cap:
            return pep.min_lot, risk_budget
        return 0.0, risk_budget
    return round(qty, 8), risk_budget


def run_p3_simulation(
    *,
    dataset: AlignedP3Dataset,
    spec: P3StrategySpec,
    pepperstone: P3PepperstoneConfig,
    eval_start_utc: datetime,
    eval_end_utc: datetime,
    spread_usd: float,
    quote_reference: Literal["spot", "perp"] = "spot",
    num_trials: int = 4,
) -> P3EvalMetrics:
    """Run strictly causal Tier-1 ARM -> RECLAIM simulation on 1m bars with Pepperstone CFD friction."""
    eval_start_ms = int(eval_start_utc.timestamp() * 1000)
    eval_end_ms = int(eval_end_utc.timestamp() * 1000)

    ts = dataset.open_ts_ms.tolist()
    n = len(ts)
    if n < 2:
        raise ValueError("AlignedP3Dataset is empty or too short.")

    # Reference quotes for Pepperstone CFD execution: "spot" (primary truth) or "perp" (diagnostic)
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

    # Signal features ALWAYS read Spot + Perp basis + base-BTC OI identically
    s_o = dataset.spot_open.tolist()
    s_h = dataset.spot_high.tolist()
    s_l = dataset.spot_low.tolist()
    s_c = dataset.spot_close.tolist()
    b_dev = dataset.basis_dev_bps.tolist()
    sr15 = dataset.spot_ret_15m_bps.tolist()
    sr60 = dataset.spot_ret_60m_bps.tolist()
    oi_fr = dataset.oi_fresh.tolist()
    oid15 = dataset.oi_delta_15m.tolist()
    oiz15 = dataset.oi_z_15m.tolist()
    oid60 = dataset.oi_delta_60m.tolist()
    oiz60 = dataset.oi_z_60m.tolist()
    rd15 = dataset.retail_delta_15m.tolist()
    rd60 = dataset.retail_delta_60m.tolist()
    tkr = dataset.perp_taker_buy_share.tolist()
    wknd = dataset.is_weekend_utc.tolist()
    roll = dataset.is_rollover_bar.tolist()
    wed_roll = dataset.is_wed_rollover.tolist()

    half_spread = spread_usd * 0.5
    slip_rate = pepperstone.slippage_bps * 1e-4
    use_15 = 15 in spec.horizons_min
    use_60 = 60 in spec.horizons_min
    max_hold_ms = spec.max_hold_sec * 1000
    cd_ms = spec.cooldown_sec * 1000
    sl_cd_ms = spec.post_sl_cooldown_sec * 1000

    equity = float(pepperstone.initial_capital_usd)
    peak_equity = equity
    max_dd = 0.0

    # Daily equity tracking for Sharpe / HAC t-stat / DSR
    day_eod_eq: dict[int, float] = {}
    day_pnl: dict[int, float] = {}

    # Position state
    pos_side = 0  # +1 LONG, -1 SHORT, 0 FLAT
    pos_qty = 0.0
    pos_entry_px = 0.0
    pos_entry_mid = 0.0
    pos_entry_ts = 0
    pos_sl_px = 0.0
    pos_tp_px = 0.0
    pos_risk_budget = 0.0
    pos_swap_acc = 0.0
    pos_horizon = 0
    pos_arm_oid = 0.0
    pos_arm_oiz = 0.0
    pos_arm_bdev = 0.0

    # Pending entry decided at bar i close -> fills at bar i+1 open
    pending_side = 0
    pending_extremum = 0.0
    pending_horizon = 0
    pending_oid = 0.0
    pending_oiz = 0.0
    pending_bdev = 0.0

    # ARM state
    arm_side = 0
    arm_extremum = 0.0
    arm_start_spot = 0.0
    arm_basis_ext = 0.0
    arm_expiry_idx = -1
    arm_horizon = 0
    arm_oid = 0.0
    arm_oiz = 0.0

    cooldown_until_ms = 0
    lot_floor_skips = 0
    arm_count = 0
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
                if pending_side == 1:
                    entry_px = ro + half_spread + slip_entry
                    raw_sl = ((entry_px - pending_extremum) / entry_px) + spec.sl_buffer_pct
                else:
                    entry_px = ro - half_spread - slip_entry
                    raw_sl = ((pending_extremum - entry_px) / entry_px) + spec.sl_buffer_pct
                sl_pct = min(spec.max_sl_pct, max(spec.min_sl_pct, raw_sl))
                qty, risk_budget = _compute_mt5_lot(equity, entry_px, sl_pct, pepperstone)
                if qty > 0.0:
                    pos_side = pending_side
                    pos_qty = qty
                    pos_entry_px = entry_px
                    pos_entry_mid = ro
                    pos_entry_ts = t_ms
                    pos_risk_budget = risk_budget
                    pos_swap_acc = 0.0
                    pos_horizon = pending_horizon
                    pos_arm_oid = pending_oid
                    pos_arm_oiz = pending_oiz
                    pos_arm_bdev = pending_bdev
                    if pos_side == 1:
                        pos_sl_px = entry_px * (1.0 - sl_pct)
                        pos_tp_px = entry_px * (1.0 + spec.tp_r_mult * sl_pct)
                    else:
                        pos_sl_px = entry_px * (1.0 + sl_pct)
                        pos_tp_px = entry_px * (1.0 - spec.tp_r_mult * sl_pct)
                else:
                    lot_floor_skips += 1
            pending_side = 0

        # 2) Manage open position on bar i (rollover swap + intrabar SL/TP + MaxHold)
        if pos_side != 0 and ref_valid:
            # Pepperstone 00:00 UTC+2 rollover swap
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
                sl_hit = bid_low <= pos_sl_px
                tp_hit = bid_high >= pos_tp_px
                if sl_hit:
                    # Conservative intrabar tie-break: SL always wins if both touched
                    exit_reason = "SL"
                    exit_px = pos_sl_px - (pos_sl_px * slip_rate)
                    exit_mid = pos_sl_px + half_spread
                elif tp_hit:
                    exit_reason = "TP"
                    exit_px = pos_tp_px - (pos_tp_px * slip_rate)
                    exit_mid = pos_tp_px + half_spread
                elif (t_ms - pos_entry_ts) >= max_hold_ms:
                    exit_reason = "MAX_HOLD"
                    exit_px = rc - half_spread - slip_exit
                    exit_mid = rc
            else:
                ask_high = rh + half_spread
                ask_low = rl + half_spread
                sl_hit = ask_high >= pos_sl_px
                tp_hit = ask_low <= pos_tp_px
                if sl_hit:
                    exit_reason = "SL"
                    exit_px = pos_sl_px + (pos_sl_px * slip_rate)
                    exit_mid = pos_sl_px - half_spread
                elif tp_hit:
                    exit_reason = "TP"
                    exit_px = pos_tp_px + (pos_tp_px * slip_rate)
                    exit_mid = pos_tp_px - half_spread
                elif (t_ms - pos_entry_ts) >= max_hold_ms:
                    exit_reason = "MAX_HOLD"
                    exit_px = rc + half_spread + slip_exit
                    exit_mid = rc

            # Mark-to-market intrabar adverse equity check before exit
            if exit_reason is None:
                mtm_px = (rl - half_spread) if pos_side == 1 else (rh + half_spread)
                unrl = pos_side * (mtm_px - pos_entry_px) * pos_qty + pos_swap_acc
                mtm_eq = equity + unrl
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
                        horizon_min=pos_horizon,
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
                        arm_oi_delta=pos_arm_oid,
                        arm_oi_z=pos_arm_oiz,
                        arm_basis_dev_bps=pos_arm_bdev,
                    )
                )
                cooldown_until_ms = t_ms + (sl_cd_ms if exit_reason == "SL" else cd_ms)
                pos_side = 0
                pos_qty = 0.0
                arm_side = 0

        # Record end-of-bar daily equity snapshot inside eval window
        if in_eval:
            dk = t_ms // MS_PER_DAY
            if pos_side != 0 and ref_valid:
                mtm_close = (rc - half_spread) if pos_side == 1 else (rc + half_spread)
                day_eod_eq[dk] = equity + pos_side * (mtm_close - pos_entry_px) * pos_qty + pos_swap_acc
            else:
                day_eod_eq[dk] = equity

        # 3) Signal state machine at bar i close (only if flat and not on last bar)
        if not in_eval or pos_side != 0 or i + 1 >= n:
            continue
        if t_ms < cooldown_until_ms:
            arm_side = 0
            continue

        sc = s_c[i]
        so = s_o[i]
        sh = s_h[i]
        sl = s_l[i]
        bd = b_dev[i]
        tk = tkr[i]
        if not (isfinite(sc) and isfinite(so) and isfinite(sh) and isfinite(sl) and isfinite(bd) and sc > 0.0):
            continue

        # Expire stale arm
        if arm_side != 0 and i > arm_expiry_idx:
            arm_side = 0

        # Continual extremum update while armed
        if arm_side == 1:
            if sl < arm_extremum:
                arm_extremum = sl
            if bd < arm_basis_ext:
                arm_basis_ext = bd
        elif arm_side == -1:
            if sh > arm_extremum:
                arm_extremum = sh
            if bd > arm_basis_ext:
                arm_basis_ext = bd

        # Stage 1: ARM detection (when not currently armed)
        if arm_side == 0:
            triggered_side = 0
            trig_h = 0
            trig_oid = 0.0
            trig_oiz = 0.0

            # Check configured horizons (15m, 60m)
            for h_min in spec.horizons_min:
                if h_min == 15 and use_15:
                    s_ret = sr15[i]
                    oid = oid15[i]
                    oiz = oiz15[i]
                    r_d = rd15[i]
                    min_mv = spec.spot_move_15m_bps
                    min_bd = spec.basis_dev_15m_bps
                    min_oi = spec.oi_flush_15m_pct
                elif h_min == 60 and use_60:
                    s_ret = sr60[i]
                    oid = oid60[i]
                    oiz = oiz60[i]
                    r_d = rd60[i]
                    min_mv = spec.spot_move_60m_bps
                    min_bd = spec.basis_dev_60m_bps
                    min_oi = spec.oi_flush_60m_pct
                else:
                    continue

                if not isfinite(s_ret):
                    continue

                if spec.require_oi_flush:
                    if not (oi_fr[i] and isfinite(oid) and isfinite(oiz)):
                        continue
                    if not (oid <= -min_oi and oiz <= -spec.min_oi_z):
                        continue

                # LONG flush arm (price crash + Perp discount + OI flush)
                if s_ret <= -min_mv and bd <= -min_bd:
                    if spec.require_retail_confirm and not (isfinite(r_d) and r_d < 0.0):
                        continue
                    triggered_side = 1
                    trig_h = h_min
                    trig_oid = oid if isfinite(oid) else 0.0
                    trig_oiz = oiz if isfinite(oiz) else 0.0
                    break

                # SHORT flush arm (price squeeze + Perp premium + OI flush)
                if s_ret >= min_mv and bd >= min_bd:
                    if spec.require_retail_confirm and not (isfinite(r_d) and r_d > 0.0):
                        continue
                    triggered_side = -1
                    trig_h = h_min
                    trig_oid = oid if isfinite(oid) else 0.0
                    trig_oiz = oiz if isfinite(oiz) else 0.0
                    break

            if triggered_side != 0:
                arm_side = triggered_side
                arm_horizon = trig_h
                arm_oid = trig_oid
                arm_oiz = trig_oiz
                arm_basis_ext = bd
                arm_expiry_idx = i + spec.arm_expiry_min
                lo_idx = max(0, i - 2)
                if arm_side == 1:
                    arm_extremum = min(x for x in s_l[lo_idx : i + 1] if isfinite(x))
                else:
                    arm_extremum = max(x for x in s_h[lo_idx : i + 1] if isfinite(x))
                start_idx = max(0, i - trig_h)
                arm_start_spot = s_c[start_idx] if isfinite(s_c[start_idx]) else sc
                arm_count += 1
                # Do NOT fire on the exact same bar as initial arming; wait for reclaim on subsequent bars
                continue

        # Stage 2: FIRE confirmation (strictly after arming, outside Sat/Sun UTC blackout)
        if arm_side != 0 and (not pepperstone.pause_weekends_utc or not wknd[i]):
            if not isfinite(tk):
                continue
            if arm_side == 1:
                basis_ok = (bd >= arm_basis_ext + spec.basis_reclaim_bps) and (bd >= -spec.basis_max_residual_bps)
                rebound_bps = ((sc / arm_extremum) - 1.0) * 1e4 if arm_extremum > 0.0 else 0.0
                drop_span = arm_start_spot - arm_extremum
                retrace_frac = ((sc - arm_extremum) / drop_span) if drop_span > 1e-9 else 1.0
                px_ok = (rebound_bps >= spec.price_reclaim_bps) and (retrace_frac < spec.max_retrace_frac)
                hygiene_ok = (tk >= spec.min_long_taker_share) and (sc > so)
                if basis_ok and px_ok and hygiene_ok:
                    pending_side = 1
                    pending_extremum = arm_extremum
                    pending_horizon = arm_horizon
                    pending_oid = arm_oid
                    pending_oiz = arm_oiz
                    pending_bdev = arm_basis_ext
                    arm_side = 0
            elif arm_side == -1:
                basis_ok = (bd <= arm_basis_ext - spec.basis_reclaim_bps) and (bd <= spec.basis_max_residual_bps)
                pullback_bps = ((arm_extremum / sc) - 1.0) * 1e4 if sc > 0.0 else 0.0
                rise_span = arm_extremum - arm_start_spot
                retrace_frac = ((arm_extremum - sc) / rise_span) if rise_span > 1e-9 else 1.0
                px_ok = (pullback_bps >= spec.price_reclaim_bps) and (retrace_frac < spec.max_retrace_frac)
                hygiene_ok = (tk <= spec.max_short_taker_share) and (sc < so)
                if basis_ok and px_ok and hygiene_ok:
                    pending_side = -1
                    pending_extremum = arm_extremum
                    pending_horizon = arm_horizon
                    pending_oid = arm_oid
                    pending_oiz = arm_oiz
                    pending_bdev = arm_basis_ext
                    arm_side = 0

    # Force close any open position at end of evaluation window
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
                    horizon_min=pos_horizon,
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
                    arm_oi_delta=pos_arm_oid,
                    arm_oi_z=pos_arm_oiz,
                    arm_basis_dev_bps=pos_arm_bdev,
                )
            )

    # Aggregate daily returns across all calendar days in evaluation window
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

    # Ensure max_dd reflects at least the daily EOD drawdown too
    max_dd = max(max_dd, compute_max_drawdown_pct(pepperstone.initial_capital_usd, eod_eq_arr))

    # Trade-level breakdown
    tc = len(trades)
    wins = sum(1 for tr in trades if tr.net_pnl_usd > 0.0)
    win_rate_pct = (100.0 * wins / tc) if tc > 0 else 0.0
    gross_wins = sum(tr.net_pnl_usd for tr in trades if tr.net_pnl_usd > 0.0)
    gross_losses = sum(abs(tr.net_pnl_usd) for tr in trades if tr.net_pnl_usd < 0.0)
    if gross_losses > 1e-12:
        pf_trades = gross_wins / gross_losses
    elif gross_wins > 1e-12:
        pf_trades = float("inf")
    else:
        pf_trades = 0.0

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
        arm_count=arm_count,
        yearly_net_pnl_usd=yearly_pnl,
        trades=tuple(trades),
    )


def evaluate_p3_tier1_gates(
    *,
    stress_spot_metrics: P3EvalMetrics,
    control_stress_spot_metrics: P3EvalMetrics | None,
    gates: P3GateConfig,
) -> P3GateResult:
    """Evaluate hard Tier-1 Spot-anchored $25-spread kill gates."""
    m = stress_spot_metrics
    checks: dict[str, bool] = {
        "min_trades": m.trade_count >= gates.min_trades,
        "min_pf_stress25": m.pf_trades >= gates.min_pf,
        "min_t_stat_stress25": m.t_stat_conservative >= gates.min_t_stat_conservative,
        "max_dd_stress25": m.max_dd_pct <= gates.max_dd_pct,
        "long_positive_expectancy": (
            (m.long_count >= gates.min_side_trades and m.long_expectancy_usd > 0.0)
            if gates.require_both_sides_positive
            else True
        ),
        "short_positive_expectancy": (
            (m.short_count >= gates.min_side_trades and m.short_expectancy_usd > 0.0)
            if gates.require_both_sides_positive
            else True
        ),
    }
    if control_stress_spot_metrics is not None and m.strategy_id != control_stress_spot_metrics.strategy_id:
        c = control_stress_spot_metrics
        checks["beats_no_oi_control"] = (
            m.net_pnl_usd > c.net_pnl_usd
            and m.pf_trades > c.pf_trades
            and m.sharpe_ann > c.sharpe_ann
        )
    else:
        checks["beats_no_oi_control"] = False

    return P3GateResult(
        strategy_id=m.strategy_id,
        all_passed=all(checks.values()),
        checks=checks,
        details={
            "trade_count": m.trade_count,
            "pf_trades": m.pf_trades,
            "sharpe_ann": m.sharpe_ann,
            "t_stat_conservative": m.t_stat_conservative,
            "max_dd_pct": m.max_dd_pct,
            "long_count": m.long_count,
            "long_expectancy_usd": m.long_expectancy_usd,
            "short_count": m.short_count,
            "short_expectancy_usd": m.short_expectancy_usd,
            "net_pnl_usd": m.net_pnl_usd,
        },
    )


def write_p3_tier1_scorecard(
    *,
    report_path: Path,
    json_path: Path,
    stage_title: str,
    window_label: str,
    code_sha256: str,
    bundles: list[dict[str, Any]],
) -> None:
    """Write Markdown & JSON Tier-1 Priority 3 scorecard comparing Spot-anchored vs Perp-anchored fills."""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = [
        f"# {stage_title}",
        "",
        f"- **Evaluation Window:** `{window_label}`",
        f"- **Codebase SHA-256:** `{code_sha256[:16]}`",
        "- **Primary Truth Gate:** Spot-anchored (`quote_reference=\"spot\"`) Pepperstone CFD fills at **`$25` stress spread + `0.5 bps` slip + `-$24.17/lot` rollover swap + Sat/Sun UTC blackout**",
        "- **Diagnostic Audit:** Perp-anchored (`quote_reference=\"perp\"`) column exposes any phantom Perp-only wick snapback.",
        "",
        "## Summary Table — Spot-Anchored Pepperstone (`$15` Base vs. `$25` Stress) & Perp-Wick Audit",
        "",
        "| Strategy | Trades (L/S) | Arms | Spot `$15` Net | Spot `$25` Net | Spot `$25` PF | Spot `$25` Sharpe | Spot `$25` t_cons | Spot `$25` MaxDD | Long Exp | Short Exp | Perp `$25` Net *(Phantom Check)* | Gate |",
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
            f"| `{s25.strategy_id}` | {s25.trade_count} ({s25.long_count}/{s25.short_count}) | {s25.arm_count} "
            f"| ${s15.net_pnl_usd:+.2f} | ${s25.net_pnl_usd:+.2f} | {pf_s} | {s25.sharpe_ann:.2f} "
            f"| {s25.t_stat_conservative:.2f} | {s25.max_dd_pct*100:.2f}% "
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


def _metrics_to_dict(m: P3EvalMetrics) -> dict[str, Any]:
    return {
        "strategy_id": m.strategy_id,
        "quote_reference": m.quote_reference,
        "spread_usd": m.spread_usd,
        "initial_capital_usd": m.initial_capital_usd,
        "final_equity_usd": m.final_equity_usd,
        "net_pnl_usd": m.net_pnl_usd,
        "total_return_pct": m.total_return_pct,
        "sharpe_ann": m.sharpe_ann,
        "t_stat_iid": m.t_stat_iid,
        "t_stat_hac": m.t_stat_hac,
        "t_stat_conservative": m.t_stat_conservative,
        "deflated_sharpe_prob": m.deflated_sharpe_prob,
        "max_dd_pct": m.max_dd_pct,
        "trade_count": m.trade_count,
        "win_rate_pct": m.win_rate_pct,
        "pf_trades": m.pf_trades if math.isfinite(m.pf_trades) else 999.0,
        "expectancy_usd": m.expectancy_usd,
        "expectancy_r": m.expectancy_r,
        "avg_hold_min": m.avg_hold_min,
        "long_count": m.long_count,
        "long_win_rate_pct": m.long_win_rate_pct,
        "long_expectancy_usd": m.long_expectancy_usd,
        "long_net_pnl_usd": m.long_net_pnl_usd,
        "short_count": m.short_count,
        "short_win_rate_pct": m.short_win_rate_pct,
        "short_expectancy_usd": m.short_expectancy_usd,
        "short_net_pnl_usd": m.short_net_pnl_usd,
        "gross_pnl_usd": m.gross_pnl_usd,
        "spread_slip_cost_usd": m.spread_slip_cost_usd,
        "swap_cost_usd": m.swap_cost_usd,
        "lot_floor_skips": m.lot_floor_skips,
        "arm_count": m.arm_count,
        "yearly_net_pnl_usd": {str(k): v for k, v in sorted(m.yearly_net_pnl_usd.items())},
    }
