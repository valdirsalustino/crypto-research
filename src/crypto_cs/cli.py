"""CLI entrypoint for downloading data, auditing coverage, running Wave-1 IS, and OOS unlock."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import typer
from rich.console import Console

from crypto_cs.config import (
    CrossVenueVenueConfig,
    CrossVenueWaveConfig,
    SpotPerpVenueConfig,
    SpotPerpWaveConfig,
    VenueConfig,
    WaveConfig,
)
from crypto_cs.data.bybit_downloader import download_bybit_public_dataset
from crypto_cs.data.downloader import (
    download_binance_public_dataset,
    download_premium_index_dataset,
)
from crypto_cs.data.oiflush_downloader import download_p3_oiflush_dataset
from crypto_cs.data.portal import MarketDataPortal
from crypto_cs.data.spot_downloader import download_binance_spot_dataset
from crypto_cs.engine.cross_venue_simulator import (
    build_cross_venue_context,
    run_cross_venue_simulation,
)
from crypto_cs.engine.oiflush_simulator import (
    P3WaveConfig,
    evaluate_p3_tier1_gates,
    load_p3_dataset_from_parquet,
    run_p3_simulation,
    write_p3_tier1_scorecard,
)
from crypto_cs.engine.oimom_simulator import (
    P4WaveConfig,
    load_p4_dataset_from_parquet,
    run_p4_simulation,
    write_p4_scorecard,
)
from crypto_cs.engine.simulator import build_strategy_context, run_btc_buy_and_hold, run_simulation
from crypto_cs.engine.spot_perp_simulator import build_spot_perp_context, run_spot_perp_simulation
from crypto_cs.evaluation.gates import (
    evaluate_cross_venue_gates,
    evaluate_is_gates,
    evaluate_spot_perp_gates,
)
from crypto_cs.evaluation.metrics import (
    aggregate_utc_daily,
    compute_deflated_sharpe_ratio,
    evaluate_simulation,
    extract_btc_daily_returns,
)
from crypto_cs.evaluation.reporting import (
    write_cross_venue_scorecard,
    write_data_audit_report,
    write_oos_vault_report,
    write_spot_perp_scorecard,
    write_wave1_is_report,
)
from crypto_cs.strategies.base import build_strategy_from_spec
from crypto_cs.strategies.cross_venue_carry import (
    InvertedDirectionCrossVenuePlacebo,
    RandomCrossVenuePlacebo,
    build_cross_venue_strategy_from_spec,
)
from crypto_cs.strategies.placebos import InvertedSignStrategy, RandomRankPlaceboStrategy
from crypto_cs.strategies.spot_perp_carry import (
    RandomPairPlaceboStrategy,
    WorstCarryPairPlaceboStrategy,
    build_spot_perp_strategy_from_spec,
)
from crypto_cs.vault import (
    VaultLockError,
    authorize_oos_vault,
    authorize_stage_vault,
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
    start_ym: str = typer.Option("2020-11", help="Earliest monthly archive YYYY-MM to fetch."),
    min_symbols: int = typer.Option(70, help="Minimum anti-survivorship symbols to download."),
    max_symbols: int = typer.Option(95, help="Maximum anti-survivorship symbols to download."),
    concurrency: int = typer.Option(24, help="Concurrent HTTP connections for data.binance.vision."),
    verify_checksums: bool = typer.Option(False, help="Verify SHA-256 .CHECKSUM for each ZIP."),
    refresh_discovery: bool = typer.Option(
        False,
        "--refresh-discovery",
        help="Re-probe S3 including 2021 months and union new symbols into discovered_symbols.json.",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Download 100% free Binance USDT-M public klines, mark klines, and funding rates."""
    _configure_logging(verbose)
    summary = asyncio.run(
        download_binance_public_dataset(
            data_root=data_root,
            start_ym=start_ym,
            target_min_symbols=min_symbols,
            target_max_symbols=max_symbols,
            concurrency=concurrency,
            verify_checksums=verify_checksums,
            refresh_discovery=refresh_discovery,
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
    start_ym: str = typer.Option("2020-11", help="Earliest monthly archive YYYY-MM to fetch."),
    concurrency: int = typer.Option(32, help="Concurrent HTTP connections for data.binance.vision."),
    verify_checksums: bool = typer.Option(False, help="Verify SHA-256 .CHECKSUM for each ZIP."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Incrementally download signed 4h perpetual-spot premiumIndexKlines for the frozen universe."""
    _configure_logging(verbose)
    summary = asyncio.run(
        download_premium_index_dataset(
            data_root=data_root,
            start_ym=start_ym,
            concurrency=concurrency,
            verify_checksums=verify_checksums,
        )
    )
    console.print(
        f"[bold green]Premium index download complete:[/bold green] {summary.symbols_count} symbols, "
        f"rows={summary.premium_4h_rows:,}, daily_patches={summary.patched_symbol_days}."
    )


@app.command("download-spot")
def cmd_download_spot(
    data_root: Path = typer.Option(Path("data"), help="Root directory for local Parquet lake."),
    artifacts_dir: Path = typer.Option(Path("artifacts"), help="Directory for audit report."),
    start_ym: str = typer.Option("2020-11", help="Earliest monthly Spot archive YYYY-MM to fetch."),
    concurrency: int = typer.Option(32, help="Concurrent HTTP connections for data.binance.vision."),
    verify_checksums: bool = typer.Option(False, help="Verify SHA-256 .CHECKSUM for each ZIP."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Download zero-API-key Binance Spot 4h klines and lot filters matched to USDT-M Perps."""
    _configure_logging(verbose)
    summary = asyncio.run(
        download_binance_spot_dataset(
            data_root=data_root,
            start_ym=start_ym,
            concurrency=concurrency,
            verify_checksums=verify_checksums,
        )
    )
    report_path = write_data_audit_report(data_root, artifacts_dir / "data_audit_report.md")
    console.print(
        f"[bold green]Spot 4h download complete:[/bold green] matched {summary.spot_symbols_matched}/"
        f"{summary.perp_symbols_requested} symbols ({len(summary.multiplier_1000_symbols)} with 1000x bundle map), "
        f"rows={summary.spot_4h_rows:,}, daily_patches={summary.patched_symbol_days}. "
        f"Audit report -> {report_path}"
    )


@app.command("download-bybit")
def cmd_download_bybit(
    data_root: Path = typer.Option(Path("data"), help="Root directory for local Parquet lake."),
    artifacts_dir: Path = typer.Option(Path("artifacts"), help="Directory for audit report."),
    start_ym: str = typer.Option("2020-11", help="Earliest YYYY-MM to fetch from Bybit V5."),
    concurrency: int = typer.Option(12, help="Concurrent symbol downloads for Bybit V5."),
    refresh_cache: bool = typer.Option(False, "--refresh-cache", help="Re-fetch cached Bybit JSON."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Download zero-key Bybit V5 Linear 4h klines, mark klines, funding & filters (Trading+Closed)."""
    _configure_logging(verbose)
    summary = asyncio.run(
        download_bybit_public_dataset(
            data_root=data_root,
            start_ym=start_ym,
            concurrency=concurrency,
            refresh_cache=refresh_cache,
        )
    )
    report_path = write_data_audit_report(data_root, artifacts_dir / "data_audit_report.md")
    console.print(
        f"[bold green]Bybit V5 download complete:[/bold green] matched {summary.bybit_symbols_matched}/"
        f"{summary.binance_symbols_requested} symbols ({summary.closed_symbols_count} Closed, "
        f"aliased={summary.aliased_symbols}), 4h={summary.klines_4h_rows:,}, "
        f"mark={summary.mark_4h_rows:,}, funding={summary.funding_rows:,}, "
        f"parity_warnings={len(summary.parity_warnings)}. Audit report -> {report_path}"
    )
    for w in summary.parity_warnings:
        console.print(f"  [yellow]WARN:[/yellow] {w}")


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


def _evaluate_spot_perp_stage(
    *,
    panel,
    venue: SpotPerpVenueConfig,
    wave: SpotPerpWaveConfig,
    specs: tuple,
    eval_start_utc,
    eval_end_utc,
    years_cols: tuple[int, ...],
    min_positive_years_override: int | None = None,
):
    btc_daily = extract_btc_daily_returns(panel.perp, symbol="BTCUSDT")
    ctx = build_spot_perp_context(panel, venue)

    # BTC Buy-and-Hold benchmark using equivalent $800 VenueConfig
    bench_venue = VenueConfig(
        venue_id=venue.venue_id,
        initial_capital_usd=venue.initial_capital_usd,
        baseline_friction=venue.baseline_friction.perp,
        stress_2x_friction=venue.stress_2x_friction.perp,
    )
    btc_res_b = run_btc_buy_and_hold(
        panel=panel.perp,
        venue=bench_venue,
        friction=venue.baseline_friction.perp,
        eval_start_utc=eval_start_utc,
        eval_end_utc=eval_end_utc,
        ablate_funding_pnl=False,
    )
    btc_res_0f = run_btc_buy_and_hold(
        panel=panel.perp,
        venue=bench_venue,
        friction=venue.baseline_friction.perp,
        eval_start_utc=eval_start_utc,
        eval_end_utc=eval_end_utc,
        ablate_funding_pnl=True,
    )
    btc_m_base = evaluate_simulation(btc_res_b, btc_daily)
    btc_m_nofund = evaluate_simulation(btc_res_0f, btc_daily)

    # Pre-run 5-seed matched low-turnover random placebos per unique (max_pairs, top_universe_size)
    random_cache: dict[tuple[int, int], list] = {}
    for k_p, top_u in sorted({(s.max_pairs, s.top_universe_size) for s in specs}):
        r_list = []
        for seed in wave.gates.random_placebo_seeds:
            r_strat = RandomPairPlaceboStrategy(
                seed=seed,
                max_pairs=k_p,
                top_universe_size=top_u,
                symbol_whitelist=None,
                rebalance_hours=720,
            )
            r_res = run_spot_perp_simulation(
                panel=panel,
                strategy=r_strat,
                venue=venue,
                friction=venue.baseline_friction,
                eval_start_utc=eval_start_utc,
                eval_end_utc=eval_end_utc,
                context=ctx,
            )
            r_list.append(evaluate_simulation(r_res.sim, btc_daily, num_trials=wave.gates.family_trials))
        random_cache[(k_p, top_u)] = r_list

    bundles = []
    passing = []
    for spec in specs:
        strat = build_spot_perp_strategy_from_spec(spec)
        console.print(f"Running Spot-Perp evaluation for [bold cyan]{strat.strategy_id}[/bold cyan]...")

        r_base = run_spot_perp_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
        )
        r_2x = run_spot_perp_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.stress_2x_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
        )
        r_blnd = run_spot_perp_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.blended_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
        )
        r_0f = run_spot_perp_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc,
            ablate_funding_pnl=True, context=ctx,
        )
        r_lag1 = run_spot_perp_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc,
            execution_lag_bars=1, context=ctx,
        )
        wc_strat = WorstCarryPairPlaceboStrategy(
            strategy_id=f"worst_carry_{spec.id}",
            max_pairs=spec.max_pairs,
            top_universe_size=spec.top_universe_size,
            symbol_whitelist=None,
            rebalance_hours=spec.rebalance_hours,
            entry_lookback_days=spec.entry_lookback_days,
            rotation_hurdle_apr=spec.rotation_hurdle_apr,
        )
        r_wc = run_spot_perp_simulation(
            panel=panel, strategy=wc_strat, venue=venue, friction=venue.baseline_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
        )

        m_fam = wave.gates.family_trials
        m_glob = wave.gates.global_trials
        m_base = evaluate_simulation(r_base.sim, btc_daily, num_trials=m_fam)
        m_2x = evaluate_simulation(r_2x.sim, btc_daily, num_trials=m_fam)
        m_blnd = evaluate_simulation(r_blnd.sim, btc_daily, num_trials=m_fam)
        m_0f = evaluate_simulation(r_0f.sim, btc_daily, num_trials=m_fam)
        m_lag1 = evaluate_simulation(r_lag1.sim, btc_daily, num_trials=m_fam)
        m_wc = evaluate_simulation(r_wc.sim, btc_daily, num_trials=m_fam)
        r_placebos = random_cache[(spec.max_pairs, spec.top_universe_size)]

        gate_res = evaluate_spot_perp_gates(
            baseline_metrics=m_base,
            stress_2x_metrics=m_2x,
            stress_2x_max_unit_delta_pct=r_2x.max_abs_unit_delta_pct,
            baseline_min_fut_margin_buf=r_base.min_futures_margin_buffer_ratio,
            stress_2x_min_fut_margin_buf=r_2x.min_futures_margin_buffer_ratio,
            worst_carry_placebo=m_wc,
            random_placebos=r_placebos,
            gates=wave.gates,
            years_override=years_cols,
            min_positive_years_override=min_positive_years_override,
        )
        if gate_res.all_passed:
            passing.append((strat.strategy_id, m_2x, gate_res))

        bundles.append(
            {
                "baseline": m_base,
                "stress_2x": m_2x,
                "blended": m_blnd,
                "ablate_0_funding": m_0f,
                "lag_1bar_audit": m_lag1,
                "worst_carry_placebo": m_wc,
                "random_placebos": r_placebos,
                "dsr_global_base": compute_deflated_sharpe_ratio(
                    aggregate_utc_daily(r_base.sim).daily_returns, num_trials=m_glob
                ),
                "dsr_global_2x": compute_deflated_sharpe_ratio(
                    aggregate_utc_daily(r_2x.sim).daily_returns, num_trials=m_glob
                ),
                "dsr_global_blended": compute_deflated_sharpe_ratio(
                    aggregate_utc_daily(r_blnd.sim).daily_returns, num_trials=m_glob
                ),
                "cash_parked_pct_base": r_base.cash_parked_pct,
                "cash_parked_pct_2x": r_2x.cash_parked_pct,
                "cash_parked_pct_blended": r_blnd.cash_parked_pct,
                "spot_fee_base": r_base.spot_fee_usd,
                "perp_fee_base": r_base.perp_fee_usd,
                "internal_transfers_2x": r_2x.internal_transfer_count,
                "margin_trims_2x": r_2x.margin_trim_count,
                "min_fut_buf_2x": r_2x.min_futures_margin_buffer_ratio,
                "max_unit_delta_2x": r_2x.max_abs_unit_delta_pct,
                "gate": gate_res,
            }
        )
    return bundles, passing, btc_m_base, btc_m_nofund


@app.command("run-spot-perp-train")
def cmd_run_spot_perp_train(
    venue_config: Path = typer.Option(Path("configs/venues/binance_spot_perp.toml")),
    wave_config: Path = typer.Option(Path("configs/preregistered_wave4_spot_perp.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run strictly Train-only (2021-2023) Spot-Perp backtests with Validation & Holdout LOCKED."""
    _configure_logging(verbose)
    venue = SpotPerpVenueConfig.from_toml(venue_config)
    wave = SpotPerpWaveConfig.from_toml(wave_config)

    portal = MarketDataPortal(data_root)
    panel = portal.load_spot_perp_panel(
        start_ts=wave.warmup_start_utc,
        end_ts=wave.train_end_utc,
        vault_token=None,
    )
    bundles, passing, btc_b, btc_0f = _evaluate_spot_perp_stage(
        panel=panel,
        venue=venue,
        wave=wave,
        specs=wave.strategies,
        eval_start_utc=wave.train_start_utc,
        eval_end_utc=wave.train_end_utc,
        years_cols=wave.gates.required_years,
    )

    code_sha = compute_codebase_hash(Path.cwd())
    wave_slug = wave_config.stem.removeprefix("preregistered_")
    md_path = artifacts_dir / f"{wave_slug}_train_scorecard.md"
    json_path = artifacts_dir / f"{wave_slug}_train_scorecard.json"
    write_spot_perp_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title="Wave-4 Spot-vs-Perp Cash-and-Carry — Train Scorecard",
        window_label="2021-01-01 → 2023-12-31 UTC",
        vault_status_note="`Validation (2024-01 → 2025-06)` & `Final Holdout (2025-07 → 2026-12)` **HARD LOCKED**",
        venue_id=venue.venue_id,
        perp_leverage=venue.perp_target_leverage,
        code_sha256=code_sha,
        years_cols=wave.gates.required_years,
        strategy_bundles=bundles,
        btc_benchmark_base=btc_b,
        btc_benchmark_nofund=btc_0f,
        family_trials=wave.gates.family_trials,
        global_trials=wave.gates.global_trials,
    )

    if passing:
        passing.sort(key=lambda item: (-item[1].t_stat_conservative, item[1].max_dd_4h_pct, item[0]))
        best_id, _, best_gate = passing[0]
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "train_gate_certificate.json",
            strategy_id=best_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=best_gate.details,
        )
        console.print(
            f"[bold green]TRAIN GATES PASSED ({len(passing)} eligible; champion = {best_id})![/bold green] "
            "Certificate written to artifacts/train_gate_certificate.json. Validation vault remains LOCKED."
        )
    else:
        console.print("[bold yellow]No strategy passed all hard Train gates — Validation vault remains LOCKED.[/bold yellow]")
    console.print(f"Report written -> {md_path}")


@app.command("unlock-spot-perp-validation")
def cmd_unlock_spot_perp_validation(
    strategy_id: str = typer.Option(..., help="Frozen Train-champion strategy ID."),
    allow_vault_validation: bool = typer.Option(
        False, "--allow-vault-validation", help="Required explicit confirmation to unlock 2024-01..2025-06 Validation."
    ),
    human_override_reason: str | None = typer.Option(None, "--human-override-reason"),
    venue_config: Path = typer.Option(Path("configs/venues/binance_spot_perp.toml")),
    wave_config: Path = typer.Option(Path("configs/preregistered_wave4_spot_perp.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot Stage-1 Validation Vault evaluation (2024-01-01 -> 2025-06-30; Holdout stays LOCKED)."""
    from datetime import timedelta

    code_sha = compute_codebase_hash(Path.cwd())
    try:
        token = authorize_stage_vault(
            stage="validation",
            allow_unlock=allow_vault_validation,
            strategy_id=strategy_id,
            train_certificate_path=artifacts_dir / "train_gate_certificate.json",
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]VALIDATION VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    venue = SpotPerpVenueConfig.from_toml(venue_config)
    wave = SpotPerpWaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    if strategy_id not in spec_map:
        console.print(f"[red]Unknown strategy_id={strategy_id} in {wave_config}[/red]")
        raise typer.Exit(code=1)

    portal = MarketDataPortal(data_root)
    panel = portal.load_spot_perp_panel(
        start_ts=wave.val_start_utc - timedelta(days=45),
        end_ts=wave.val_end_utc,
        vault_token=token,
    )
    val_years = (2024, 2025)
    bundles, passing, btc_b, btc_0f = _evaluate_spot_perp_stage(
        panel=panel,
        venue=venue,
        wave=wave,
        specs=(spec_map[strategy_id],),
        eval_start_utc=wave.val_start_utc,
        eval_end_utc=wave.val_end_utc,
        years_cols=val_years,
        min_positive_years_override=1,
    )
    md_path = artifacts_dir / f"validation_vault_report_{strategy_id}.md"
    json_path = artifacts_dir / f"validation_vault_report_{strategy_id}.json"
    write_spot_perp_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title=f"Stage-1 Validation Vault — `{strategy_id}`",
        window_label="2024-01-01 → 2025-06-30 UTC",
        vault_status_note="`Validation` unlocked once; `Final Holdout (2025-07 → 2026-12)` remains **DOUBLE-LOCKED**",
        venue_id=venue.venue_id,
        perp_leverage=venue.perp_target_leverage,
        code_sha256=code_sha,
        years_cols=val_years,
        strategy_bundles=bundles,
        btc_benchmark_base=btc_b,
        btc_benchmark_nofund=btc_0f,
        family_trials=wave.gates.family_trials,
        global_trials=wave.gates.global_trials,
    )
    if passing:
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "validation_gate_certificate.json",
            strategy_id=strategy_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=passing[0][2].details,
        )
        console.print("[bold green]VALIDATION GATES PASSED![/bold green] Certificate written. Final Holdout remains LOCKED.")
    else:
        console.print("[bold yellow]Validation gates FAILED — Final Holdout remains LOCKED.[/bold yellow]")
    console.print(f"Report written -> {md_path}")


@app.command("unlock-spot-perp-holdout")
def cmd_unlock_spot_perp_holdout(
    strategy_id: str = typer.Option(..., help="Frozen Train+Validation champion strategy ID."),
    allow_vault_holdout: bool = typer.Option(
        False, "--allow-vault-holdout", help="Required explicit confirmation to unlock 2025-07..2026-12 Holdout."
    ),
    human_override_reason: str | None = typer.Option(None, "--human-override-reason"),
    venue_config: Path = typer.Option(Path("configs/venues/binance_spot_perp.toml")),
    wave_config: Path = typer.Option(Path("configs/preregistered_wave4_spot_perp.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot Stage-2 Final Holdout Vault evaluation (2025-07-01 -> 2026-12-30)."""
    from datetime import timedelta

    code_sha = compute_codebase_hash(Path.cwd())
    try:
        token = authorize_stage_vault(
            stage="holdout",
            allow_unlock=allow_vault_holdout,
            strategy_id=strategy_id,
            train_certificate_path=artifacts_dir / "train_gate_certificate.json",
            validation_certificate_path=artifacts_dir / "validation_gate_certificate.json",
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]FINAL HOLDOUT VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    venue = SpotPerpVenueConfig.from_toml(venue_config)
    wave = SpotPerpWaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    if strategy_id not in spec_map:
        console.print(f"[red]Unknown strategy_id={strategy_id} in {wave_config}[/red]")
        raise typer.Exit(code=1)

    portal = MarketDataPortal(data_root)
    panel = portal.load_spot_perp_panel(
        start_ts=wave.holdout_start_utc - timedelta(days=45),
        end_ts=wave.holdout_end_utc,
        vault_token=token,
    )
    holdout_years = (2025, 2026)
    bundles, _, btc_b, btc_0f = _evaluate_spot_perp_stage(
        panel=panel,
        venue=venue,
        wave=wave,
        specs=(spec_map[strategy_id],),
        eval_start_utc=wave.holdout_start_utc,
        eval_end_utc=wave.holdout_end_utc,
        years_cols=holdout_years,
        min_positive_years_override=1,
    )
    md_path = artifacts_dir / f"holdout_vault_report_{strategy_id}.md"
    json_path = artifacts_dir / f"holdout_vault_report_{strategy_id}.json"
    write_spot_perp_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title=f"Stage-2 Final Holdout Vault — `{strategy_id}`",
        window_label="2025-07-01 → 2026-12-30 UTC",
        vault_status_note="One-shot Final Holdout completed; next step is 4-week live paper forward test in `2027`",
        venue_id=venue.venue_id,
        perp_leverage=venue.perp_target_leverage,
        code_sha256=code_sha,
        years_cols=holdout_years,
        strategy_bundles=bundles,
        btc_benchmark_base=btc_b,
        btc_benchmark_nofund=btc_0f,
        family_trials=wave.gates.family_trials,
        global_trials=wave.gates.global_trials,
    )
    console.print(f"[bold green]Final Holdout report written -> {md_path}[/bold green]")


def _evaluate_cross_venue_stage(
    *,
    panel,
    venue: CrossVenueVenueConfig,
    wave: CrossVenueWaveConfig,
    specs: tuple,
    eval_start_utc,
    eval_end_utc,
    years_cols: tuple[int, ...],
    min_positive_years_override: int | None = None,
):
    btc_daily = extract_btc_daily_returns(panel.binance, symbol="BTCUSDT")
    ctx = build_cross_venue_context(panel, venue)

    bench_venue = VenueConfig(
        venue_id=venue.venue_id,
        initial_capital_usd=venue.initial_capital_usd,
        baseline_friction=venue.baseline_friction.binance,
        stress_2x_friction=venue.stress_2x_friction.binance,
    )
    btc_res_b = run_btc_buy_and_hold(
        panel=panel.binance,
        venue=bench_venue,
        friction=venue.baseline_friction.binance,
        eval_start_utc=eval_start_utc,
        eval_end_utc=eval_end_utc,
        ablate_funding_pnl=False,
    )
    btc_res_0f = run_btc_buy_and_hold(
        panel=panel.binance,
        venue=bench_venue,
        friction=venue.baseline_friction.binance,
        eval_start_utc=eval_start_utc,
        eval_end_utc=eval_end_utc,
        ablate_funding_pnl=True,
    )
    btc_m_base = evaluate_simulation(btc_res_b, btc_daily)
    btc_m_nofund = evaluate_simulation(btc_res_0f, btc_daily)

    random_cache: dict[tuple[int, int, bool], list] = {}
    for k_p, top_u, vc in sorted({(s.max_pairs, s.top_universe_size, s.use_vol_cap) for s in specs}):
        r_list = []
        for seed in wave.gates.random_placebo_seeds:
            r_strat = RandomCrossVenuePlacebo(
                seed=seed, max_pairs=k_p, top_universe_size=top_u, rebalance_hours=720, use_vol_cap=vc
            )
            r_res = run_cross_venue_simulation(
                panel=panel, strategy=r_strat, venue=venue, friction=venue.baseline_friction,
                eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
            )
            r_list.append(evaluate_simulation(r_res.sim, btc_daily, num_trials=wave.gates.family_trials))
        random_cache[(k_p, top_u, vc)] = r_list

    bundles = []
    passing = []
    for spec in specs:
        strat = build_cross_venue_strategy_from_spec(spec)
        console.print(f"Running Cross-Venue evaluation for [bold cyan]{strat.strategy_id}[/bold cyan]...")

        r_base = run_cross_venue_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
        )
        r_2x = run_cross_venue_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.stress_2x_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
        )
        r_blnd = run_cross_venue_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.blended_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
        )
        r_0f = run_cross_venue_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, ablate_funding_pnl=True, context=ctx,
        )
        r_lag1 = run_cross_venue_simulation(
            panel=panel, strategy=strat, venue=venue, friction=venue.baseline_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, execution_lag_bars=1, context=ctx,
        )
        r_inv = run_cross_venue_simulation(
            panel=panel, strategy=InvertedDirectionCrossVenuePlacebo(strat),
            venue=venue, friction=venue.baseline_friction,
            eval_start_utc=eval_start_utc, eval_end_utc=eval_end_utc, context=ctx,
        )

        m_fam = wave.gates.family_trials
        m_glob = wave.gates.global_trials
        m_base = evaluate_simulation(r_base.sim, btc_daily, num_trials=m_fam)
        m_2x = evaluate_simulation(r_2x.sim, btc_daily, num_trials=m_fam)
        m_blnd = evaluate_simulation(r_blnd.sim, btc_daily, num_trials=m_fam)
        m_0f = evaluate_simulation(r_0f.sim, btc_daily, num_trials=m_fam)
        m_lag1 = evaluate_simulation(r_lag1.sim, btc_daily, num_trials=m_fam)
        m_inv = evaluate_simulation(r_inv.sim, btc_daily, num_trials=m_fam)
        r_placebos = random_cache[(spec.max_pairs, spec.top_universe_size, spec.use_vol_cap)]

        gate_res = evaluate_cross_venue_gates(
            baseline_metrics=m_base,
            stress_2x_metrics=m_2x,
            stress_2x_max_unit_delta_pct=r_2x.max_abs_unit_delta_pct,
            baseline_min_venue_margin_buf=r_base.min_venue_margin_buffer_ratio,
            stress_2x_min_venue_margin_buf=r_2x.min_venue_margin_buffer_ratio,
            inverted_placebo=m_inv,
            random_placebos=r_placebos,
            gates=wave.gates,
            years_override=years_cols,
            min_positive_years_override=min_positive_years_override,
        )
        if gate_res.all_passed:
            passing.append((strat.strategy_id, m_2x, gate_res))

        bundles.append(
            {
                "baseline": m_base,
                "stress_2x": m_2x,
                "blended": m_blnd,
                "ablate_0_funding": m_0f,
                "lag_1bar_audit": m_lag1,
                "inverted_placebo": m_inv,
                "random_placebos": r_placebos,
                "dsr_global_base": compute_deflated_sharpe_ratio(
                    aggregate_utc_daily(r_base.sim).daily_returns, num_trials=m_glob
                ),
                "dsr_global_2x": compute_deflated_sharpe_ratio(
                    aggregate_utc_daily(r_2x.sim).daily_returns, num_trials=m_glob
                ),
                "dsr_global_blended": compute_deflated_sharpe_ratio(
                    aggregate_utc_daily(r_blnd.sim).daily_returns, num_trials=m_glob
                ),
                "cash_parked_pct_base": r_base.cash_parked_pct,
                "cash_parked_pct_2x": r_2x.cash_parked_pct,
                "cash_parked_pct_blended": r_blnd.cash_parked_pct,
                "bn_fee_base": r_base.binance_fee_usd,
                "by_fee_base": r_base.bybit_fee_usd,
                "xfer_fee_base": r_base.transfer_fee_usd,
                "transfers_2x": r_2x.transfer_count,
                "margin_trims_2x": r_2x.margin_trim_count,
                "depeg_exits_2x": r_2x.depeg_exit_count,
                "bn_liqs_2x": r_2x.binance_liquidation_count,
                "by_liqs_2x": r_2x.bybit_liquidation_count,
                "min_bn_buf_2x": r_2x.min_binance_margin_buffer_ratio,
                "min_by_buf_2x": r_2x.min_bybit_margin_buffer_ratio,
                "max_unit_delta_2x": r_2x.max_abs_unit_delta_pct,
                "gate": gate_res,
            }
        )
    return bundles, passing, btc_m_base, btc_m_nofund


@app.command("run-cross-venue-train")
def cmd_run_cross_venue_train(
    venue_config: Path = typer.Option(Path("configs/venues/binance_bybit_perps.toml")),
    wave_config: Path = typer.Option(Path("configs/preregistered_wave5_cross_venue.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run strictly Train-only (2021-2023) Cross-Venue backtests with Validation & Holdout LOCKED."""
    _configure_logging(verbose)
    venue = CrossVenueVenueConfig.from_toml(venue_config)
    wave = CrossVenueWaveConfig.from_toml(wave_config)

    portal = MarketDataPortal(data_root)
    panel = portal.load_cross_venue_panel(
        start_ts=wave.warmup_start_utc,
        end_ts=wave.train_end_utc,
        vault_token=None,
    )
    bundles, passing, btc_b, btc_0f = _evaluate_cross_venue_stage(
        panel=panel,
        venue=venue,
        wave=wave,
        specs=wave.strategies,
        eval_start_utc=wave.train_start_utc,
        eval_end_utc=wave.train_end_utc,
        years_cols=wave.gates.required_years,
    )
    code_sha = compute_codebase_hash(Path.cwd())
    wave_slug = wave_config.stem.removeprefix("preregistered_")
    md_path = artifacts_dir / f"{wave_slug}_train_scorecard.md"
    json_path = artifacts_dir / f"{wave_slug}_train_scorecard.json"
    write_cross_venue_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title="Wave-5 Cross-Venue Perp Funding Arbitrage — Train Scorecard",
        window_label="2021-01-01 → 2023-12-31 UTC",
        vault_status_note="`Validation (2024-01 → 2025-06)` & `Final Holdout (2025-07 → 2026-12)` **HARD LOCKED**",
        venue_id=venue.venue_id,
        per_venue_leverage=venue.per_venue_target_leverage,
        code_sha256=code_sha,
        years_cols=wave.gates.required_years,
        strategy_bundles=bundles,
        btc_benchmark_base=btc_b,
        btc_benchmark_nofund=btc_0f,
        family_trials=wave.gates.family_trials,
        global_trials=wave.gates.global_trials,
    )
    if passing:
        passing.sort(key=lambda item: (-item[1].t_stat_conservative, item[1].max_dd_4h_pct, item[0]))
        best_id, _, best_gate = passing[0]
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "train_gate_certificate_cross_venue.json",
            strategy_id=best_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=best_gate.details,
        )
        console.print(
            f"[bold green]CROSS-VENUE TRAIN GATES PASSED ({len(passing)} eligible; champion = {best_id})![/bold green] "
            "Certificate -> artifacts/train_gate_certificate_cross_venue.json. Validation vault remains LOCKED."
        )
    else:
        console.print(
            "[bold yellow]No cross-venue strategy passed all Train gates — Validation vault remains LOCKED.[/bold yellow]"
        )
    console.print(f"Report written -> {md_path}")


@app.command("unlock-cross-venue-validation")
def cmd_unlock_cross_venue_validation(
    strategy_id: str = typer.Option(..., help="Frozen Cross-Venue Train champion strategy ID."),
    allow_vault_validation: bool = typer.Option(False, "--allow-vault-validation"),
    human_override_reason: str | None = typer.Option(None, "--human-override-reason"),
    venue_config: Path = typer.Option(Path("configs/venues/binance_bybit_perps.toml")),
    wave_config: Path = typer.Option(Path("configs/preregistered_wave5_cross_venue.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot Stage-1 Validation Vault evaluation for Cross-Venue Perp Arbitrage."""
    from datetime import timedelta

    code_sha = compute_codebase_hash(Path.cwd())
    try:
        token = authorize_stage_vault(
            stage="validation",
            allow_unlock=allow_vault_validation,
            strategy_id=strategy_id,
            train_certificate_path=artifacts_dir / "train_gate_certificate_cross_venue.json",
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]VALIDATION VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    venue = CrossVenueVenueConfig.from_toml(venue_config)
    wave = CrossVenueWaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    if strategy_id not in spec_map:
        console.print(f"[red]Unknown strategy_id={strategy_id} in {wave_config}[/red]")
        raise typer.Exit(code=1)

    portal = MarketDataPortal(data_root)
    panel = portal.load_cross_venue_panel(
        start_ts=wave.val_start_utc - timedelta(days=45),
        end_ts=wave.val_end_utc,
        vault_token=token,
    )
    val_years = (2024, 2025)
    bundles, passing, btc_b, btc_0f = _evaluate_cross_venue_stage(
        panel=panel,
        venue=venue,
        wave=wave,
        specs=(spec_map[strategy_id],),
        eval_start_utc=wave.val_start_utc,
        eval_end_utc=wave.val_end_utc,
        years_cols=val_years,
        min_positive_years_override=1,
    )
    md_path = artifacts_dir / f"validation_vault_report_{strategy_id}.md"
    json_path = artifacts_dir / f"validation_vault_report_{strategy_id}.json"
    write_cross_venue_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title=f"Stage-1 Validation Vault — `{strategy_id}`",
        window_label="2024-01-01 → 2025-06-30 UTC",
        vault_status_note="`Validation` unlocked once; `Final Holdout (2025-07 → 2026-12)` remains **DOUBLE-LOCKED**",
        venue_id=venue.venue_id,
        per_venue_leverage=venue.per_venue_target_leverage,
        code_sha256=code_sha,
        years_cols=val_years,
        strategy_bundles=bundles,
        btc_benchmark_base=btc_b,
        btc_benchmark_nofund=btc_0f,
        family_trials=wave.gates.family_trials,
        global_trials=wave.gates.global_trials,
    )
    if passing:
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "validation_gate_certificate_cross_venue.json",
            strategy_id=strategy_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=passing[0][2].details,
        )
        console.print("[bold green]CROSS-VENUE VALIDATION GATES PASSED![/bold green] Final Holdout remains LOCKED.")
    else:
        console.print("[bold yellow]Cross-Venue Validation gates FAILED — Final Holdout remains LOCKED.[/bold yellow]")
    console.print(f"Report written -> {md_path}")


@app.command("unlock-cross-venue-holdout")
def cmd_unlock_cross_venue_holdout(
    strategy_id: str = typer.Option(..., help="Frozen Cross-Venue Train+Val champion strategy ID."),
    allow_vault_holdout: bool = typer.Option(False, "--allow-vault-holdout"),
    human_override_reason: str | None = typer.Option(None, "--human-override-reason"),
    venue_config: Path = typer.Option(Path("configs/venues/binance_bybit_perps.toml")),
    wave_config: Path = typer.Option(Path("configs/preregistered_wave5_cross_venue.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot Stage-2 Final Holdout Vault evaluation for Cross-Venue Perp Arbitrage."""
    from datetime import timedelta

    code_sha = compute_codebase_hash(Path.cwd())
    try:
        token = authorize_stage_vault(
            stage="holdout",
            allow_unlock=allow_vault_holdout,
            strategy_id=strategy_id,
            train_certificate_path=artifacts_dir / "train_gate_certificate_cross_venue.json",
            validation_certificate_path=artifacts_dir / "validation_gate_certificate_cross_venue.json",
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]FINAL HOLDOUT VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    venue = CrossVenueVenueConfig.from_toml(venue_config)
    wave = CrossVenueWaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    if strategy_id not in spec_map:
        console.print(f"[red]Unknown strategy_id={strategy_id} in {wave_config}[/red]")
        raise typer.Exit(code=1)

    portal = MarketDataPortal(data_root)
    panel = portal.load_cross_venue_panel(
        start_ts=wave.holdout_start_utc - timedelta(days=45),
        end_ts=wave.holdout_end_utc,
        vault_token=token,
    )
    holdout_years = (2025, 2026)
    bundles, _, btc_b, btc_0f = _evaluate_cross_venue_stage(
        panel=panel,
        venue=venue,
        wave=wave,
        specs=(spec_map[strategy_id],),
        eval_start_utc=wave.holdout_start_utc,
        eval_end_utc=wave.holdout_end_utc,
        years_cols=holdout_years,
        min_positive_years_override=1,
    )
    md_path = artifacts_dir / f"holdout_vault_report_{strategy_id}.md"
    json_path = artifacts_dir / f"holdout_vault_report_{strategy_id}.json"
    write_cross_venue_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title=f"Stage-2 Final Holdout Vault — `{strategy_id}`",
        window_label="2025-07-01 → 2026-12-30 UTC",
        vault_status_note="One-shot Final Holdout completed; next step is 4-week live paper forward test in `2027`",
        venue_id=venue.venue_id,
        per_venue_leverage=venue.per_venue_target_leverage,
        code_sha256=code_sha,
        years_cols=holdout_years,
        strategy_bundles=bundles,
        btc_benchmark_base=btc_b,
        btc_benchmark_nofund=btc_0f,
        family_trials=wave.gates.family_trials,
        global_trials=wave.gates.global_trials,
    )
    console.print(f"[bold green]Cross-Venue Final Holdout report written -> {md_path}[/bold green]")


@app.command("download-p3")
def cmd_download_p3(
    data_root: Path = typer.Option(Path("data"), help="Root directory for local Parquet lake."),
    symbol: str = typer.Option("BTCUSDT", help="Symbol to download for Priority 3."),
    start_date: str = typer.Option("2021-11-01", help="Earliest date YYYY-MM-DD (daily metrics start 2021-11-01)."),
    end_date: str = typer.Option("2026-12-25", help="Latest date YYYY-MM-DD (covers Tier-1 + Tier-2 tick window)."),
    concurrency: int = typer.Option(48, help="Concurrent HTTP connections for data.binance.vision."),
    verify_checksums: bool = typer.Option(False, help="Verify SHA-256 .CHECKSUM for each ZIP."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Download zero-key Binance Vision 5m OI metrics + 1m Spot/Perp/Premium for Priority 3."""
    _configure_logging(verbose)
    summary = asyncio.run(
        download_p3_oiflush_dataset(
            data_root=data_root,
            symbol=symbol,
            start_date_str=start_date,
            end_date_str=end_date,
            concurrency=concurrency,
            verify_checksums=verify_checksums,
        )
    )
    console.print(
        f"[bold green]P3 download complete ({summary.symbol}, {summary.start_date} -> {summary.end_date}):[/bold green] "
        f"metrics_5m={summary.metrics_5m_rows:,} (missing_days={summary.metrics_missing_days}), "
        f"perp_1m={summary.perp_1m_rows:,}, spot_1m={summary.spot_1m_rows:,}, "
        f"premium_1m={summary.premium_1m_rows:,} -> {summary.output_dir}"
    )


def _run_p3_stage(
    *,
    data_root: Path,
    wave: P3WaveConfig,
    specs: tuple,
    eval_start_utc,
    eval_end_utc,
    symbol: str = "BTCUSDT",
):
    dataset = load_p3_dataset_from_parquet(
        data_root=data_root,
        symbol=symbol,
        eval_start_utc=eval_start_utc,
        eval_end_utc=eval_end_utc,
        warmup_days=wave.warmup_days,
        pepperstone=wave.pepperstone,
    )
    pep = wave.pepperstone
    raw_runs: list[dict] = []
    control_s25 = None

    for spec in specs:
        console.print(f"Running P3 Tier-1 evaluation for [bold cyan]{spec.id}[/bold cyan]...")
        s15 = run_p3_simulation(
            dataset=dataset,
            spec=spec,
            pepperstone=pep,
            eval_start_utc=eval_start_utc,
            eval_end_utc=eval_end_utc,
            spread_usd=pep.baseline_spread_usd,
            quote_reference="spot",
            num_trials=wave.gates.family_trials,
        )
        s25 = run_p3_simulation(
            dataset=dataset,
            spec=spec,
            pepperstone=pep,
            eval_start_utc=eval_start_utc,
            eval_end_utc=eval_end_utc,
            spread_usd=pep.stress_spread_usd,
            quote_reference="spot",
            num_trials=wave.gates.family_trials,
        )
        p25 = run_p3_simulation(
            dataset=dataset,
            spec=spec,
            pepperstone=pep,
            eval_start_utc=eval_start_utc,
            eval_end_utc=eval_end_utc,
            spread_usd=pep.stress_spread_usd,
            quote_reference="perp",
            num_trials=wave.gates.family_trials,
        )
        if spec.id == wave.gates.control_strategy_id:
            control_s25 = s25
        raw_runs.append({"spec": spec, "spot_15": s15, "spot_25": s25, "perp_25": p25})

    bundles = []
    passing = []
    for item in raw_runs:
        gate = evaluate_p3_tier1_gates(
            stress_spot_metrics=item["spot_25"],
            control_stress_spot_metrics=control_s25,
            gates=wave.gates,
        )
        item["gate"] = gate
        bundles.append(item)
        if gate.all_passed:
            passing.append((item["spec"].id, item["spot_25"], gate))
    return bundles, passing


@app.command("run-p3-train")
def cmd_run_p3_train(
    wave_config: Path = typer.Option(Path("configs/preregistered_p3_oiflush.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run strictly Train-only (2021-11 -> 2023-12) Priority 3 OI-Flush Tier-1 screen."""
    _configure_logging(verbose)
    wave = P3WaveConfig.from_toml(wave_config)
    bundles, passing = _run_p3_stage(
        data_root=data_root,
        wave=wave,
        specs=wave.strategies,
        eval_start_utc=wave.train_start_utc,
        eval_end_utc=wave.train_end_utc,
    )
    code_sha = compute_codebase_hash(Path.cwd())
    md_path = artifacts_dir / "p3_oiflush_train_scorecard.md"
    json_path = artifacts_dir / "p3_oiflush_train_scorecard.json"
    write_p3_tier1_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title="Priority 3 (OI-Flush + Basis Dislocation Reclaim) — Tier-1 Train Scorecard",
        window_label=f"{wave.train_start_utc.date()} → {wave.train_end_utc.date()} UTC",
        code_sha256=code_sha,
        bundles=bundles,
    )
    if passing:
        passing.sort(key=lambda item: (-item[1].t_stat_conservative, item[1].max_dd_pct, item[0]))
        best_id, _, best_gate = passing[0]
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "train_gate_certificate_p3.json",
            strategy_id=best_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=best_gate.details,
        )
        console.print(
            f"[bold green]P3 TIER-1 TRAIN GATES PASSED ({len(passing)} eligible; champion = {best_id})![/bold green] "
            "Certificate -> artifacts/train_gate_certificate_p3.json."
        )
    else:
        console.print(
            "[bold yellow]HARD KILL-GATE: No P3 hypothesis passed Tier-1 Train Spot-$25 gates.[/bold yellow]"
        )
    console.print(f"Report written -> {md_path}")


@app.command("unlock-p3-validation")
def cmd_unlock_p3_validation(
    strategy_id: str = typer.Option(..., help="Frozen P3 Train champion strategy ID."),
    allow_vault_validation: bool = typer.Option(False, "--allow-vault-validation"),
    human_override_reason: str | None = typer.Option(None, "--human-override-reason"),
    wave_config: Path = typer.Option(Path("configs/preregistered_p3_oiflush.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot Tier-1 Stage-1 Macro Validation (2024-01 -> 2025-09) for Priority 3."""
    code_sha = compute_codebase_hash(Path.cwd())
    try:
        authorize_stage_vault(
            stage="validation",
            allow_unlock=allow_vault_validation,
            strategy_id=strategy_id,
            train_certificate_path=artifacts_dir / "train_gate_certificate_p3.json",
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]P3 VALIDATION VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    wave = P3WaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    if strategy_id not in spec_map:
        console.print(f"[red]Unknown strategy_id={strategy_id}[/red]")
        raise typer.Exit(code=1)
    specs_to_run = (spec_map[strategy_id], spec_map[wave.gates.control_strategy_id])
    bundles, passing = _run_p3_stage(
        data_root=data_root,
        wave=wave,
        specs=specs_to_run,
        eval_start_utc=wave.val_start_utc,
        eval_end_utc=wave.val_end_utc,
    )
    md_path = artifacts_dir / f"p3_validation_report_{strategy_id}.md"
    json_path = artifacts_dir / f"p3_validation_report_{strategy_id}.json"
    write_p3_tier1_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title=f"Priority 3 Tier-1 Stage-1 Validation — `{strategy_id}`",
        window_label=f"{wave.val_start_utc.date()} → {wave.val_end_utc.date()} UTC",
        code_sha256=code_sha,
        bundles=bundles,
    )
    if any(p[0] == strategy_id for p in passing):
        best_gate = [p[2] for p in passing if p[0] == strategy_id][0]
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "validation_gate_certificate_p3.json",
            strategy_id=strategy_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=best_gate.details,
        )
        console.print("[bold green]P3 VALIDATION GATES PASSED![/bold green]")
    else:
        console.print("[bold yellow]P3 Validation gates did not pass.[/bold yellow]")
    console.print(f"Report written -> {md_path}")


@app.command("unlock-p3-holdout")
def cmd_unlock_p3_holdout(
    strategy_id: str = typer.Option(..., help="Frozen P3 Train+Val champion strategy ID."),
    allow_vault_holdout: bool = typer.Option(False, "--allow-vault-holdout"),
    human_override_reason: str | None = typer.Option(None, "--human-override-reason"),
    wave_config: Path = typer.Option(Path("configs/preregistered_p3_oiflush.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot Tier-1 Stage-2 Pre-Tick Holdout (2025-10 -> 2026-10-29) for Priority 3."""
    code_sha = compute_codebase_hash(Path.cwd())
    try:
        authorize_stage_vault(
            stage="holdout",
            allow_unlock=allow_vault_holdout,
            strategy_id=strategy_id,
            train_certificate_path=artifacts_dir / "train_gate_certificate_p3.json",
            validation_certificate_path=artifacts_dir / "validation_gate_certificate_p3.json",
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]P3 HOLDOUT VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    wave = P3WaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    specs_to_run = (spec_map[strategy_id], spec_map[wave.gates.control_strategy_id])
    bundles, _ = _run_p3_stage(
        data_root=data_root,
        wave=wave,
        specs=specs_to_run,
        eval_start_utc=wave.holdout_start_utc,
        eval_end_utc=wave.holdout_end_utc,
    )
    md_path = artifacts_dir / f"p3_holdout_report_{strategy_id}.md"
    json_path = artifacts_dir / f"p3_holdout_report_{strategy_id}.json"
    write_p3_tier1_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title=f"Priority 3 Tier-1 Stage-2 Pre-Tick Holdout — `{strategy_id}`",
        window_label=f"{wave.holdout_start_utc.date()} → 2026-10-29 UTC (Strictly Pre-Tick)",
        code_sha256=code_sha,
        bundles=bundles,
    )
    console.print(f"[bold green]P3 Pre-Tick Holdout report written -> {md_path}[/bold green]")


def _run_p4_stage(
    *,
    data_root: Path,
    wave: P4WaveConfig,
    specs: tuple,
    eval_start_utc,
    eval_end_utc,
    symbol: str = "BTCUSDT",
):
    dataset = load_p4_dataset_from_parquet(
        data_root=data_root,
        symbol=symbol,
        eval_start_utc=eval_start_utc,
        eval_end_utc=eval_end_utc,
        warmup_days=wave.warmup_days,
        pepperstone=wave.pepperstone,
    )
    pep = wave.pepperstone
    raw_runs: list[dict] = []
    control_s25 = None

    for spec in specs:
        console.print(f"Running P4 Tier-1 evaluation for [bold cyan]{spec.id}[/bold cyan]...")
        s15 = run_p4_simulation(
            dataset=dataset,
            spec=spec,
            pepperstone=pep,
            eval_start_utc=eval_start_utc,
            eval_end_utc=eval_end_utc,
            spread_usd=pep.baseline_spread_usd,
            quote_reference="spot",
            num_trials=wave.gates.family_trials,
        )
        s25 = run_p4_simulation(
            dataset=dataset,
            spec=spec,
            pepperstone=pep,
            eval_start_utc=eval_start_utc,
            eval_end_utc=eval_end_utc,
            spread_usd=pep.stress_spread_usd,
            quote_reference="spot",
            num_trials=wave.gates.family_trials,
        )
        p25 = run_p4_simulation(
            dataset=dataset,
            spec=spec,
            pepperstone=pep,
            eval_start_utc=eval_start_utc,
            eval_end_utc=eval_end_utc,
            spread_usd=pep.stress_spread_usd,
            quote_reference="perp",
            num_trials=wave.gates.family_trials,
        )
        if spec.id == wave.gates.control_strategy_id:
            control_s25 = s25
        raw_runs.append({"spec": spec, "spot_15": s15, "spot_25": s25, "perp_25": p25})

    bundles = []
    passing = []
    for item in raw_runs:
        gate = evaluate_p3_tier1_gates(
            stress_spot_metrics=item["spot_25"],
            control_stress_spot_metrics=control_s25,
            gates=wave.gates,
        )
        item["gate"] = gate
        bundles.append(item)
        if gate.all_passed:
            passing.append((item["spec"].id, item["spot_25"], gate))
    return bundles, passing


@app.command("run-p4-train")
def cmd_run_p4_train(
    wave_config: Path = typer.Option(Path("configs/preregistered_p4_oimom.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Run strictly Train-only (2021-11 -> 2023-12) Priority 4 OI-Momentum Tier-1 screen."""
    _configure_logging(verbose)
    wave = P4WaveConfig.from_toml(wave_config)
    bundles, passing = _run_p4_stage(
        data_root=data_root,
        wave=wave,
        specs=wave.strategies,
        eval_start_utc=wave.train_start_utc,
        eval_end_utc=wave.train_end_utc,
    )
    code_sha = compute_codebase_hash(Path.cwd())
    md_path = artifacts_dir / "p4_oimom_train_scorecard.md"
    json_path = artifacts_dir / "p4_oimom_train_scorecard.json"
    write_p4_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title="Priority 4 (OI-Confirmed Momentum & Volatility-Breakout) — Tier-1 Train Scorecard",
        window_label=f"{wave.train_start_utc.date()} → {wave.train_end_utc.date()} UTC",
        code_sha256=code_sha,
        bundles=bundles,
    )
    if passing:
        passing.sort(key=lambda item: (-item[1].t_stat_conservative, item[1].max_dd_pct, item[0]))
        best_id, _, best_gate = passing[0]
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "train_gate_certificate_p4.json",
            strategy_id=best_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=best_gate.details,
        )
        console.print(
            f"[bold green]P4 TIER-1 TRAIN GATES PASSED ({len(passing)} eligible; champion = {best_id})![/bold green] "
            "Certificate -> artifacts/train_gate_certificate_p4.json."
        )
    else:
        console.print(
            "[bold yellow]HARD KILL-GATE: No P4 OI-Momentum hypothesis passed Tier-1 Train Spot-$25 gates.[/bold yellow]"
        )
    console.print(f"Report written -> {md_path}")


@app.command("unlock-p4-validation")
def cmd_unlock_p4_validation(
    strategy_id: str = typer.Option(..., help="Frozen P4 Train champion strategy ID."),
    allow_vault_validation: bool = typer.Option(False, "--allow-vault-validation"),
    human_override_reason: str | None = typer.Option(None, "--human-override-reason"),
    wave_config: Path = typer.Option(Path("configs/preregistered_p4_oimom.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot Tier-1 Stage-1 Macro Validation (2024-01 -> 2025-09) for Priority 4."""
    code_sha = compute_codebase_hash(Path.cwd())
    try:
        authorize_stage_vault(
            stage="validation",
            allow_unlock=allow_vault_validation,
            strategy_id=strategy_id,
            train_certificate_path=artifacts_dir / "train_gate_certificate_p4.json",
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]P4 VALIDATION VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    wave = P4WaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    specs_to_run = (spec_map[strategy_id], spec_map[wave.gates.control_strategy_id])
    bundles, passing = _run_p4_stage(
        data_root=data_root,
        wave=wave,
        specs=specs_to_run,
        eval_start_utc=wave.val_start_utc,
        eval_end_utc=wave.val_end_utc,
    )
    md_path = artifacts_dir / f"p4_validation_report_{strategy_id}.md"
    json_path = artifacts_dir / f"p4_validation_report_{strategy_id}.json"
    write_p4_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title=f"Priority 4 Tier-1 Stage-1 Validation — `{strategy_id}`",
        window_label=f"{wave.val_start_utc.date()} → {wave.val_end_utc.date()} UTC",
        code_sha256=code_sha,
        bundles=bundles,
    )
    if any(p[0] == strategy_id for p in passing):
        best_gate = [p[2] for p in passing if p[0] == strategy_id][0]
        write_is_gate_certificate(
            certificate_path=artifacts_dir / "validation_gate_certificate_p4.json",
            strategy_id=strategy_id,
            code_sha256=code_sha,
            all_gates_passed=True,
            gate_details=best_gate.details,
        )
        console.print("[bold green]P4 VALIDATION GATES PASSED![/bold green]")
    else:
        console.print("[bold yellow]P4 Validation gates did not pass.[/bold yellow]")
    console.print(f"Report written -> {md_path}")


@app.command("unlock-p4-holdout")
def cmd_unlock_p4_holdout(
    strategy_id: str = typer.Option(..., help="Frozen P4 Train+Val champion strategy ID."),
    allow_vault_holdout: bool = typer.Option(False, "--allow-vault-holdout"),
    human_override_reason: str | None = typer.Option(None, "--human-override-reason"),
    wave_config: Path = typer.Option(Path("configs/preregistered_p4_oimom.toml")),
    data_root: Path = typer.Option(Path("data")),
    artifacts_dir: Path = typer.Option(Path("artifacts")),
) -> None:
    """One-shot Tier-1 Stage-2 Pre-Tick Holdout (2025-10 -> 2026-10-29) for Priority 4."""
    code_sha = compute_codebase_hash(Path.cwd())
    try:
        authorize_stage_vault(
            stage="holdout",
            allow_unlock=allow_vault_holdout,
            strategy_id=strategy_id,
            train_certificate_path=artifacts_dir / "train_gate_certificate_p4.json",
            validation_certificate_path=artifacts_dir / "validation_gate_certificate_p4.json",
            audit_log_path=artifacts_dir / "vault_access_audit.jsonl",
            expected_code_sha256=code_sha,
            human_override_reason=human_override_reason,
        )
    except VaultLockError as exc:
        console.print(f"[bold red]P4 HOLDOUT VAULT LOCKED:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    wave = P4WaveConfig.from_toml(wave_config)
    spec_map = {s.id: s for s in wave.strategies}
    specs_to_run = (spec_map[strategy_id], spec_map[wave.gates.control_strategy_id])
    bundles, _ = _run_p4_stage(
        data_root=data_root,
        wave=wave,
        specs=specs_to_run,
        eval_start_utc=wave.holdout_start_utc,
        eval_end_utc=wave.holdout_end_utc,
    )
    md_path = artifacts_dir / f"p4_holdout_report_{strategy_id}.md"
    json_path = artifacts_dir / f"p4_holdout_report_{strategy_id}.json"
    write_p4_scorecard(
        report_path=md_path,
        json_path=json_path,
        stage_title=f"Priority 4 Tier-1 Stage-2 Pre-Tick Holdout — `{strategy_id}`",
        window_label=f"{wave.holdout_start_utc.date()} → 2026-10-29 UTC (Strictly Pre-Tick)",
        code_sha256=code_sha,
        bundles=bundles,
    )
    console.print(f"[bold green]P4 Pre-Tick Holdout report written -> {md_path}[/bold green]")


if __name__ == "__main__":
    app()
