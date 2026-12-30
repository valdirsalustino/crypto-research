"""Hard In-Sample pass/fail gate evaluator (2022-2024) required before unlocking 2025-2026 OOS."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from crypto_cs.config import GateConfig
from crypto_cs.evaluation.metrics import PerformanceMetrics


@dataclass(frozen=True, slots=True)
class GateCheckResult:
    strategy_id: str
    all_passed: bool
    checks: dict[str, bool]
    details: dict[str, Any]


def evaluate_is_gates(
    *,
    baseline_metrics: PerformanceMetrics,
    stress_2x_metrics: PerformanceMetrics,
    inverted_placebo_metrics: PerformanceMetrics | None,
    random_placebo_metrics: list[PerformanceMetrics] | None,
    gates: GateConfig,
) -> GateCheckResult:
    """Evaluate every non-negotiable IS gate before OOS unlock can ever be considered."""
    # 1. Positive net PnL in ALL 3 IS calendar years (2022 bear, 2023 chop, 2024 bull)
    yearly_base_ok = all(
        baseline_metrics.yearly_net_pnl_usd.get(yr, -1.0) > 0.0
        for yr in gates.required_positive_is_years
    )
    yearly_stress_ok = all(
        stress_2x_metrics.yearly_net_pnl_usd.get(yr, -1.0) > 0.0
        for yr in gates.required_positive_is_years
    )

    # 2. 2x Friction stress survival
    sharpe_ok = stress_2x_metrics.sharpe_ann >= gates.min_stress_2x_sharpe
    pf_ok = stress_2x_metrics.pf_daily >= gates.min_stress_2x_pf
    dd_ok = stress_2x_metrics.max_dd_4h_pct <= gates.max_stress_2x_drawdown_pct
    tstat_ok = stress_2x_metrics.t_stat_conservative >= gates.min_stress_2x_t_stat

    # 3. True market neutrality: |corr(daily_pnl, BTC_ret)| < 0.25 (and daily return corr)
    btc_corr_ok = (
        abs(baseline_metrics.corr_daily_pnl_btc) < gates.max_abs_btc_daily_corr
        and abs(stress_2x_metrics.corr_daily_pnl_btc) < gates.max_abs_btc_daily_corr
    )

    # 4. Clean $800 sizing & zero liquidation events
    liq_ok = (
        (baseline_metrics.liquidation_event_count == 0 and stress_2x_metrics.liquidation_event_count == 0)
        if gates.require_zero_liquidations
        else True
    )

    # 5. Placebo dominance (strictly beats inverted-sign and all 5 random-rank seeds on baseline)
    beats_inverted = True
    if inverted_placebo_metrics is not None:
        beats_inverted = (
            baseline_metrics.sharpe_ann > inverted_placebo_metrics.sharpe_ann
            and baseline_metrics.net_pnl_usd > inverted_placebo_metrics.net_pnl_usd
        )

    beats_random = True
    max_rand_sharpe = float("-inf")
    max_rand_pnl = float("-inf")
    if random_placebo_metrics:
        max_rand_sharpe = max(m.sharpe_ann for m in random_placebo_metrics)
        max_rand_pnl = max(m.net_pnl_usd for m in random_placebo_metrics)
        beats_random = (
            baseline_metrics.sharpe_ann > max_rand_sharpe
            and baseline_metrics.net_pnl_usd > max_rand_pnl
        )

    checks = {
        "positive_all_3_is_years_baseline": yearly_base_ok,
        "positive_all_3_is_years_stress_2x": yearly_stress_ok,
        "stress_2x_sharpe_ge_1_0": sharpe_ok,
        "stress_2x_pf_ge_1_20": pf_ok,
        "stress_2x_max_dd_le_15pct": dd_ok,
        "stress_2x_t_stat_ge_2_0": tstat_ok,
        "market_neutral_btc_corr_lt_0_25": btc_corr_ok,
        "zero_liquidation_events": liq_ok,
        "beats_inverted_sign_placebo": beats_inverted,
        "beats_5seed_random_placebo": beats_random,
    }
    all_passed = all(checks.values())

    details = {
        "yearly_net_pnl_baseline": baseline_metrics.yearly_net_pnl_usd,
        "yearly_net_pnl_stress_2x": stress_2x_metrics.yearly_net_pnl_usd,
        "stress_2x_sharpe": round(stress_2x_metrics.sharpe_ann, 4),
        "stress_2x_pf_daily": round(stress_2x_metrics.pf_daily, 4) if stress_2x_metrics.pf_daily != float("inf") else "inf",
        "stress_2x_max_dd_4h_pct": round(stress_2x_metrics.max_dd_4h_pct, 4),
        "stress_2x_t_stat_conservative": round(stress_2x_metrics.t_stat_conservative, 4),
        "baseline_btc_pnl_corr": round(baseline_metrics.corr_daily_pnl_btc, 4),
        "stress_2x_btc_pnl_corr": round(stress_2x_metrics.corr_daily_pnl_btc, 4),
        "baseline_liquidations": baseline_metrics.liquidation_event_count,
        "stress_2x_liquidations": stress_2x_metrics.liquidation_event_count,
        "max_random_placebo_sharpe": round(max_rand_sharpe, 4) if random_placebo_metrics else None,
        "max_random_placebo_net_pnl_usd": round(max_rand_pnl, 2) if random_placebo_metrics else None,
        "inverted_placebo_sharpe": round(inverted_placebo_metrics.sharpe_ann, 4) if inverted_placebo_metrics else None,
        "checks": checks,
    }
    return GateCheckResult(
        strategy_id=baseline_metrics.strategy_id,
        all_passed=all_passed,
        checks=checks,
        details=details,
    )
