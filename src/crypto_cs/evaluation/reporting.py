"""Deterministic Markdown and JSON scorecard generation for data audits and Wave-1 IS runs."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from crypto_cs.evaluation.gates import GateCheckResult
from crypto_cs.evaluation.metrics import PerformanceMetrics


def _fmt_usd(val: float) -> str:
    sign = "-" if val < 0 else ""
    return f"{sign}${abs(val):,.2f}"


def _fmt_pct(val: float) -> str:
    return f"{val * 100:.2f}%"


def _fmt_pf(val: float) -> str:
    return "inf" if val == float("inf") else f"{val:.2f}"


def write_data_audit_report(data_root: Path, report_path: Path) -> Path:
    """Generate Markdown data coverage, delisting, and survivorship caveat report."""
    cov_path = data_root / "metadata" / "universe_coverage.parquet"
    filt_path = data_root / "metadata" / "exchange_filters.parquet"
    k4_path = data_root / "curated" / "klines_4h.parquet"
    k1_path = data_root / "curated" / "klines_1d.parquet"
    m4_path = data_root / "curated" / "mark_klines_4h.parquet"
    fr_path = data_root / "curated" / "funding_rates.parquet"

    cov = pq.read_table(cov_path)
    k4_meta = pq.read_metadata(k4_path)
    k1_meta = pq.read_metadata(k1_path)
    m4_meta = pq.read_metadata(m4_path)
    fr_meta = pq.read_metadata(fr_path)
    spot_path = data_root / "curated" / "spot_klines_4h.parquet"
    spot_filt_path = data_root / "metadata" / "spot_exchange_filters.parquet"
    spot_line = ""
    if spot_path.exists():
        sp_tbl = pq.read_table(spot_path, columns=["symbol"])
        sp_syms = len(set(sp_tbl["symbol"].to_pylist()))
        mult_1000 = 0
        if spot_filt_path.exists():
            sf_tbl = pq.read_table(spot_filt_path)
            mult_1000 = sum(1 for m in sf_tbl["base_multiplier"].to_pylist() if float(m) > 1.0)
        spot_line = (
            f"- **Matched Binance Spot 4h:** `{sp_tbl.num_rows:,}` rows across `{sp_syms}` matched symbols "
            f"(`{mult_1000}` with `1000x` bundle normalization)"
        )
    by_path = data_root / "curated" / "bybit_klines_4h.parquet"
    by_filt_path = data_root / "metadata" / "bybit_exchange_filters.parquet"
    by_fund_path = data_root / "curated" / "bybit_funding_rates.parquet"
    bybit_line = ""
    if by_path.exists():
        by_tbl = pq.read_table(by_path, columns=["symbol"])
        by_syms = len(set(by_tbl["symbol"].to_pylist()))
        by_fr_rows = pq.read_metadata(by_fund_path).num_rows if by_fund_path.exists() else 0
        closed_n = 0
        if by_filt_path.exists():
            bf_tbl = pq.read_table(by_filt_path)
            closed_n = sum(1 for st in bf_tbl["bybit_status"].to_pylist() if st == "Closed")
        bybit_line = (
            f"- **Matched Bybit V5 Linear 4h:** `{by_tbl.num_rows:,}` rows across `{by_syms}` matched symbols "
            f"(`{closed_n}` `Closed` delisted contracts, `funding={by_fr_rows:,}`)"
        )

    rows = cov.to_pylist()
    rows.sort(key=lambda r: (r["min_30d_vol_rank"], -r["peak_30d_quote_vol_usdt"], r["symbol"]))
    delisted = [r for r in rows if r["is_delisted_or_migrated"]]
    is_top30_ever = [r for r in rows if r["days_in_top30_is"] > 0]

    lines: list[str] = [
        "# Binance USDT-M Public Dataset & Anti-Survivorship Audit",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}`",
        f"- **Symbols Downloaded:** `{len(rows)}` (`{len(is_top30_ever)}` entered Top-30 during `2022–2024` IS)",
        f"- **Delisted / Migrated Contracts Captured:** `{len(delisted)}`",
        f"- **Curated Row Counts:** `klines_4h={k4_meta.num_rows:,}`, `klines_1d={k1_meta.num_rows:,}`, `mark_klines_4h={m4_meta.num_rows:,}`, `funding_rates={fr_meta.num_rows:,}`",
        *([spot_line] if spot_line else []),
        *([bybit_line] if bybit_line else []),
        "",
        "## Survivorship & Delisting Caveats",
        "- Candidate discovery enumerated **all historical + active S3 folders** on `data.binance.vision/data/futures/um/monthly/klines/` across 12 spread-out probe months (`2022-01` through `2026-11`), rather than querying today's live tickers.",
        "- Ticker migrations (e.g., `MATICUSDT -> POLUSDT`, `RNDRUSDT -> RENDERUSDT`, `FTMUSDT -> SUSDT`) are **never stitched**; each contract trades causally until halt, triggering `FORCED_DELIST_SETTLEMENT` if held at delist.",
        "- Residual caveat: If Binance fully purged an early delisted contract's S3 folder prior to snapshot date, it cannot be recovered from public `data.binance.vision` alone.",
        "",
    ]

    if delisted:
        lines.extend(
            [
                "## Delisted / Migrated Contracts in Dataset",
                "",
                "| Symbol | First Bar (UTC) | Last Decision (UTC) | Missing 4h Bars | Peak 30d Vol (USDT) | IS Top-30 Days | Note |",
                "| :--- | :--- | :--- | ---: | ---: | ---: | :--- |",
            ]
        )
        for r in delisted:
            lines.append(
                f"| `{r['symbol']}` | `{str(r['first_open_ts'])[:19]}` | `{str(r['last_decision_ts'])[:19]}` "
                f"| {r['missing_4h_bars']} | ${r['peak_30d_quote_vol_usdt'] / 1e9:,.2f}B | {r['days_in_top30_is']} | {r['successor_hint']} |"
            )
        lines.append("")

    # Exchange filter check for $800 small wallet
    if filt_path.exists():
        ftbl = pq.read_table(filt_path).to_pylist()
        fmap = {r["symbol"]: r for r in ftbl}
        notable = [fmap[s] for s in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT") if s in fmap]
        if notable:
            lines.extend(
                [
                    "## Live Binance Exchange Filters Sample (`$800` Sizing Reference)",
                    "",
                    "| Symbol | Qty Step Size | Exchange Min Notional (USDT) | Tier-1 MMR | Status |",
                    "| :--- | ---: | ---: | ---: | :--- |",
                ]
            )
            for f in notable:
                lines.append(
                    f"| `{f['symbol']}` | `{f['qty_step_size']}` | `${f['exchange_min_notional_usd']:.2f}` | `{f['tier1_maint_margin_rate']*100:.2f}%` | `{f['contract_status']}` |"
                )
            lines.append("")

    lines.extend(
        [
            "## Full Per-Symbol Coverage Table",
            "",
            "| Symbol | First Bar (UTC) | Last Decision (UTC) | Delisted | Missing 4h | Min 30d Rank | IS Top-30 Days | Peak 30d Vol (B) |",
            "| :--- | :--- | :--- | :---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for r in rows:
        lines.append(
            f"| `{r['symbol']}` | `{str(r['first_open_ts'])[:10]}` | `{str(r['last_decision_ts'])[:10]}` "
            f"| {'YES' if r['is_delisted_or_migrated'] else 'no'} | {r['missing_4h_bars']} "
            f"| {r['min_30d_vol_rank']} | {r['days_in_top30_is']} | ${r['peak_30d_quote_vol_usdt'] / 1e9:,.2f}B |"
        )

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def write_wave1_is_report(
    *,
    report_path: Path,
    json_path: Path,
    venue_id: str,
    gross_leverage: float,
    code_sha256: str,
    strategy_bundles: list[dict[str, Any]],
    btc_benchmark_base: PerformanceMetrics,
    btc_benchmark_nofund: PerformanceMetrics,
    wave_title: str = "Wave-1",
    cumulative_trials: int = 6,
) -> Path:
    """Write human-readable IS scorecard Markdown and machine-readable JSON."""
    lines: list[str] = [
        f"# {wave_title} In-Sample Scorecard (`2022-01-01 → 2024-12-31 UTC`, OOS Vault LOCKED)",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}`",
        f"- **Venue Model:** `{venue_id}` (`$800` capital, `{gross_leverage:.1f}x` max gross, `$10` min order / deadband)",
        f"- **Cumulative IS Trials (DSR Adjustment):** `M = {cumulative_trials}`",
        f"- **Frozen Codebase SHA-256:** `{code_sha256}`",
        "- **OOS Vault (`2025-01-01 → 2026-12-31`):** `LOCKED` (untouched)",
        "",
        "## 1. Headline IS Results — Baseline (`5 bps` Taker + `3 bps` Slip) vs `2x` Friction Stress (`10 bps` + `6 bps`)",
        "",
        "| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t-stat | DSR(M) | BTC PnL Corr | Ann Turn | Mean Gross | 2022 | 2023 | 2024 | IS Gate |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |",
    ]

    for b in strategy_bundles:
        base: PerformanceMetrics = b["baseline"]
        st2x: PerformanceMetrics = b["stress_2x"]
        gate: GateCheckResult = b["gate"]
        verdict = "**PASS**" if gate.all_passed else "FAIL"
        for label, m, v_col in (("Baseline", base, ""), ("2x Stress", st2x, verdict)):
            lines.append(
                f"| `{m.strategy_id}` | {label} | {_fmt_usd(m.net_pnl_usd)} | {_fmt_pct(m.total_return_pct)} "
                f"| {m.sharpe_ann:.2f} | {_fmt_pf(m.pf_daily)} | {_fmt_pct(m.max_dd_4h_pct)} "
                f"| {m.t_stat_conservative:.2f} | {_fmt_pct(m.deflated_sharpe_prob)} | {m.corr_daily_pnl_btc:+.3f} "
                f"| {m.annualized_turnover_x:.1f}x | {m.mean_gross_exposure_x:.2f}x "
                f"| {_fmt_usd(m.yearly_net_pnl_usd.get(2022, 0.0))} | {_fmt_usd(m.yearly_net_pnl_usd.get(2023, 0.0))} "
                f"| {_fmt_usd(m.yearly_net_pnl_usd.get(2024, 0.0))} | {v_col} |"
            )

    for label, m in (("BTC B&H (w/ Perp Funding)", btc_benchmark_base), ("BTC B&H (0-Funding Spot Eq)", btc_benchmark_nofund)):
        lines.append(
            f"| `{label}` | Benchmark | {_fmt_usd(m.net_pnl_usd)} | {_fmt_pct(m.total_return_pct)} "
            f"| {m.sharpe_ann:.2f} | {_fmt_pf(m.pf_daily)} | {_fmt_pct(m.max_dd_4h_pct)} "
            f"| {m.t_stat_conservative:.2f} | — | {m.corr_daily_pnl_btc:+.3f} "
            f"| {m.annualized_turnover_x:.1f}x | {m.mean_gross_exposure_x:.2f}x "
            f"| {_fmt_usd(m.yearly_net_pnl_usd.get(2022, 0.0))} | {_fmt_usd(m.yearly_net_pnl_usd.get(2023, 0.0))} "
            f"| {_fmt_usd(m.yearly_net_pnl_usd.get(2024, 0.0))} | BENCH |"
        )

    lines.extend(
        [
            "",
            "## 2. Mandatory PnL Decomposition & `0`-Funding Counterfactual Ablation (Baseline Friction)",
            "",
            "| Strategy | Price PnL | Funding PnL | Fee Cost | Slippage Cost | Net PnL | 0-Fund Net PnL | 0-Fund Sharpe |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for b in strategy_bundles:
        m: PerformanceMetrics = b["baseline"]
        nf: PerformanceMetrics = b["ablate_0_funding"]
        lines.append(
            f"| `{m.strategy_id}` | {_fmt_usd(m.price_pnl_usd)} | {_fmt_usd(m.funding_pnl_usd)} "
            f"| -{_fmt_usd(m.fee_cost_usd)} | -{_fmt_usd(m.slippage_cost_usd)} | {_fmt_usd(m.net_pnl_usd)} "
            f"| {_fmt_usd(nf.net_pnl_usd)} | {nf.sharpe_ann:.2f} |"
        )

    lines.extend(
        [
            "",
            "## 3. Placebo Verification (Inverted-Sign & 5-Seed Random Cross-Sectional Rank, Baseline Friction)",
            "",
            "| Strategy | Strategy Sharpe | Inverted Sharpe | Inverted Net PnL | Random 5-Seed Median Sharpe | Random 5-Seed Max Sharpe | Beats Placebos |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | :---: |",
        ]
    )
    for b in strategy_bundles:
        m: PerformanceMetrics = b["baseline"]
        inv: PerformanceMetrics = b["inverted_placebo"]
        rands: list[PerformanceMetrics] = b["random_placebos"]
        r_sharpes = sorted(x.sharpe_ann for x in rands)
        med_s = r_sharpes[len(r_sharpes) // 2]
        max_s = r_sharpes[-1]
        gate: GateCheckResult = b["gate"]
        beats = gate.checks["beats_inverted_sign_placebo"] and gate.checks["beats_5seed_random_placebo"]
        lines.append(
            f"| `{m.strategy_id}` | {m.sharpe_ann:.2f} | {inv.sharpe_ann:.2f} | {_fmt_usd(inv.net_pnl_usd)} "
            f"| {med_s:.2f} | {max_s:.2f} | {'PASS' if beats else 'FAIL'} |"
        )

    lines.extend(
        [
            "",
            "## 4. `$800` Sizing, Rebalance Deadband, Exchange Lot-Filter & Margin Audit",
            "",
            "| Strategy | Orders | Deadband Skips | Min-Notional Skips | reduceOnly Exits | Delist Closes | Liquidations | Min Margin Buf | Max |Net Exp| | Exchange-Lot Net PnL | Exchange-Lot Sharpe |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for b in strategy_bundles:
        m: PerformanceMetrics = b["baseline"]
        lot_m: PerformanceMetrics = b["exchange_lot_audit"]
        buf_str = "inf" if m.min_margin_buffer_ratio == float("inf") else f"{m.min_margin_buffer_ratio:.1f}x"
        lines.append(
            f"| `{m.strategy_id}` | {m.orders_executed} | {m.skipped_deadband_count} "
            f"| {m.skipped_min_notional_count} | {m.reduce_only_small_exits} | {m.delist_event_count} "
            f"| {m.liquidation_event_count} | {buf_str} | {_fmt_pct(m.max_abs_net_exposure_pct)} "
            f"| {_fmt_usd(lot_m.net_pnl_usd)} | {lot_m.sharpe_ann:.2f} |"
        )

    lines.extend(
        [
            "",
            "## 5. Gate-by-Gate Audit Matrix",
            "",
        ]
    )
    for b in strategy_bundles:
        gate: GateCheckResult = b["gate"]
        failed = [k for k, v in gate.checks.items() if not v]
        status = "ALL GATES PASSED" if gate.all_passed else f"FAILED ({', '.join(failed)})"
        lines.append(f"- **`{gate.strategy_id}`:** {status}")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Machine-readable JSON dump
    def _serialize_metrics(m: PerformanceMetrics) -> dict[str, Any]:
        d = asdict(m)
        if d["pf_daily"] == float("inf"):
            d["pf_daily"] = "inf"
        if d["min_margin_buffer_ratio"] == float("inf"):
            d["min_margin_buffer_ratio"] = "inf"
        return d

    json_payload = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "venue_id": venue_id,
        "code_sha256": code_sha256,
        "btc_benchmark_baseline": _serialize_metrics(btc_benchmark_base),
        "btc_benchmark_0_funding": _serialize_metrics(btc_benchmark_nofund),
        "strategies": [
            {
                "strategy_id": b["baseline"].strategy_id,
                "baseline": _serialize_metrics(b["baseline"]),
                "stress_2x": _serialize_metrics(b["stress_2x"]),
                "ablate_0_funding": _serialize_metrics(b["ablate_0_funding"]),
                "exchange_lot_audit": _serialize_metrics(b["exchange_lot_audit"]),
                "lag_1bar_audit": _serialize_metrics(b["lag_1bar_audit"]),
                "inverted_placebo": _serialize_metrics(b["inverted_placebo"]),
                "random_placebos": [_serialize_metrics(r) for r in b["random_placebos"]],
                "gate_passed": b["gate"].all_passed,
                "gate_checks": b["gate"].checks,
                "gate_details": b["gate"].details,
            }
            for b in strategy_bundles
        ],
    }
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(json_payload, indent=2) + "\n", encoding="utf-8")
    return report_path


def write_oos_vault_report(
    *,
    report_path: Path,
    json_path: Path,
    strategy_id: str,
    venue_id: str,
    code_sha256: str,
    override_reason: str | None,
    base: PerformanceMetrics,
    stress_2x: PerformanceMetrics,
    ablate_0f: PerformanceMetrics,
    lot_audit: PerformanceMetrics,
    lag1_audit: PerformanceMetrics,
    scaled_065_base: PerformanceMetrics,
    scaled_065_2x: PerformanceMetrics,
    inverted: PerformanceMetrics,
    random_placebos: list[PerformanceMetrics],
    btc_base: PerformanceMetrics,
    btc_0f: PerformanceMetrics,
) -> Path:
    """Write comprehensive one-shot 2025-2026 OOS Vault verification report."""
    r_sharpes = sorted(m.sharpe_ann for m in random_placebos)
    med_r = r_sharpes[len(r_sharpes) // 2] if r_sharpes else 0.0
    max_r = r_sharpes[-1] if r_sharpes else 0.0

    lines: list[str] = [
        f"# One-Shot Out-of-Sample Vault Verification — `{strategy_id}` (`2025-01-01 → 2026-12-30 UTC`)",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}`",
        f"- **Venue Model:** `{venue_id}` (`$800` capital, `$10` min order / deadband)",
        f"- **Frozen Codebase SHA-256:** `{code_sha256}`",
        f"- **Unlock Mode:** `{'HUMAN_OVERRIDE: ' + override_reason if override_reason else 'IS_GATE_CERTIFICATE'}`",
        "",
        "## 1. Headline 2025–2026 OOS Results (Frozen Rules, Zero Re-Tuning)",
        "",
        "| Variant | Net PnL | Total Ret | CAGR | Sharpe | Daily PF | 4h MaxDD | Cons. t-stat | BTC PnL Corr | Ann Turn | 2025 | 2026 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    rows = [
        ("1.0x Baseline (`5+3 bps`)", base),
        ("1.0x `2x` Stress (`10+6 bps`)", stress_2x),
        ("1.0x `0`-Funding Ablation", ablate_0f),
        ("1.0x Live Binance Lot Filters", lot_audit),
        ("1.0x `+4h` Execution Lag", lag1_audit),
        ("0.65x Gross Baseline", scaled_065_base),
        ("0.65x Gross `2x` Stress", scaled_065_2x),
        ("Inverted-Sign Placebo (`-S`)", inverted),
        ("BTC B&H (w/ Perp Funding)", btc_base),
        ("BTC B&H (0-Funding Spot Eq)", btc_0f),
    ]
    for label, m in rows:
        lines.append(
            f"| {label} | {_fmt_usd(m.net_pnl_usd)} | {_fmt_pct(m.total_return_pct)} | {_fmt_pct(m.cagr_pct)} "
            f"| {m.sharpe_ann:.2f} | {_fmt_pf(m.pf_daily)} | {_fmt_pct(m.max_dd_4h_pct)} "
            f"| {m.t_stat_conservative:.2f} | {m.corr_daily_pnl_btc:+.3f} | {m.annualized_turnover_x:.1f}x "
            f"| {_fmt_usd(m.yearly_net_pnl_usd.get(2025, 0.0))} | {_fmt_usd(m.yearly_net_pnl_usd.get(2026, 0.0))} |"
        )

    lines.extend(
        [
            "",
            "## 2. OOS PnL Decomposition (`1.0x` Baseline vs `2x` Stress)",
            "",
            "| Mode | Price PnL | Funding PnL | Fee Cost | Slippage Cost | Net PnL | Liquidations | Min Margin Buf | Delist Closes | Orders | Deadband Skips |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for label, m in (("1.0x Baseline", base), ("1.0x 2x Stress", stress_2x), ("0.65x Baseline", scaled_065_base)):
        buf = "inf" if m.min_margin_buffer_ratio == float("inf") else f"{m.min_margin_buffer_ratio:.1f}x"
        lines.append(
            f"| {label} | {_fmt_usd(m.price_pnl_usd)} | {_fmt_usd(m.funding_pnl_usd)} "
            f"| -{_fmt_usd(m.fee_cost_usd)} | -{_fmt_usd(m.slippage_cost_usd)} | {_fmt_usd(m.net_pnl_usd)} "
            f"| {m.liquidation_event_count} | {buf} | {m.delist_event_count} "
            f"| {m.orders_executed} | {m.skipped_deadband_count} |"
        )

    lines.extend(
        [
            "",
            "## 3. OOS Placebo Comparison (`1.0x` Baseline)",
            "",
            f"- **Strategy OOS Sharpe / Net PnL:** `{base.sharpe_ann:.2f}` / `{_fmt_usd(base.net_pnl_usd)}`",
            f"- **Inverted-Sign Placebo OOS Sharpe / Net PnL:** `{inverted.sharpe_ann:.2f}` / `{_fmt_usd(inverted.net_pnl_usd)}` (Spread: `{base.sharpe_ann - inverted.sharpe_ann:+.2f}` Sharpe)",
            f"- **5-Seed Random Cross-Sectional Rank OOS Sharpe:** median `{med_r:.2f}`, max `{max_r:.2f}`",
        ]
    )

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _ser(m: PerformanceMetrics) -> dict[str, Any]:
        d = asdict(m)
        if d["pf_daily"] == float("inf"):
            d["pf_daily"] = "inf"
        if d["min_margin_buffer_ratio"] == float("inf"):
            d["min_margin_buffer_ratio"] = "inf"
        return d

    payload = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "strategy_id": strategy_id,
        "venue_id": venue_id,
        "code_sha256": code_sha256,
        "override_reason": override_reason,
        "baseline": _ser(base),
        "stress_2x": _ser(stress_2x),
        "ablate_0_funding": _ser(ablate_0f),
        "exchange_lot_audit": _ser(lot_audit),
        "lag_1bar_audit": _ser(lag1_audit),
        "scaled_065_baseline": _ser(scaled_065_base),
        "scaled_065_stress_2x": _ser(scaled_065_2x),
        "inverted_placebo": _ser(inverted),
        "random_placebos": [_ser(m) for m in random_placebos],
        "btc_benchmark_baseline": _ser(btc_base),
        "btc_benchmark_0_funding": _ser(btc_0f),
    }
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return report_path


def write_spot_perp_scorecard(
    *,
    report_path: Path,
    json_path: Path,
    stage_title: str,
    window_label: str,
    vault_status_note: str,
    venue_id: str,
    perp_leverage: float,
    code_sha256: str,
    years_cols: tuple[int, ...],
    strategy_bundles: list[dict[str, Any]],
    btc_benchmark_base: PerformanceMetrics,
    btc_benchmark_nofund: PerformanceMetrics,
    family_trials: int = 4,
    global_trials: int = 18,
) -> Path:
    """Write Spot-vs-Perp cash-and-carry scorecard (Markdown + JSON) with two-wallet diagnostics."""
    yr_hdr = " | ".join(str(y) for y in years_cols)
    yr_sep = " | ".join("---:" for _ in years_cols)

    lines: list[str] = [
        f"# {stage_title} (`{window_label}`)",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}`",
        f"- **Venue Model:** `{venue_id}` (`$800` segregated Spot + Futures wallets, `L_perp={perp_leverage:.1f}x`, live exchange lot filters **ON**)",
        f"- **Multiple-Testing Trials:** `M_family = {family_trials}`, `M_global = {global_trials}`",
        f"- **Frozen Codebase SHA-256:** `{code_sha256}`",
        f"- **Temporal Vault Status:** {vault_status_note}",
        "",
        "## 1. Headline Results — Baseline (`42 bps` RT) vs `2x` Stress (`84 bps` RT) vs Blended (`35 bps` RT)",
        "",
        f"| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t | DSR(4/18) | BTC Corr | Ann Turn | Cash % | {yr_hdr} | Gate |",
        f"| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | {yr_sep} | :---: |",
    ]

    for b in strategy_bundles:
        base: PerformanceMetrics = b["baseline"]
        st2x: PerformanceMetrics = b["stress_2x"]
        blnd: PerformanceMetrics = b["blended"]
        gate: GateCheckResult = b["gate"]
        verdict = "**PASS**" if gate.all_passed else "FAIL"

        for label, m, dsr_g, cash_pct, v_col in (
            ("Baseline (42bp RT)", base, b["dsr_global_base"], b["cash_parked_pct_base"], ""),
            ("2x Stress (84bp RT)", st2x, b["dsr_global_2x"], b["cash_parked_pct_2x"], verdict),
            ("Blended BNB (35bp)", blnd, b["dsr_global_blended"], b["cash_parked_pct_blended"], ""),
        ):
            yr_vals = " | ".join(_fmt_usd(m.yearly_net_pnl_usd.get(y, 0.0)) for y in years_cols)
            dsr_str = f"{m.deflated_sharpe_prob * 100:.0f}% / {dsr_g * 100:.0f}%"
            lines.append(
                f"| `{m.strategy_id}` | {label} | {_fmt_usd(m.net_pnl_usd)} | {_fmt_pct(m.total_return_pct)} "
                f"| {m.sharpe_ann:.2f} | {_fmt_pf(m.pf_daily)} | {_fmt_pct(m.max_dd_4h_pct)} "
                f"| {m.t_stat_conservative:.2f} | {dsr_str} | {m.corr_daily_pnl_btc:+.3f} "
                f"| {m.annualized_turnover_x:.1f}x | {_fmt_pct(cash_pct)} | {yr_vals} | {v_col} |"
            )

    for label, m in (("BTC B&H (w/ Perp Funding)", btc_benchmark_base), ("BTC B&H (0-Fund Spot Eq)", btc_benchmark_nofund)):
        yr_vals = " | ".join(_fmt_usd(m.yearly_net_pnl_usd.get(y, 0.0)) for y in years_cols)
        lines.append(
            f"| `{label}` | Benchmark | {_fmt_usd(m.net_pnl_usd)} | {_fmt_pct(m.total_return_pct)} "
            f"| {m.sharpe_ann:.2f} | {_fmt_pf(m.pf_daily)} | {_fmt_pct(m.max_dd_4h_pct)} "
            f"| {m.t_stat_conservative:.2f} | — | {m.corr_daily_pnl_btc:+.3f} "
            f"| {m.annualized_turnover_x:.1f}x | 0.00% | {yr_vals} | BENCH |"
        )

    lines.extend(
        [
            "",
            "## 2. Mandatory PnL Decomposition, `0`-Funding Ablation & `+4h` Lag Audit (Baseline)",
            "",
            "| Strategy | Basis Price PnL | Funding PnL | Spot Fee | Perp Fee | Total Slip | Net PnL | 0-Fund Net / Sharpe | +4h Lag Net / Sharpe |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |",
        ]
    )
    for b in strategy_bundles:
        m: PerformanceMetrics = b["baseline"]
        nf: PerformanceMetrics = b["ablate_0_funding"]
        lg: PerformanceMetrics = b["lag_1bar_audit"]
        lines.append(
            f"| `{m.strategy_id}` | {_fmt_usd(m.price_pnl_usd)} | {_fmt_usd(m.funding_pnl_usd)} "
            f"| -{_fmt_usd(b['spot_fee_base'])} | -{_fmt_usd(b['perp_fee_base'])} "
            f"| -{_fmt_usd(m.slippage_cost_usd)} | {_fmt_usd(m.net_pnl_usd)} "
            f"| {_fmt_usd(nf.net_pnl_usd)} / {nf.sharpe_ann:.2f} "
            f"| {_fmt_usd(lg.net_pnl_usd)} / {lg.sharpe_ann:.2f} |"
        )

    lines.extend(
        [
            "",
            "## 3. Placebo Verification (Worst-Carry Selection & 5-Seed 30d Random Pairs, Baseline)",
            "",
            "| Strategy | Strategy Sharpe / Net | Worst-Carry Sharpe / Net | Random 5-Seed Median / Max Sharpe | Random Max Net | Beats Placebos |",
            "| :--- | :---: | :---: | :---: | ---: | :---: |",
        ]
    )
    for b in strategy_bundles:
        m: PerformanceMetrics = b["baseline"]
        wc: PerformanceMetrics = b["worst_carry_placebo"]
        rands: list[PerformanceMetrics] = b["random_placebos"]
        rs = sorted(x.sharpe_ann for x in rands)
        med_s = rs[len(rs) // 2] if rs else 0.0
        max_s = rs[-1] if rs else 0.0
        max_p = max((x.net_pnl_usd for x in rands), default=0.0)
        gate: GateCheckResult = b["gate"]
        beats = gate.checks["beats_worst_carry_placebo"] and gate.checks["beats_5seed_random_placebo"]
        lines.append(
            f"| `{m.strategy_id}` | {m.sharpe_ann:.2f} / {_fmt_usd(m.net_pnl_usd)} "
            f"| {wc.sharpe_ann:.2f} / {_fmt_usd(wc.net_pnl_usd)} "
            f"| {med_s:.2f} / {max_s:.2f} | {_fmt_usd(max_p)} | {'PASS' if beats else 'FAIL'} |"
        )

    lines.extend(
        [
            "",
            "## 4. `$800` Segregated Two-Wallet Execution, Margin Defense & Safety Audit (`2x` Stress)",
            "",
            "| Strategy | Orders | Deadband Skips | Min-Not Skips | Int. Xfers | Margin Trims | Delists | Fut Liqs | Min Fut Buf | Max |Unit Delta| |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for b in strategy_bundles:
        m2: PerformanceMetrics = b["stress_2x"]
        buf = b["min_fut_buf_2x"]
        buf_str = "inf" if buf == float("inf") else f"{buf:.2f}x"
        lines.append(
            f"| `{m2.strategy_id}` | {m2.orders_executed} | {m2.skipped_deadband_count} "
            f"| {m2.skipped_min_notional_count} | {b['internal_transfers_2x']} | {b['margin_trims_2x']} "
            f"| {m2.delist_event_count} | {m2.liquidation_event_count} | {buf_str} "
            f"| {_fmt_pct(b['max_unit_delta_2x'])} |"
        )

    lines.extend(["", "## 5. Gate-by-Gate Audit Matrix", ""])
    for b in strategy_bundles:
        gate: GateCheckResult = b["gate"]
        failed = [k for k, v in gate.checks.items() if not v]
        status = "ALL GATES PASSED" if gate.all_passed else f"FAILED ({', '.join(failed)})"
        lines.append(f"- **`{gate.strategy_id}`:** {status}")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _ser(m: PerformanceMetrics) -> dict[str, Any]:
        d = asdict(m)
        if d["pf_daily"] == float("inf"):
            d["pf_daily"] = "inf"
        if d["min_margin_buffer_ratio"] == float("inf"):
            d["min_margin_buffer_ratio"] = "inf"
        return d

    payload = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "stage_title": stage_title,
        "window_label": window_label,
        "venue_id": venue_id,
        "code_sha256": code_sha256,
        "btc_benchmark_baseline": _ser(btc_benchmark_base),
        "btc_benchmark_0_funding": _ser(btc_benchmark_nofund),
        "strategies": [
            {
                "strategy_id": b["baseline"].strategy_id,
                "baseline": _ser(b["baseline"]),
                "stress_2x": _ser(b["stress_2x"]),
                "blended": _ser(b["blended"]),
                "ablate_0_funding": _ser(b["ablate_0_funding"]),
                "lag_1bar_audit": _ser(b["lag_1bar_audit"]),
                "worst_carry_placebo": _ser(b["worst_carry_placebo"]),
                "random_placebos": [_ser(r) for r in b["random_placebos"]],
                "cash_parked_pct_base": b["cash_parked_pct_base"],
                "cash_parked_pct_2x": b["cash_parked_pct_2x"],
                "margin_trims_2x": b["margin_trims_2x"],
                "min_fut_buf_2x": "inf" if b["min_fut_buf_2x"] == float("inf") else b["min_fut_buf_2x"],
                "gate_passed": b["gate"].all_passed,
                "gate_checks": b["gate"].checks,
                "gate_details": b["gate"].details,
            }
            for b in strategy_bundles
        ],
    }
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return report_path


def write_cross_venue_scorecard(
    *,
    report_path: Path,
    json_path: Path,
    stage_title: str,
    window_label: str,
    vault_status_note: str,
    venue_id: str,
    per_venue_leverage: float,
    code_sha256: str,
    years_cols: tuple[int, ...],
    strategy_bundles: list[dict[str, Any]],
    btc_benchmark_base: PerformanceMetrics,
    btc_benchmark_nofund: PerformanceMetrics,
    family_trials: int = 4,
    global_trials: int = 22,
) -> Path:
    """Write Cross-Exchange Perp Funding Arbitrage scorecard (Markdown + JSON)."""
    yr_hdr = " | ".join(str(y) for y in years_cols)
    yr_sep = " | ".join("---:" for _ in years_cols)

    lines: list[str] = [
        f"# {stage_title} (`{window_label}`)",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}`",
        f"- **Venue Model:** `{venue_id}` (`$400` Binance + `$400` Bybit + escrow, `L_venue={per_venue_leverage:.1f}x`, live dual-venue lot filters **ON**)",
        f"- **Multiple-Testing Trials:** `M_family = {family_trials}`, `M_global = {global_trials}`",
        f"- **Frozen Codebase SHA-256:** `{code_sha256}`",
        f"- **Temporal Vault Status:** {vault_status_note}",
        "",
        "## 1. Headline Results — Baseline (`33 bps` RT) vs `2x` Stress (`66 bps` RT) vs Blended (`24.5 bps` RT)",
        "",
        f"| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t | DSR({family_trials}/{global_trials}) | BTC Corr | Ann Turn | Cash % | {yr_hdr} | Gate |",
        f"| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | {yr_sep} | :---: |",
    ]

    for b in strategy_bundles:
        base: PerformanceMetrics = b["baseline"]
        st2x: PerformanceMetrics = b["stress_2x"]
        blnd: PerformanceMetrics = b["blended"]
        gate: GateCheckResult = b["gate"]
        verdict = "**PASS**" if gate.all_passed else "FAIL"

        for label, m, dsr_g, cash_pct, v_col in (
            ("Baseline (33bp RT)", base, b["dsr_global_base"], b["cash_parked_pct_base"], ""),
            ("2x Stress (66bp RT)", st2x, b["dsr_global_2x"], b["cash_parked_pct_2x"], verdict),
            ("Blended 50% (24.5bp)", blnd, b["dsr_global_blended"], b["cash_parked_pct_blended"], ""),
        ):
            yr_vals = " | ".join(_fmt_usd(m.yearly_net_pnl_usd.get(y, 0.0)) for y in years_cols)
            dsr_str = f"{m.deflated_sharpe_prob * 100:.0f}% / {dsr_g * 100:.0f}%"
            lines.append(
                f"| `{m.strategy_id}` | {label} | {_fmt_usd(m.net_pnl_usd)} | {_fmt_pct(m.total_return_pct)} "
                f"| {m.sharpe_ann:.2f} | {_fmt_pf(m.pf_daily)} | {_fmt_pct(m.max_dd_4h_pct)} "
                f"| {m.t_stat_conservative:.2f} | {dsr_str} | {m.corr_daily_pnl_btc:+.3f} "
                f"| {m.annualized_turnover_x:.1f}x | {_fmt_pct(cash_pct)} | {yr_vals} | {v_col} |"
            )

    for label, m in (("BTC B&H (w/ Perp Funding)", btc_benchmark_base), ("BTC B&H (0-Fund Spot Eq)", btc_benchmark_nofund)):
        yr_vals = " | ".join(_fmt_usd(m.yearly_net_pnl_usd.get(y, 0.0)) for y in years_cols)
        lines.append(
            f"| `{label}` | Benchmark | {_fmt_usd(m.net_pnl_usd)} | {_fmt_pct(m.total_return_pct)} "
            f"| {m.sharpe_ann:.2f} | {_fmt_pf(m.pf_daily)} | {_fmt_pct(m.max_dd_4h_pct)} "
            f"| {m.t_stat_conservative:.2f} | — | {m.corr_daily_pnl_btc:+.3f} "
            f"| {m.annualized_turnover_x:.1f}x | 0.00% | {yr_vals} | BENCH |"
        )

    lines.extend(
        [
            "",
            "## 2. Mandatory PnL Decomposition, `0`-Funding Ablation & `+4h` Lag Audit (Baseline)",
            "",
            "| Strategy | Basis Price PnL | Funding PnL | BN Fee | BY Fee | Xfer Fee | Total Slip | Net PnL | 0-Fund Net / Sharpe | +4h Lag Net / Sharpe |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |",
        ]
    )
    for b in strategy_bundles:
        m: PerformanceMetrics = b["baseline"]
        nf: PerformanceMetrics = b["ablate_0_funding"]
        lg: PerformanceMetrics = b["lag_1bar_audit"]
        lines.append(
            f"| `{m.strategy_id}` | {_fmt_usd(m.price_pnl_usd)} | {_fmt_usd(m.funding_pnl_usd)} "
            f"| -{_fmt_usd(b['bn_fee_base'])} | -{_fmt_usd(b['by_fee_base'])} | -{_fmt_usd(b['xfer_fee_base'])} "
            f"| -{_fmt_usd(m.slippage_cost_usd)} | {_fmt_usd(m.net_pnl_usd)} "
            f"| {_fmt_usd(nf.net_pnl_usd)} / {nf.sharpe_ann:.2f} "
            f"| {_fmt_usd(lg.net_pnl_usd)} / {lg.sharpe_ann:.2f} |"
        )

    lines.extend(
        [
            "",
            "## 3. Placebo Verification (Inverted Direction & 5-Seed 30d Random Pairs, Baseline)",
            "",
            "| Strategy | Strategy Sharpe / Net | Inverted-Dir Sharpe / Net | Random 5-Seed Median / Max Sharpe | Random Max Net | Beats Placebos |",
            "| :--- | :---: | :---: | :---: | ---: | :---: |",
        ]
    )
    for b in strategy_bundles:
        m: PerformanceMetrics = b["baseline"]
        inv: PerformanceMetrics = b["inverted_placebo"]
        rands: list[PerformanceMetrics] = b["random_placebos"]
        rs = sorted(x.sharpe_ann for x in rands)
        med_s = rs[len(rs) // 2] if rs else 0.0
        max_s = rs[-1] if rs else 0.0
        max_p = max((x.net_pnl_usd for x in rands), default=0.0)
        gate: GateCheckResult = b["gate"]
        beats = gate.checks["beats_inverted_dir_placebo"] and gate.checks["beats_5seed_random_placebo"]
        lines.append(
            f"| `{m.strategy_id}` | {m.sharpe_ann:.2f} / {_fmt_usd(m.net_pnl_usd)} "
            f"| {inv.sharpe_ann:.2f} / {_fmt_usd(inv.net_pnl_usd)} "
            f"| {med_s:.2f} / {max_s:.2f} | {_fmt_usd(max_p)} | {'PASS' if beats else 'FAIL'} |"
        )

    lines.extend(
        [
            "",
            "## 4. Split-Collateral Execution, Escrow Transfers & Dual-Venue Safety Audit (`2x` Stress)",
            "",
            "| Strategy | Orders | DB Skips | Xfers | Trims | De-Peg Exits | Delists | BN / BY Liqs | Min BN Buf | Min BY Buf | Max |Unit Delta| |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: |",
        ]
    )
    for b in strategy_bundles:
        m2: PerformanceMetrics = b["stress_2x"]
        bnb = "inf" if b["min_bn_buf_2x"] == float("inf") else f"{b['min_bn_buf_2x']:.2f}x"
        byb = "inf" if b["min_by_buf_2x"] == float("inf") else f"{b['min_by_buf_2x']:.2f}x"
        lines.append(
            f"| `{m2.strategy_id}` | {m2.orders_executed} | {m2.skipped_deadband_count} "
            f"| {b['transfers_2x']} | {b['margin_trims_2x']} | {b['depeg_exits_2x']} "
            f"| {m2.delist_event_count} | {b['bn_liqs_2x']} / {b['by_liqs_2x']} "
            f"| {bnb} | {byb} | {_fmt_pct(b['max_unit_delta_2x'])} |"
        )

    lines.extend(["", "## 5. Gate-by-Gate Audit Matrix", ""])
    for b in strategy_bundles:
        gate: GateCheckResult = b["gate"]
        failed = [k for k, v in gate.checks.items() if not v]
        status = "ALL GATES PASSED" if gate.all_passed else f"FAILED ({', '.join(failed)})"
        lines.append(f"- **`{gate.strategy_id}`:** {status}")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _ser(m: PerformanceMetrics) -> dict[str, Any]:
        d = asdict(m)
        if d["pf_daily"] == float("inf"):
            d["pf_daily"] = "inf"
        if d["min_margin_buffer_ratio"] == float("inf"):
            d["min_margin_buffer_ratio"] = "inf"
        return d

    payload = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "stage_title": stage_title,
        "window_label": window_label,
        "venue_id": venue_id,
        "code_sha256": code_sha256,
        "btc_benchmark_baseline": _ser(btc_benchmark_base),
        "btc_benchmark_0_funding": _ser(btc_benchmark_nofund),
        "strategies": [
            {
                "strategy_id": b["baseline"].strategy_id,
                "baseline": _ser(b["baseline"]),
                "stress_2x": _ser(b["stress_2x"]),
                "blended": _ser(b["blended"]),
                "ablate_0_funding": _ser(b["ablate_0_funding"]),
                "lag_1bar_audit": _ser(b["lag_1bar_audit"]),
                "inverted_placebo": _ser(b["inverted_placebo"]),
                "random_placebos": [_ser(r) for r in b["random_placebos"]],
                "cash_parked_pct_base": b["cash_parked_pct_base"],
                "cash_parked_pct_2x": b["cash_parked_pct_2x"],
                "transfers_2x": b["transfers_2x"],
                "margin_trims_2x": b["margin_trims_2x"],
                "depeg_exits_2x": b["depeg_exits_2x"],
                "min_bn_buf_2x": "inf" if b["min_bn_buf_2x"] == float("inf") else b["min_bn_buf_2x"],
                "min_by_buf_2x": "inf" if b["min_by_buf_2x"] == float("inf") else b["min_by_buf_2x"],
                "gate_passed": b["gate"].all_passed,
                "gate_checks": b["gate"].checks,
                "gate_details": b["gate"].details,
            }
            for b in strategy_bundles
        ],
    }
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return report_path
