"""Hard In-Sample pass/fail gate evaluator (2022-2024) required before unlocking 2025-2026 OOS."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from crypto_cs.config import CrossVenueGateConfig, GateConfig, SpotPerpGateConfig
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


def evaluate_spot_perp_gates(
    *,
    baseline_metrics: PerformanceMetrics,
    stress_2x_metrics: PerformanceMetrics,
    stress_2x_max_unit_delta_pct: float,
    baseline_min_fut_margin_buf: float,
    stress_2x_min_fut_margin_buf: float,
    worst_carry_placebo: PerformanceMetrics | None,
    random_placebos: list[PerformanceMetrics] | None,
    gates: SpotPerpGateConfig,
    years_override: tuple[int, ...] | None = None,
    min_positive_years_override: int | None = None,
) -> GateCheckResult:
    """Evaluate hard Spot-vs-Perp cash-and-carry gates under mandatory exchange lot filters."""
    req_years = years_override if years_override is not None else gates.required_years
    min_pos_yrs = (
        min_positive_years_override if min_positive_years_override is not None else gates.min_positive_years_count
    )

    # 1. Full-cycle profitability & bear-year cash-preservation floors
    total_net_ok = (baseline_metrics.net_pnl_usd > 0.0) and (stress_2x_metrics.net_pnl_usd > 0.0)
    yearly_base_floor_ok = all(
        baseline_metrics.yearly_net_pnl_usd.get(yr, 0.0) >= gates.min_baseline_yearly_floor_usd - 1e-9
        for yr in req_years
    )
    yearly_stress_floor_ok = all(
        stress_2x_metrics.yearly_net_pnl_usd.get(yr, 0.0) >= gates.min_stress_2x_yearly_floor_usd - 1e-9
        for yr in req_years
    )
    active_pos_years_stress = sum(
        1
        for yr in req_years
        if stress_2x_metrics.yearly_net_pnl_usd.get(yr, 0.0) >= gates.min_active_year_pnl_usd
    )
    active_years_ok = active_pos_years_stress >= min(min_pos_yrs, len(req_years))

    # 2. 2x Friction Stress survival (84 bps RT) with tightened <= 6.0% 4h MaxDD
    sharpe_ok = stress_2x_metrics.sharpe_ann >= gates.min_stress_2x_sharpe
    pf_ok = stress_2x_metrics.pf_daily >= gates.min_stress_2x_pf
    dd_ok = stress_2x_metrics.max_dd_4h_pct <= gates.max_stress_2x_drawdown_pct
    tstat_ok = stress_2x_metrics.t_stat_conservative >= gates.min_stress_2x_t_stat

    # 3. True delta & market neutrality
    btc_corr_ok = (
        abs(baseline_metrics.corr_daily_pnl_btc) < gates.max_abs_btc_daily_corr
        and abs(stress_2x_metrics.corr_daily_pnl_btc) < gates.max_abs_btc_daily_corr
    )
    unit_delta_ok = abs(stress_2x_max_unit_delta_pct) <= gates.max_abs_unit_delta_pct

    # 4. Segregated Futures sub-wallet safety
    liq_ok = (
        (baseline_metrics.liquidation_event_count == 0 and stress_2x_metrics.liquidation_event_count == 0)
        if gates.require_zero_liquidations
        else True
    )
    margin_buf_ok = (
        baseline_min_fut_margin_buf >= gates.min_futures_margin_buffer_ratio
        and stress_2x_min_fut_margin_buf >= gates.min_futures_margin_buffer_ratio
    )

    # 5. Placebo dominance (strictly beats worst-carry and all 5 matched-turnover random seeds)
    beats_worst = True
    if worst_carry_placebo is not None:
        beats_worst = (
            baseline_metrics.sharpe_ann > worst_carry_placebo.sharpe_ann
            and baseline_metrics.net_pnl_usd > worst_carry_placebo.net_pnl_usd
        )

    beats_random = True
    max_rand_sharpe = float("-inf")
    max_rand_pnl = float("-inf")
    if random_placebos:
        max_rand_sharpe = max(m.sharpe_ann for m in random_placebos)
        max_rand_pnl = max(m.net_pnl_usd for m in random_placebos)
        beats_random = (
            baseline_metrics.sharpe_ann > max_rand_sharpe
            and baseline_metrics.net_pnl_usd > max_rand_pnl
        )

    checks = {
        "positive_full_cycle_net_pnl": total_net_ok,
        "yearly_baseline_floor_ok": yearly_base_floor_ok,
        "yearly_stress_2x_floor_ok": yearly_stress_floor_ok,
        "min_active_positive_years": active_years_ok,
        "stress_2x_sharpe_ge_1_0": sharpe_ok,
        "stress_2x_pf_ge_1_20": pf_ok,
        "stress_2x_max_dd_le_6pct": dd_ok,
        "stress_2x_t_stat_ge_2_0": tstat_ok,
        "market_neutral_btc_corr_lt_0_20": btc_corr_ok,
        "unit_delta_neutral_lt_0_5pct": unit_delta_ok,
        "zero_futures_liquidations": liq_ok,
        "futures_margin_buffer_ge_2x": margin_buf_ok,
        "beats_worst_carry_placebo": beats_worst,
        "beats_5seed_random_placebo": beats_random,
    }
    all_passed = all(checks.values())

    details = {
        "required_years": list(req_years),
        "yearly_net_pnl_baseline": baseline_metrics.yearly_net_pnl_usd,
        "yearly_net_pnl_stress_2x": stress_2x_metrics.yearly_net_pnl_usd,
        "active_positive_years_stress_2x": active_pos_years_stress,
        "stress_2x_sharpe": round(stress_2x_metrics.sharpe_ann, 4),
        "stress_2x_pf_daily": (
            round(stress_2x_metrics.pf_daily, 4)
            if stress_2x_metrics.pf_daily != float("inf")
            else "inf"
        ),
        "stress_2x_max_dd_4h_pct": round(stress_2x_metrics.max_dd_4h_pct, 4),
        "stress_2x_t_stat_conservative": round(stress_2x_metrics.t_stat_conservative, 4),
        "baseline_btc_pnl_corr": round(baseline_metrics.corr_daily_pnl_btc, 4),
        "stress_2x_btc_pnl_corr": round(stress_2x_metrics.corr_daily_pnl_btc, 4),
        "stress_2x_max_unit_delta_pct": round(stress_2x_max_unit_delta_pct, 6),
        "min_futures_margin_buffer_ratio": (
            "inf"
            if stress_2x_min_fut_margin_buf == float("inf")
            else round(stress_2x_min_fut_margin_buf, 3)
        ),
        "worst_carry_placebo_sharpe": (
            round(worst_carry_placebo.sharpe_ann, 4) if worst_carry_placebo is not None else None
        ),
        "max_random_placebo_sharpe": round(max_rand_sharpe, 4) if random_placebos else None,
        "checks": checks,
    }
    return GateCheckResult(
        strategy_id=baseline_metrics.strategy_id,
        all_passed=all_passed,
        checks=checks,
        details=details,
    )


def evaluate_cross_venue_gates(
    *,
    baseline_metrics: PerformanceMetrics,
    stress_2x_metrics: PerformanceMetrics,
    stress_2x_max_unit_delta_pct: float,
    baseline_min_venue_margin_buf: float,
    stress_2x_min_venue_margin_buf: float,
    inverted_placebo: PerformanceMetrics | None,
    random_placebos: list[PerformanceMetrics] | None,
    gates: CrossVenueGateConfig,
    years_override: tuple[int, ...] | None = None,
    min_positive_years_override: int | None = None,
) -> GateCheckResult:
    """Evaluate hard cross-exchange perp funding arbitrage gates under live dual-venue lot filters."""
    sp_compat = SpotPerpGateConfig(
        required_years=gates.required_years,
        min_positive_years_count=gates.min_positive_years_count,
        min_active_year_pnl_usd=gates.min_active_year_pnl_usd,
        min_baseline_yearly_floor_usd=gates.min_baseline_yearly_floor_usd,
        min_stress_2x_yearly_floor_usd=gates.min_stress_2x_yearly_floor_usd,
        min_stress_2x_sharpe=gates.min_stress_2x_sharpe,
        min_stress_2x_pf=gates.min_stress_2x_pf,
        max_stress_2x_drawdown_pct=gates.max_stress_2x_drawdown_pct,
        min_stress_2x_t_stat=gates.min_stress_2x_t_stat,
        max_abs_btc_daily_corr=gates.max_abs_btc_daily_corr,
        max_abs_unit_delta_pct=gates.max_abs_unit_delta_pct,
        min_futures_margin_buffer_ratio=gates.min_venue_margin_buffer_ratio,
        require_zero_liquidations=gates.require_zero_liquidations,
        random_placebo_seeds=gates.random_placebo_seeds,
        family_trials=gates.family_trials,
        global_trials=gates.global_trials,
    )
    res = evaluate_spot_perp_gates(
        baseline_metrics=baseline_metrics,
        stress_2x_metrics=stress_2x_metrics,
        stress_2x_max_unit_delta_pct=stress_2x_max_unit_delta_pct,
        baseline_min_fut_margin_buf=baseline_min_venue_margin_buf,
        stress_2x_min_fut_margin_buf=stress_2x_min_venue_margin_buf,
        worst_carry_placebo=inverted_placebo,
        random_placebos=random_placebos,
        gates=sp_compat,
        years_override=years_override,
        min_positive_years_override=min_positive_years_override,
    )
    # Rename placebo/margin keys cleanly for cross-venue reports
    renamed_checks = {
        k.replace("worst_carry_placebo", "inverted_dir_placebo")
        .replace("futures_margin_buffer", "dual_venue_margin_buffer")
        .replace("zero_futures_liquidations", "zero_dual_venue_liquidations"): v
        for k, v in res.checks.items()
    }
    details = dict(res.details)
    details["checks"] = renamed_checks
    return GateCheckResult(
        strategy_id=res.strategy_id,
        all_passed=all(renamed_checks.values()),
        checks=renamed_checks,
        details=details,
    )
