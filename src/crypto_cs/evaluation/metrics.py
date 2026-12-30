"""Exact performance metrics: 365-day Sharpe, daily PF, 4h MaxDD, HAC/IID t-stat, BTC corr."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np
from scipy.stats import kurtosis, norm, skew

from crypto_cs.data.portal import AlignedPanel
from crypto_cs.data.schemas import MS_PER_DAY
from crypto_cs.engine.simulator import SimulationResult


@dataclass(frozen=True, slots=True)
class DailySeries:
    day_keys: np.ndarray  # int64 UTC epoch day index
    dates_iso: tuple[str, ...]
    years: np.ndarray  # int32 UTC calendar year
    eod_equity_usd: np.ndarray
    daily_pnl_usd: np.ndarray
    daily_returns: np.ndarray


@dataclass(frozen=True, slots=True)
class PerformanceMetrics:
    strategy_id: str
    friction_name: str
    ablate_funding_pnl: bool
    initial_capital_usd: float
    final_equity_usd: float
    total_return_pct: float
    cagr_pct: float
    sharpe_ann: float
    pf_daily: float
    max_dd_4h_pct: float
    t_stat_iid: float
    t_stat_hac: float
    t_stat_conservative: float
    deflated_sharpe_prob: float
    dsr_num_trials: int
    corr_daily_pnl_btc: float
    corr_daily_ret_btc: float
    # Mandatory PnL decomposition
    price_pnl_usd: float
    funding_pnl_usd: float
    fee_cost_usd: float
    slippage_cost_usd: float
    net_pnl_usd: float
    annualized_turnover_x: float
    # Yearly net PnL & sizing/risk diagnostics
    yearly_net_pnl_usd: dict[int, float]
    max_abs_net_exposure_pct: float
    mean_gross_exposure_x: float
    rebalance_count: int
    orders_executed: int
    skipped_deadband_count: int
    skipped_min_notional_count: int
    reduce_only_small_exits: int
    delist_event_count: int
    liquidation_event_count: int
    min_margin_buffer_ratio: float
    num_days: int


def aggregate_utc_daily(result: SimulationResult) -> DailySeries:
    """Aggregate 4h SimulationResult into UTC daily PnL, EOD equity, and simple returns."""
    if result.open_ts_ms.size == 0:
        return DailySeries(
            day_keys=np.array([], dtype=np.int64),
            dates_iso=(),
            years=np.array([], dtype=np.int32),
            eod_equity_usd=np.array([], dtype=np.float64),
            daily_pnl_usd=np.array([], dtype=np.float64),
            daily_returns=np.array([], dtype=np.float64),
        )

    bar_days = result.open_ts_ms // MS_PER_DAY
    unique_days, first_idxs = np.unique(bar_days, return_index=True)
    n_days = unique_days.size
    eod_eq = np.empty(n_days, dtype=np.float64)
    day_pnl = np.empty(n_days, dtype=np.float64)
    day_ret = np.empty(n_days, dtype=np.float64)
    years = np.empty(n_days, dtype=np.int32)
    dates_iso: list[str] = []

    prev_eq = float(result.initial_capital_usd)
    for d_i in range(n_days):
        lo = int(first_idxs[d_i])
        hi = int(first_idxs[d_i + 1]) if d_i + 1 < n_days else int(bar_days.size)
        pnl_d = float(result.net_pnl_usd[lo:hi].sum())
        eq_d = float(result.equity_usd[hi - 1])
        day_pnl[d_i] = pnl_d
        eod_eq[d_i] = eq_d
        day_ret[d_i] = (pnl_d / prev_eq) if prev_eq > 0.0 else 0.0
        prev_eq = eq_d
        dt = datetime.fromtimestamp(int(unique_days[d_i]) * 86400, tz=UTC)
        years[d_i] = dt.year
        dates_iso.append(dt.strftime("%Y-%m-%d"))

    return DailySeries(
        day_keys=unique_days,
        dates_iso=tuple(dates_iso),
        years=years,
        eod_equity_usd=eod_eq,
        daily_pnl_usd=day_pnl,
        daily_returns=day_ret,
    )


def extract_btc_daily_returns(panel: AlignedPanel, symbol: str = "BTCUSDT") -> dict[int, float]:
    """Return mapping `utc_day_key -> daily close-to-close simple return` for BTCUSDT."""
    if symbol not in panel.symbols:
        return {}
    s_idx = panel.symbol_index(symbol)
    bar_days = panel.open_ts_ms // MS_PER_DAY
    unique_days, first_idxs = np.unique(bar_days, return_index=True)

    eod_closes: list[tuple[int, float]] = []
    for d_i in range(unique_days.size):
        hi = int(first_idxs[d_i + 1]) if d_i + 1 < unique_days.size else int(bar_days.size)
        c_val = float(panel.close[hi - 1, s_idx])
        if math.isfinite(c_val) and c_val > 0.0:
            eod_closes.append((int(unique_days[d_i]), c_val))

    out: dict[int, float] = {}
    for i in range(1, len(eod_closes)):
        dk_prev, c_prev = eod_closes[i - 1]
        dk_cur, c_cur = eod_closes[i]
        if dk_cur == dk_prev + 1 and c_prev > 0.0:
            out[dk_cur] = (c_cur / c_prev) - 1.0
    return out


def compute_newey_west_t_stat(returns: np.ndarray, *, maxlags: int = 5) -> float:
    """Compute Newey-West HAC t-statistic of the sample mean with Bartlett kernel."""
    r = np.asarray(returns, dtype=np.float64)
    r = r[np.isfinite(r)]
    n = r.size
    if n < 3:
        return 0.0
    mean_r = float(r.mean())
    resid = r - mean_r
    gamma_0 = float(np.dot(resid, resid)) / n
    if gamma_0 <= 1e-24:
        return 0.0

    lags = min(maxlags, n - 1)
    long_run_var = gamma_0
    for lag in range(1, lags + 1):
        weight = 1.0 - (lag / (lags + 1.0))
        gamma_l = float(np.dot(resid[lag:], resid[:-lag])) / n
        long_run_var += 2.0 * weight * gamma_l

    # Finite-sample adjustment N / (N - 1) and positivity floor
    long_run_var = max(long_run_var * (n / (n - 1.0)), 1e-24)
    se = math.sqrt(long_run_var / n)
    return mean_r / se


def compute_max_drawdown_pct(initial_capital_usd: float, equity_curve: np.ndarray) -> float:
    """Peak-to-trough percentage drawdown including initial capital as t=0 high-water mark."""
    if equity_curve.size == 0:
        return 0.0
    full = np.concatenate(([float(initial_capital_usd)], equity_curve))
    running_max = np.maximum.accumulate(full)
    with np.errstate(divide="ignore", invalid="ignore"):
        dd = np.where(running_max > 0.0, 1.0 - (full / running_max), 0.0)
    return float(np.max(np.clip(dd, 0.0, 1.0)))


def _safe_pearson_corr(x: np.ndarray, y: np.ndarray) -> float:
    if x.size < 3 or y.size < 3:
        return 0.0
    sx = float(np.std(x, ddof=1))
    sy = float(np.std(y, ddof=1))
    if sx <= 1e-18 or sy <= 1e-18:
        return 0.0
    c = float(np.corrcoef(x, y)[0, 1])
    return c if math.isfinite(c) else 0.0


def compute_deflated_sharpe_ratio(returns: np.ndarray, *, num_trials: int = 1) -> float:
    """Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio probability in [0, 1].

    Adjusts the observed daily Sharpe ratio for sample skewness, kurtosis, and the expected
    maximum zero-skill Sharpe ratio across `num_trials` cumulative research trials.
    """
    r = np.asarray(returns, dtype=np.float64)
    r = r[np.isfinite(r)]
    t_obs = r.size
    if t_obs < 4:
        return 0.0
    std_r = float(r.std(ddof=1))
    if std_r <= 1e-18:
        return 0.0
    sr_daily = float(r.mean()) / std_r

    gamma_em = 0.5772156649015329
    if num_trials > 1:
        z1 = float(norm.ppf(1.0 - 1.0 / float(num_trials)))
        z2 = float(norm.ppf(1.0 - 1.0 / (float(num_trials) * math.e)))
        sr0_daily = ((1.0 - gamma_em) * z1 + gamma_em * z2) / math.sqrt(float(t_obs - 1))
    else:
        sr0_daily = 0.0

    sk = float(skew(r, bias=False))
    kurt_pearson = float(kurtosis(r, fisher=False, bias=False))
    denom_var = max(1e-12, 1.0 - sk * sr_daily + ((kurt_pearson - 1.0) / 4.0) * (sr_daily**2))
    se_sr = math.sqrt(denom_var / float(t_obs - 1))
    z_stat = (sr_daily - sr0_daily) / se_sr
    return float(norm.cdf(z_stat))


def evaluate_simulation(
    result: SimulationResult,
    btc_daily_returns: dict[int, float] | None = None,
    *,
    num_trials: int = 1,
) -> PerformanceMetrics:
    """Compute complete performance, decomposition, significance, and neutrality metrics."""
    daily = aggregate_utc_daily(result)
    n_days = daily.daily_returns.size

    if n_days >= 2:
        mean_r = float(daily.daily_returns.mean())
        std_r = float(daily.daily_returns.std(ddof=1))
        sharpe_ann = (math.sqrt(365.0) * mean_r / std_r) if std_r > 1e-18 else 0.0
        t_iid = (math.sqrt(n_days) * mean_r / std_r) if std_r > 1e-18 else 0.0
        t_hac = compute_newey_west_t_stat(daily.daily_returns, maxlags=5)
        if mean_r >= 0.0:
            t_cons = min(t_iid, t_hac)
        else:
            t_cons = max(t_iid, t_hac)
    else:
        sharpe_ann = 0.0
        t_iid = 0.0
        t_hac = 0.0
        t_cons = 0.0

    pos_sum = float(daily.daily_pnl_usd[daily.daily_pnl_usd > 0.0].sum())
    neg_sum = float(np.abs(daily.daily_pnl_usd[daily.daily_pnl_usd < 0.0]).sum())
    if neg_sum > 1e-12:
        pf_daily = pos_sum / neg_sum
    elif pos_sum > 1e-12:
        pf_daily = float("inf")
    else:
        pf_daily = 0.0

    max_dd = compute_max_drawdown_pct(result.initial_capital_usd, result.equity_usd)
    total_ret = (result.final_equity_usd / result.initial_capital_usd) - 1.0
    years_elapsed = n_days / 365.0 if n_days > 0 else 0.0
    if years_elapsed > 0.0 and result.final_equity_usd > 0.0:
        cagr = (result.final_equity_usd / result.initial_capital_usd) ** (1.0 / years_elapsed) - 1.0
    else:
        cagr = -1.0

    # Yearly net PnL dictionary
    yearly_pnl: dict[int, float] = {}
    for yr in sorted(set(daily.years.tolist())):
        yearly_pnl[int(yr)] = float(daily.daily_pnl_usd[daily.years == yr].sum())

    # BTC daily return correlation
    corr_pnl_btc = 0.0
    corr_ret_btc = 0.0
    if btc_daily_returns:
        aligned_pnl: list[float] = []
        aligned_ret: list[float] = []
        aligned_btc: list[float] = []
        for i, dk in enumerate(daily.day_keys.tolist()):
            if dk in btc_daily_returns:
                aligned_pnl.append(float(daily.daily_pnl_usd[i]))
                aligned_ret.append(float(daily.daily_returns[i]))
                aligned_btc.append(float(btc_daily_returns[dk]))
        if len(aligned_btc) >= 3:
            b_arr = np.array(aligned_btc, dtype=np.float64)
            corr_pnl_btc = _safe_pearson_corr(np.array(aligned_pnl, dtype=np.float64), b_arr)
            corr_ret_btc = _safe_pearson_corr(np.array(aligned_ret, dtype=np.float64), b_arr)

    max_abs_net_exp = float(np.max(np.abs(result.net_exposure_pct))) if result.net_exposure_pct.size > 0 else 0.0
    mean_gross = float(np.mean(result.gross_exposure_x)) if result.gross_exposure_x.size > 0 else 0.0

    return PerformanceMetrics(
        strategy_id=result.strategy_id,
        friction_name=result.friction_name,
        ablate_funding_pnl=result.ablate_funding_pnl,
        initial_capital_usd=result.initial_capital_usd,
        final_equity_usd=result.final_equity_usd,
        total_return_pct=total_ret,
        cagr_pct=cagr,
        sharpe_ann=sharpe_ann,
        pf_daily=pf_daily,
        max_dd_4h_pct=max_dd,
        t_stat_iid=t_iid,
        t_stat_hac=t_hac,
        t_stat_conservative=t_cons,
        deflated_sharpe_prob=compute_deflated_sharpe_ratio(daily.daily_returns, num_trials=num_trials),
        dsr_num_trials=num_trials,
        corr_daily_pnl_btc=corr_pnl_btc,
        corr_daily_ret_btc=corr_ret_btc,
        price_pnl_usd=result.total_price_pnl_usd,
        funding_pnl_usd=result.total_funding_pnl_usd,
        fee_cost_usd=result.total_fee_cost_usd,
        slippage_cost_usd=result.total_slippage_cost_usd,
        net_pnl_usd=result.total_net_pnl_usd,
        annualized_turnover_x=result.annualized_turnover_x,
        yearly_net_pnl_usd=yearly_pnl,
        max_abs_net_exposure_pct=max_abs_net_exp,
        mean_gross_exposure_x=mean_gross,
        rebalance_count=result.rebalance_count,
        orders_executed=result.orders_executed,
        skipped_deadband_count=result.skipped_deadband_count,
        skipped_min_notional_count=result.skipped_min_notional_count,
        reduce_only_small_exits=result.reduce_only_small_exits,
        delist_event_count=len(result.delist_events),
        liquidation_event_count=len(result.liquidation_events),
        min_margin_buffer_ratio=result.min_margin_buffer_ratio,
        num_days=n_days,
    )
