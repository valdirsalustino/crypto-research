"""CLI entrypoint for downloading data, auditing coverage, running Wave-1 IS, and OOS unlock."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import typer
from rich.console import Console

from crypto_cs.config import VenueConfig, WaveConfig
from crypto_cs.data.downloader import (
    download_binance_public_dataset,
    download_premium_index_dataset,
)
from crypto_cs.data.portal import MarketDataPortal
from crypto_cs.engine.simulator import build_strategy_context, run_btc_buy_and_hold, run_simulation
from crypto_cs.evaluation.gates import evaluate_is_gates
from crypto_cs.evaluation.metrics import evaluate_simulation, extract_btc_daily_returns
from crypto_cs.evaluation.reporting import (
    write_data_audit_report,
    write_oos_vault_report,
    write_wave1_is_report,
)
from crypto_cs.strategies.base import build_strategy_from_spec
from crypto_cs.strategies.placebos import InvertedSignStrategy, RandomRankPlaceboStrategy
from crypto_cs.vault import (
    VaultLockError,
    authorize_oos_vault,
    compute_codebase_hash,
    write_is_gate_certificate,
)

app = typer.Typer(help="Cross-sectional crypto perpetual futures quantitative research engine.")
console = Console()


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")


@app.command("download")
def cmd_download(
    data_root: Path = typer.Option(Path("data"), help="Root directory for local Parquet lake."),
    artifacts_dir: Path = typer.Option(Path("artifacts"), help="Directory for audit report."),
    min_symbols: int = typer.Option(70, help="Minimum anti-survivorship symbols to download."),
    max_symbols: int = typer.Option(85, help="Maximum anti-survivorship symbols to download."),
    concurrency: int = typer.Option(24, help="Concurrent HTTP connections for data.binance.vision."),
    verify_checksums: bool = typer.Option(False, help="Verify SHA-256 .CHECKSUM for each ZIP."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Download 100% free Binance USDT-M public klines, mark klines, and funding rates."""
    _configure_logging(verbose)
    summary = asyncio.run(
        download_binance_public_dataset(
            data_root=data_root,
            target_min_symbols=min_symbols,
            target_max_symbols=max_symbols,
            concurrency=concurrency,
            verify_checksums=verify_checksums,
        )
    )
    report_path = write_data_audit_report(data_root, artifacts_dir / "data_audit_report.md")
    console.print(
        f"[bold green]Download complete:[/bold green] {summary.symbols_count} symbols "
        f"({len(summary.delisted_symbols)} delisted/migrated), "
        f"4h={summary.klines_4h_rows:,}, 1d={summary.klines_1d_rows:,}, "
        f"mark={summary.mark_4h_rows:,}, funding={summary.funding_rows:,}. "
        f"Audit report -> {report_path}"
    )


@app.command("download-premium")
def cmd_download_premium(
    data_root: Path = typer.Option(Path("data"), help="Root directory for local Parquet lake."),
    concurrency: int = typer.Option(32, help="Concurrent HTTP connections for data.binance.vision."),
    verify_checksums: bool = typer.Option(False, help="Verify SHA-256 .CHECKSUM for each ZIP."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Incrementally download signed 4h perpetual-spot premiumIndexKlines for the frozen universe."""
    _configure_logging(verbose)
    summary = asyncio.run(
        download_premium_index_dataset(
            data_root=data_root,
            concurrency=concurrency,
            verify_checksums=verify_checksums,
        )
    )
    console.print(
        f"[bold green]Premium index download complete:[/bold green] {summary.symbols_count} symbols, "
        f"rows={summary.premium_4h_rows:,}, daily_patches={summary.patched_symbol_days}."
    )


@app.command("audit-data")
def cmd_audit_data(
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """Regenerate Markdown data coverage and survivorship report from curated Parquet tables."""
    report_path = write_data_audit_report(data_root, artifacts_dir / "data_audit_report.md")
    console.print(f"[green]Wrote data audit report to {report_path}[/green]")


@app.command("run-is")
def cmd_run_is(
    venue_config: Path = typer.Option(Path("configs/venues/binance_usdtm.toml")),
    wave_config: Path = typer.Option(Path("configs/preregistered_wave1.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
    gross_leverage: float | None = typer.Option(None, help="Optional override (e.g. 1.5x audit)."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run all pre-registered Wave-1 IS backtests (2022-2024 ONLY), ablations, and placebos."""
    _configure_logging(verbose)
    venue = VenueConfig.from_toml(venue_config)
    if gross_leverage is not None:
        venue = venue.with_overrides(target_gross_leverage=gross_leverage)
    wave = WaveConfig.from_toml(wave_config)

    portal = MarketDataPortal(data_root)
    # Strictly IS-only: portal enforces end_ts <= IS_END_UTC with VaultToken=None
    panel = portal.load_panel(
        start_ts=wave.warmup_start_utc,
        end_ts=wave.is_end_utc,
        vault_token=None,
    )
    btc_daily = extract_btc_daily_returns(panel, symbol="BTCUSDT")
    shared_ctx = build_strategy_context(panel, venue, vol_lookback_days=14)

    btc_res_base = run_btc_buy_and_hold(
        panel=panel,
        venue=venue,
        friction=venue.baseline_friction,
        eval_start_utc=wave.is_start_utc,
        eval_end_utc=wave.is_end_utc,
        ablate_funding_pnl=False,
    )
    btc_res_nofund = run_btc_buy_and_hold(
        panel=panel,
        venue=venue,
        friction=venue.baseline_friction,
        eval_start_utc=wave.is_start_utc,
        eval_end_utc=wave.is_end_utc,
        ablate_funding_pnl=True,
    )
    btc_m_base = evaluate_simulation(btc_res_base, btc_daily)
    btc_m_nofund = evaluate_simulation(btc_res_nofund, btc_daily)

    # Pre-run 5-seed random placebos once per unique (cadence, hysteresis, vol_target) overlay tuple
    random_cache: dict[tuple, list] = {}
    unique_overlays = sorted(
        {
            (
                s.rebalance_hours,
                s.hold_buffer_rank,
                s.vol_target_ann,
                s.vol_target_min_scale,
                s.vol_target_max_scale,
            )
            for s in wave.strategies
        },
        key=lambda t: (t[0], t[1] or 0, t[2] or 0.0, t[3], t[4]),
    )
    for ov_key in unique_overlays:
        cadence_h, buf_r, vt_ann, vt_min, vt_max = ov_key
        r_list = []
        for seed in wave.gates.random_placebo_seeds:
            r_strat = RandomRankPlaceboStrategy(seed=seed, rebalance_hours=cadence_h)
            r_res = run_simulation(
                panel=panel,
                strategy=r_strat,
                venue=venue,
                friction=venue.baseline_friction,
                eval_start_utc=wave.is_start_utc,
                eval_end_utc=wave.is_end_utc,
                hold_buffer_rank=buf_r,
                vol_target_ann=vt_ann,
                vol_target_min_scale=vt_min,
                vol_target_max_scale=vt_max,
                context=shared_ctx,
            )
            r_list.append(evaluate_simulation(r_res, btc_daily, num_trials=wave.gates.cumulative_trials))
        random_cache[ov_key] = r_list

    venue_lot_audit = venue.with_overrides(enforce_exchange_lot_filters=True)
    code_sha = compute_codebase_hash(Path.cwd())
    bundles = []
    passing_strategies = []

    for spec in wave.strategies:
        strat = build_strategy_from_spec(spec)
        ov_kwargs = {
            "hold_buffer_rank": spec.hold_buffer_rank,
            "vol_target_ann": spec.vol_target_ann,
            "vol_target_min_scale": spec.vol_target_min_scale,
            "vol_target_max_scale": spec.vol_target_max_scale,
        }
        ov_key = (
            spec.rebalance_hours,
            spec.hold_buffer_rank,
            spec.vol_target_ann,
            spec.vol_target_min_scale,
            spec.vol_target_max_scale,
        )
        console.print(f"Running IS evaluation for [bold cyan]{strat.strategy_id}[/bold cyan]...")

        res_base = run_simulation(
            panel=panel,
            strategy=strat,
            venue=venue,
            friction=venue.baseline_friction,
            eval_start_utc=wave.is_start_utc,
            eval_end_utc=wave.is_end_utc,
            context=shared_ctx,
            **ov_kwargs,
        )
        res_2x = run_simulation(
            panel=panel,
            strategy=strat,
            venue=venue,
            friction=venue.stress_2x_friction,
            eval_start_utc=wave.is_start_utc,
            eval_end_utc=wave.is_end_utc,
            context=shared_ctx,
            **ov_kwargs,
        )
        res_0f = run_simulation(
            panel=panel,
            strategy=strat,
            venue=venue,
            friction=venue.baseline_friction,
            eval_start_utc=wave.is_start_utc,
            eval_end_utc=wave.is_end_utc,
            ablate_funding_pnl=True,
            context=shared_ctx,
            **ov_kwargs,
        )
        res_lot = run_simulation(
            panel=panel,
            strategy=strat,
            venue=venue_lot_audit,
            friction=venue.baseline_friction,
            eval_start_utc=wave.is_start_utc,
            eval_end_utc=wave.is_end_utc,
            context=shared_ctx,
            **ov_kwargs,
        )
        res_lag1 = run_simulation(
            panel=panel,
            strategy=strat,
            venue=venue,
            friction=venue.baseline_friction,
            eval_start_utc=wave.is_start_utc,
            eval_end_utc=wave.is_end_utc,
            execution_lag_bars=1,
            context=shared_ctx,
            **ov_kwargs,
        )
        inv_res = run_simulation(
            panel=panel,
            strategy=InvertedSignStrategy(strat),
            venue=venue,
            friction=venue.baseline_friction,
            eval_start_utc=wave.is_start_utc,
            eval_end_utc=wave.is_end_utc,
            context=shared_ctx,
            **ov_kwargs,
        )

        m_trials = wave.gates.cumulative_trials
        m_base = evaluate_simulation(res_base, btc_daily, num_trials=m_trials)
        m_2x = evaluate_simulation(res_2x, btc_daily, num_trials=m_trials)
        m_0f = evaluate_simulation(res_0f, btc_daily, num_trials=m_trials)
        m_lot = evaluate_simulation(res_lot, btc_daily, num_trials=m_trials)
        m_lag1 = evaluate_simulation(res_lag1, btc_daily, num_trials=m_trials)
        m_inv = evaluate_simulation(inv_res, btc_daily, num_trials=m_trials)
        r_placebos = random_cache[ov_key]

        gate_res = evaluate_is_gates(
            baseline_metrics=m_base,
            stress_2x_metrics=m_2x,
            inverted_placebo_metrics=m_inv,
            random_placebo_metrics=r_placebos,
            gates=wave.gates,
        )
        if gate_res.all_passed:
            passing_strategies.append((strat.strategy_id, m_2x, gate_res))

        bundles.append(
            {
                "baseline": m_base,
                "stress_2x": m_2x,
                "ablate_0_funding": m_0f,
                "exchange_lot_audit": m_lot,
                "lag_1bar_audit": m_lag1,
                "inverted_placebo": m_inv,
                "random_placebos": r_placebos,
                "gate": gate_res,
            }
        )

    wave_slug = wave_config.stem.removeprefix("preregistered_")
    wave_title = wave_slug.replace("wave", "Wave-").replace("_", " ").strip()
    suffix = f"_lev{gross_leverage:.1f}x" if gross_leverage is not None else ""
    md_path = artifacts_dir / f"{wave_slug}_is_scorecard{suffix}.md"
    json_path = artifacts_dir / f"{wave_slug}_is_scorecard{suffix}.json"
    write_wave1_is_report(
        report_path=md_path,
        json_path=json_path,
        venue_id=venue.venue_id,
        gross_leverage=venue.target_gross_leverage,
        code_sha256=code_sha,
        strategy_bundles=bundles,
        btc_benchmark_base=btc_m_base,
        btc_benchmark_nofund=btc_m_nofund,
        wave_title=wave_title,
        cumulative_trials=wave.gates.cumulative_trials,
    )

    # Single-champion pre-ranked rule: highest 2x-stress t_stat_conservative, tie-break lowest 4h MaxDD
    if gross_leverage is None and passing_strategies:
        passing_strategies.sort(
            key=lambda item: (-item[1].t_stat_conservative, item[1].max_dd_4h_pct, item[0])
        )
        best_id, _, best_gate = passing_strategies[0]
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "is_gate_certificate.json",
            strategy_id=best_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=best_gate.details,
        )
        console.print(
            f"[bold green]IS GATE PASSED ({len(passing_strategies)} eligible; single champion = {best_id})![/bold green] "
            "Certificate written. OOS vault remains LOCKED until explicit human approval."
        )
    else:
        console.print("[bold yellow]No strategy passed all hard IS gates — OOS vault remains LOCKED.[/bold yellow]")
    console.print(f"Report written -> {md_path}")


@app.command("unlock-oos")
def cmd_unlock_oos(
    strategy_id: str = typer.Option(..., help="Frozen strategy ID to evaluate on 2025-2026 OOS."),
    allow_vault_oos: bool = typer.Option(
        False,
        "--allow-vault-oos",
        help="Required explicit confirmation to unlock 2025-2026 OOS vault.",
    ),
    human_override_reason: str | None = typer.Option(
        None,
        "--human-override-reason",
        help="Explicit audit justification if unlocking OOS without a passing IS certificate.",
    ),
    venue_config: Path = typer.Option(Path("configs/venues/binance_usdtm.toml")),
    wave_config: Path = typer.Option(Path("configs/preregistered_wave1.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot locked OOS vault evaluation (requires --allow-vault-oos + certificate or explicit override)."""
    code_sha = compute_codebase_hash(Path.cwd())
    try:
        token = authorize_oos_vault(
            allow_vault_oos=allow_vault_oos,
            certificate_path=artifacts_dir / "is_gate_certificate.json",
            strategy_id=strategy_id,
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    venue = VenueConfig.from_toml(venue_config)
    wave = WaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    if strategy_id not in spec_map:
        console.print(f"[red]Unknown strategy_id={strategy_id} in {wave_config}[/red]")
        raise typer.Exit(code=1)

    portal = MarketDataPortal(data_root)
    # Include 45-day warmup prior to 2025-01-01 so OOS trading starts cleanly on 2025-01-01 00:00 UTC
    from datetime import timedelta

    oos_warmup = wave.oos_start_utc - timedelta(days=45)
    panel = portal.load_panel(
        start_ts=oos_warmup,
        end_ts=wave.oos_end_utc,
        vault_token=token,
    )
    btc_daily = extract_btc_daily_returns(panel, symbol="BTCUSDT")
    shared_ctx = build_strategy_context(panel, venue, vol_lookback_days=14)

    spec = spec_map[strategy_id]
    strat = build_strategy_from_spec(spec)
    ov_kwargs = {
        "hold_buffer_rank": spec.hold_buffer_rank,
        "vol_target_ann": spec.vol_target_ann,
        "vol_target_min_scale": spec.vol_target_min_scale,
        "vol_target_max_scale": spec.vol_target_max_scale,
    }

    res_base = run_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc, context=shared_ctx, **ov_kwargs,
    )
    res_2x = run_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.stress_2x_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc, context=shared_ctx, **ov_kwargs,
    )
    res_0f = run_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc,
        ablate_funding_pnl=True, context=shared_ctx, **ov_kwargs,
    )
    res_lot = run_simulation(
        panel=panel, strategy=strat, venue=venue.with_overrides(enforce_exchange_lot_filters=True),
        friction=venue.baseline_friction, eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc,
        context=shared_ctx, **ov_kwargs,
    )
    res_lag1 = run_simulation(
        panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc,
        execution_lag_bars=1, context=shared_ctx, **ov_kwargs,
    )
    venue_065 = venue.with_overrides(target_gross_leverage=0.65)
    res_065_base = run_simulation(
        panel=panel, strategy=strat, venue=venue_065, friction=venue.baseline_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc, context=shared_ctx, **ov_kwargs,
    )
    res_065_2x = run_simulation(
        panel=panel, strategy=strat, venue=venue_065, friction=venue.stress_2x_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc, context=shared_ctx, **ov_kwargs,
    )
    res_inv = run_simulation(
        panel=panel, strategy=InvertedSignStrategy(strat), venue=venue, friction=venue.baseline_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc, context=shared_ctx, **ov_kwargs,
    )
    r_metrics = []
    for seed in wave.gates.random_placebo_seeds:
        r_res = run_simulation(
            panel=panel, strategy=RandomRankPlaceboStrategy(seed=seed, rebalance_hours=spec.rebalance_hours),
            venue=venue, friction=venue.baseline_friction, eval_start_utc=wave.oos_start_utc,
            eval_end_utc=wave.oos_end_utc, context=shared_ctx, **ov_kwargs,
        )
        r_metrics.append(evaluate_simulation(r_res, btc_daily))

    btc_res_b = run_btc_buy_and_hold(
        panel=panel, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc, ablate_funding_pnl=False,
    )
    btc_res_0f = run_btc_buy_and_hold(
        panel=panel, venue=venue, friction=venue.baseline_friction,
        eval_start_utc=wave.oos_start_utc, eval_end_utc=wave.oos_end_utc, ablate_funding_pnl=True,
    )

    m_base = evaluate_simulation(res_base, btc_daily)
    m_2x = evaluate_simulation(res_2x, btc_daily)
    md_out = artifacts_dir / f"oos_vault_report_{strategy_id}.md"
    json_out = artifacts_dir / f"oos_vault_report_{strategy_id}.json"
    write_oos_vault_report(
        report_path=md_out,
        json_path=json_out,
        strategy_id=strategy_id,
        venue_id=venue.venue_id,
        code_sha256=code_sha,
        override_reason=human_override_reason,
        base=m_base,
        stress_2x=m_2x,
        ablate_0f=evaluate_simulation(res_0f, btc_daily),
        lot_audit=evaluate_simulation(res_lot, btc_daily),
        lag1_audit=evaluate_simulation(res_lag1, btc_daily),
        scaled_065_base=evaluate_simulation(res_065_base, btc_daily),
        scaled_065_2x=evaluate_simulation(res_065_2x, btc_daily),
        inverted=evaluate_simulation(res_inv, btc_daily),
        random_placebos=r_metrics,
        btc_base=evaluate_simulation(btc_res_b, btc_daily),
        btc_0f=evaluate_simulation(btc_res_0f, btc_daily),
    )
    console.print(
        f"[bold green]One-Shot OOS Evaluation ({strategy_id}, 2025-2026):[/bold green]\n"
        f"  1.0x Baseline: Net PnL=${m_base.net_pnl_usd:,.2f}, Sharpe={m_base.sharpe_ann:.2f}, "
        f"PF={m_base.pf_daily:.2f}, 4h MaxDD={m_base.max_dd_4h_pct*100:.2f}%\n"
        f"  1.0x 2x Stress: Net PnL=${m_2x.net_pnl_usd:,.2f}, Sharpe={m_2x.sharpe_ann:.2f}, "
        f"PF={m_2x.pf_daily:.2f}, 4h MaxDD={m_2x.max_dd_4h_pct*100:.2f}%\n"
        f"  Full report -> {md_out}"
    )


if __name__ == "__main__":
    app()
