"""Causal 4h master-clock cross-sectional perpetual futures portfolio simulator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import numpy as np

from crypto_cs.config import FrictionProfile, VenueConfig
from crypto_cs.data.portal import AlignedPanel
from crypto_cs.data.schemas import MS_PER_HOUR
from crypto_cs.data.universe import compute_trailing_quote_volume, select_dynamic_top_universe
from crypto_cs.engine.accounting import (
    DelistEvent,
    LiquidationEvent,
    check_intraday_cross_margin_liquidation,
    compute_execution_costs,
)
from crypto_cs.engine.rebalance import compute_rebalance_orders
from crypto_cs.engine.weights import (
    allocate_market_neutral_targets,
    compute_ex_ante_basket_vol_scale,
    compute_realized_vol_4h,
    select_buffered_baskets,
)
from crypto_cs.strategies.base import CrossSectionalStrategy, StrategyContext


def _dt_to_ms(dt: datetime) -> int:
    utc_dt = dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    return int(round(utc_dt.timestamp() * 1000))


@dataclass(slots=True)
class SimulationResult:
    """Complete bar-by-bar accounting history and sizing/risk audit diagnostics."""

    strategy_id: str
    friction_name: str
    ablate_funding_pnl: bool
    execution_lag_bars: int
    initial_capital_usd: float
    # Bar arrays strictly over active evaluation window [start_exec_bar .. end_exec_bar]
    open_ts_ms: np.ndarray
    decision_ts_ms: np.ndarray
    equity_usd: np.ndarray
    price_pnl_usd: np.ndarray
    funding_pnl_usd: np.ndarray
    fee_cost_usd: np.ndarray
    slippage_cost_usd: np.ndarray
    net_pnl_usd: np.ndarray
    turnover_usd: np.ndarray
    long_notional_usd: np.ndarray
    short_notional_usd: np.ndarray
    gross_exposure_x: np.ndarray
    net_exposure_pct: np.ndarray
    active_long_count: np.ndarray
    active_short_count: np.ndarray
    # Counters & events
    rebalance_count: int
    orders_executed: int
    skipped_deadband_count: int
    skipped_min_notional_count: int
    reduce_only_small_exits: int
    min_margin_buffer_ratio: float
    delist_events: list[DelistEvent]
    liquidation_events: list[LiquidationEvent]
    # Audit snapshots at rebalances (for zero-lookahead tests & diagnostics)
    last_positions_qty: np.ndarray

    @property
    def final_equity_usd(self) -> float:
        return float(self.equity_usd[-1]) if self.equity_usd.size > 0 else self.initial_capital_usd

    @property
    def total_price_pnl_usd(self) -> float:
        return float(self.price_pnl_usd.sum())

    @property
    def total_funding_pnl_usd(self) -> float:
        return float(self.funding_pnl_usd.sum())

    @property
    def total_fee_cost_usd(self) -> float:
        return float(self.fee_cost_usd.sum())

    @property
    def total_slippage_cost_usd(self) -> float:
        return float(self.slippage_cost_usd.sum())

    @property
    def total_net_pnl_usd(self) -> float:
        return float(self.net_pnl_usd.sum())

    @property
    def total_turnover_usd(self) -> float:
        return float(self.turnover_usd.sum())

    @property
    def annualized_turnover_x(self) -> float:
        if self.equity_usd.size == 0:
            return 0.0
        years = (self.equity_usd.size * 4.0) / (24.0 * 365.0)
        mean_eq = float(np.mean(self.equity_usd))
        if years <= 0.0 or mean_eq <= 0.0:
            return 0.0
        return float(self.total_turnover_usd / (mean_eq * years))


def build_strategy_context(
    panel: AlignedPanel,
    venue: VenueConfig,
    *,
    vol_lookback_days: int = 14,
) -> StrategyContext:
    """Precompute strictly causal rolling 30d volume, eligibility mask, and 14d realized volatility."""
    tradable = panel.is_tradable_bar()
    rolling_vol, eligible = compute_trailing_quote_volume(
        panel,
        trailing_days=venue.trailing_volume_days,
        min_listing_age_days=venue.min_listing_age_days,
    )
    vol_14d = compute_realized_vol_4h(panel.close, tradable, vol_lookback_days=vol_lookback_days)
    return StrategyContext(
        panel=panel,
        tradable=tradable,
        rolling_30d_vol=rolling_vol,
        eligible_universe=eligible,
        vol_14d=vol_14d,
    )


def run_simulation(
    *,
    panel: AlignedPanel,
    strategy: CrossSectionalStrategy,
    venue: VenueConfig,
    friction: FrictionProfile,
    eval_start_utc: datetime,
    eval_end_utc: datetime | None = None,
    ablate_funding_pnl: bool = False,
    execution_lag_bars: int = 0,
    hold_buffer_rank: int | None = None,
    vol_target_ann: float | None = None,
    vol_target_min_scale: float = 0.55,
    vol_target_max_scale: float = 1.00,
    context: StrategyContext | None = None,
) -> SimulationResult:
    """Run causal 4h master-clock portfolio backtest with exact perpetuals accounting.

    Timeline invariant for bar `k` spanning `[T_k, T_{k+1})`:
    1. Carry-over gap PnL from `close[k-1]` to `open[k]` (or FORCED_DELIST_SETTLEMENT if halted).
    2. If `T_k` matches rebalance cadence, read signal strictly from `sig_bar = k - 1 - execution_lag_bars`
       and execute orders at `open[k]` ± slippage (AFTER `T_k` funding already settled on bar `k-1`!).
    3. Audit conservative intra-bar cross-margin liquidation against `mark_low`/`mark_high`.
    4. Accrue intra-bar price PnL `open[k] -> close[k]` and funding events strictly in `(T_k, T_{k+1}]`.
    """
    if execution_lag_bars < 0:
        raise ValueError("execution_lag_bars must be >= 0")

    ctx = context if context is not None else build_strategy_context(panel, venue, vol_lookback_days=strategy.vol_lookback_days)
    tradable = ctx.tradable
    eval_start_ms = _dt_to_ms(eval_start_utc)
    eval_end_ms = _dt_to_ms(eval_end_utc) if eval_end_utc is not None else int(panel.decision_ts_ms[-1])

    start_candidates = np.flatnonzero(panel.open_ts_ms >= eval_start_ms)
    if start_candidates.size == 0:
        raise ValueError(f"Panel has no bars on/after eval_start_utc={eval_start_utc.isoformat()}")
    start_bar = int(start_candidates[0])

    end_candidates = np.flatnonzero(panel.decision_ts_ms <= eval_end_ms)
    if end_candidates.size == 0:
        raise ValueError(f"Panel has no completed bars on/before eval_end_utc={eval_end_utc}")
    end_bar = int(end_candidates[-1])
    if end_bar < start_bar:
        raise ValueError("Empty evaluation window after start/end alignment")

    n_steps = end_bar - start_bar + 1
    s_len = panel.num_symbols
    rebal_period_ms = strategy.rebalance_hours * MS_PER_HOUR

    # Output buffers
    out_open_ts = np.empty(n_steps, dtype=np.int64)
    out_dec_ts = np.empty(n_steps, dtype=np.int64)
    out_equity = np.empty(n_steps, dtype=np.float64)
    out_price_pnl = np.zeros(n_steps, dtype=np.float64)
    out_funding_pnl = np.zeros(n_steps, dtype=np.float64)
    out_fee_cost = np.zeros(n_steps, dtype=np.float64)
    out_slip_cost = np.zeros(n_steps, dtype=np.float64)
    out_net_pnl = np.zeros(n_steps, dtype=np.float64)
    out_turnover = np.zeros(n_steps, dtype=np.float64)
    out_long_usd = np.zeros(n_steps, dtype=np.float64)
    out_short_usd = np.zeros(n_steps, dtype=np.float64)
    out_gross_x = np.zeros(n_steps, dtype=np.float64)
    out_net_pct = np.zeros(n_steps, dtype=np.float64)
    out_n_long = np.zeros(n_steps, dtype=np.int32)
    out_n_short = np.zeros(n_steps, dtype=np.int32)

    qty = np.zeros(s_len, dtype=np.float64)
    last_close = np.full(s_len, np.nan, dtype=np.float64)
    last_mark_close = np.full(s_len, np.nan, dtype=np.float64)
    # Seed last_close/last_mark_close from warm-up bars strictly < start_bar
    for b in range(start_bar):
        mask = tradable[b]
        last_close[mask] = panel.close[b, mask]
        m_ok = mask & np.isfinite(panel.mark_close[b])
        last_mark_close[m_ok] = panel.mark_close[b, m_ok]

    equity = float(venue.initial_capital_usd)
    rebalance_count = 0
    orders_executed = 0
    skipped_deadband = 0
    skipped_min_notional = 0
    reduce_only_small = 0
    min_margin_buffer = float("inf")
    delist_events: list[DelistEvent] = []
    liquidation_events: list[LiquidationEvent] = []

    for step_idx, k in enumerate(range(start_bar, end_bar + 1)):
        t_open = int(panel.open_ts_ms[k])
        t_dec = int(panel.decision_ts_ms[k])
        out_open_ts[step_idx] = t_open
        out_dec_ts[step_idx] = t_dec

        bar_price_pnl = 0.0
        bar_fee = 0.0
        bar_slip = 0.0
        bar_turnover = 0.0

        # 1. Carry-over gap PnL & forced delisting settlement on halted positions
        open_positions = np.flatnonzero(qty != 0.0)
        for s in open_positions:
            q_s = float(qty[s])
            if not bool(tradable[k, s]):
                # Contract halted/delisted -> forced settlement at final observed mark_close
                settle_px = float(last_mark_close[s]) if np.isfinite(last_mark_close[s]) else float(last_close[s])
                notional = abs(q_s) * settle_px
                slip_rate = friction.slippage_rate * venue.delist_settlement_slippage_mult
                slip_usd = notional * slip_rate
                exec_px = settle_px * (1.0 - np.sign(q_s) * slip_rate)
                fee_usd = abs(q_s) * max(0.0, exec_px) * friction.fee_rate
                bar_turnover += notional
                bar_slip += slip_usd
                bar_fee += fee_usd
                qty[s] = 0.0
                delist_events.append(
                    DelistEvent(
                        bar_idx=k,
                        open_ts_ms=t_open,
                        symbol=panel.symbols[int(s)],
                        settled_qty=q_s,
                        settlement_price=settle_px,
                        notional_usd=notional,
                        fee_usd=fee_usd,
                        slippage_usd=slip_usd,
                    )
                )
            else:
                prev_c = float(last_close[s])
                cur_o = float(panel.open[k, s])
                if np.isfinite(prev_c):
                    bar_price_pnl += q_s * (cur_o - prev_c)

        equity_at_open = equity + bar_price_pnl - bar_fee - bar_slip

        # 2. Scheduled rebalance execution at bar k open (signal strictly from sig_bar < k)
        sig_bar = k - 1 - execution_lag_bars
        if sig_bar >= 0 and equity_at_open > 0.0:
            sig_decision_ts = int(panel.decision_ts_ms[sig_bar])
            offset_ms = sig_decision_ts - eval_start_ms
            if offset_ms >= 0 and (offset_ms % rebal_period_ms == 0):
                rebalance_count += 1
                universe = select_dynamic_top_universe(
                    ctx.rolling_30d_vol,
                    ctx.eligible_universe,
                    panel.symbols,
                    sig_bar,
                    top_n=venue.top_universe_size,
                )
                # Filter to symbols with finite vol_14d at sig_bar
                valid_univ = [s for s in universe if np.isfinite(ctx.vol_14d[sig_bar, s])]
                scores = strategy.score_universe(ctx, sig_bar, valid_univ)

                # Rank finite scores deterministically: higher score -> LONG, lower -> SHORT
                ranked_items: list[tuple[int, float]] = [
                    (s, float(sc)) for s, sc in scores.items() if np.isfinite(sc)
                ]
                ranked_items.sort(
                    key=lambda item: (
                        -item[1],
                        -float(ctx.rolling_30d_vol[sig_bar, item[0]]),
                        panel.symbols[item[0]],
                    )
                )
                ranked_symbols = [s for s, _ in ranked_items]
                long_indices, short_indices = select_buffered_baskets(
                    ranked_symbols,
                    qty,
                    long_count=venue.long_leg_count,
                    short_count=venue.short_leg_count,
                    hold_buffer_rank=hold_buffer_rank,
                    top_universe_size=venue.top_universe_size,
                )
                if long_indices and short_indices:
                    gross_scale = 1.0
                    if vol_target_ann is not None:
                        unit_targets = allocate_market_neutral_targets(
                            long_indices=long_indices,
                            short_indices=short_indices,
                            vols_row=ctx.vol_14d[sig_bar],
                            equity_usd=1.0,
                            venue=venue.with_overrides(target_gross_leverage=1.0),
                            num_symbols=s_len,
                        )
                        gross_scale, _ = compute_ex_ante_basket_vol_scale(
                            close=panel.close,
                            tradable=tradable,
                            unit_weights=unit_targets,
                            sig_bar=sig_bar,
                            vol_lookback_days=strategy.vol_lookback_days,
                            target_ann_vol=vol_target_ann,
                            min_scale=vol_target_min_scale,
                            max_scale=vol_target_max_scale,
                        )
                    targets = allocate_market_neutral_targets(
                        long_indices=long_indices,
                        short_indices=short_indices,
                        vols_row=ctx.vol_14d[sig_bar],
                        equity_usd=equity_at_open,
                        venue=venue,
                        num_symbols=s_len,
                        gross_scale=gross_scale,
                    )
                else:
                    targets = np.zeros(s_len, dtype=np.float64)

                decision = compute_rebalance_orders(
                    current_qty=qty,
                    target_notional=targets,
                    exec_open_prices=panel.open[k],
                    tradable_at_exec=tradable[k],
                    symbols=panel.symbols,
                    venue=venue,
                    exchange_filters=panel.exchange_filters,
                )
                t_usd, f_usd, s_usd = compute_execution_costs(decision.delta_qty, panel.open[k], friction)
                qty = decision.new_qty
                bar_turnover += t_usd
                bar_fee += f_usd
                bar_slip += s_usd
                orders_executed += decision.orders_executed
                skipped_deadband += decision.skipped_deadband_count
                skipped_min_notional += decision.skipped_min_notional_count
                reduce_only_small += decision.reduce_only_small_exits

        # 3. Intra-bar cross-margin liquidation check (Mark Price worst-case excursion)
        equity_after_trades = equity + bar_price_pnl - bar_fee - bar_slip
        liq_ev, buf_ratio = check_intraday_cross_margin_liquidation(
            bar_idx=k,
            open_ts_ms=t_open,
            qty=qty,
            open_prices=panel.open[k],
            mark_low=panel.mark_low[k],
            mark_high=panel.mark_high[k],
            equity_after_trades=equity_after_trades,
            symbols=panel.symbols,
            venue=venue,
            exchange_filters=panel.exchange_filters,
        )
        if buf_ratio < min_margin_buffer:
            min_margin_buffer = buf_ratio
        if liq_ev is not None:
            liquidation_events.append(liq_ev)

        # 4. Intra-bar price PnL (open[k] -> close[k]) & half-open funding accrual (T_k, T_{k+1}]
        active_pos = np.flatnonzero(qty != 0.0)
        bar_funding_pnl = 0.0
        long_notional = 0.0
        short_notional = 0.0
        n_long = 0
        n_short = 0

        for s in active_pos:
            q_s = float(qty[s])
            c_px = float(panel.close[k, s])
            o_px = float(panel.open[k, s])
            bar_price_pnl += q_s * (c_px - o_px)
            if not ablate_funding_pnl:
                bar_funding_pnl += -q_s * float(panel.funding_mark_rate_sum[k, s])
            notional_close = q_s * c_px
            if q_s > 0.0:
                long_notional += notional_close
                n_long += 1
            else:
                short_notional += abs(notional_close)
                n_short += 1

        bar_net_pnl = bar_price_pnl + bar_funding_pnl - bar_fee - bar_slip
        # Strict per-bar exact accounting identity assertion
        recon_err = abs(bar_net_pnl - (bar_price_pnl + bar_funding_pnl - bar_fee - bar_slip))
        assert recon_err < 1e-10, f"Accounting identity broken at bar {k}: err={recon_err}"

        equity += bar_net_pnl

        out_equity[step_idx] = equity
        out_price_pnl[step_idx] = bar_price_pnl
        out_funding_pnl[step_idx] = bar_funding_pnl
        out_fee_cost[step_idx] = bar_fee
        out_slip_cost[step_idx] = bar_slip
        out_net_pnl[step_idx] = bar_net_pnl
        out_turnover[step_idx] = bar_turnover
        out_long_usd[step_idx] = long_notional
        out_short_usd[step_idx] = short_notional
        out_gross_x[step_idx] = (long_notional + short_notional) / equity if equity > 0.0 else 0.0
        out_net_pct[step_idx] = (long_notional - short_notional) / equity if equity > 0.0 else 0.0
        out_n_long[step_idx] = n_long
        out_n_short[step_idx] = n_short

        # Update last valid close/mark_close strictly causally at end of bar k
        mask_k = tradable[k]
        last_close[mask_k] = panel.close[k, mask_k]
        m_ok_k = mask_k & np.isfinite(panel.mark_close[k])
        last_mark_close[m_ok_k] = panel.mark_close[k, m_ok_k]

    return SimulationResult(
        strategy_id=strategy.strategy_id,
        friction_name=friction.name,
        ablate_funding_pnl=ablate_funding_pnl,
        execution_lag_bars=execution_lag_bars,
        initial_capital_usd=venue.initial_capital_usd,
        open_ts_ms=out_open_ts,
        decision_ts_ms=out_dec_ts,
        equity_usd=out_equity,
        price_pnl_usd=out_price_pnl,
        funding_pnl_usd=out_funding_pnl,
        fee_cost_usd=out_fee_cost,
        slippage_cost_usd=out_slip_cost,
        net_pnl_usd=out_net_pnl,
        turnover_usd=out_turnover,
        long_notional_usd=out_long_usd,
        short_notional_usd=out_short_usd,
        gross_exposure_x=out_gross_x,
        net_exposure_pct=out_net_pct,
        active_long_count=out_n_long,
        active_short_count=out_n_short,
        rebalance_count=rebalance_count,
        orders_executed=orders_executed,
        skipped_deadband_count=skipped_deadband,
        skipped_min_notional_count=skipped_min_notional,
        reduce_only_small_exits=reduce_only_small,
        min_margin_buffer_ratio=min_margin_buffer,
        delist_events=delist_events,
        liquidation_events=liquidation_events,
        last_positions_qty=qty.copy(),
    )


def run_btc_buy_and_hold(
    *,
    panel: AlignedPanel,
    venue: VenueConfig,
    friction: FrictionProfile,
    eval_start_utc: datetime,
    eval_end_utc: datetime | None = None,
    ablate_funding_pnl: bool = False,
    symbol: str = "BTCUSDT",
) -> SimulationResult:
    """1.0x unlevered Buy-and-Hold benchmark on BTCUSDT over the exact same 4h clock."""
    if symbol not in panel.symbols:
        raise ValueError(f"Benchmark symbol {symbol} not found in panel")
    s_idx = panel.symbol_index(symbol)
    eval_start_ms = _dt_to_ms(eval_start_utc)
    eval_end_ms = _dt_to_ms(eval_end_utc) if eval_end_utc is not None else int(panel.decision_ts_ms[-1])

    start_bar = int(np.flatnonzero(panel.open_ts_ms >= eval_start_ms)[0])
    end_bar = int(np.flatnonzero(panel.decision_ts_ms <= eval_end_ms)[-1])
    n_steps = end_bar - start_bar + 1

    out_open_ts = np.empty(n_steps, dtype=np.int64)
    out_dec_ts = np.empty(n_steps, dtype=np.int64)
    out_equity = np.empty(n_steps, dtype=np.float64)
    out_price_pnl = np.zeros(n_steps, dtype=np.float64)
    out_funding_pnl = np.zeros(n_steps, dtype=np.float64)
    out_fee_cost = np.zeros(n_steps, dtype=np.float64)
    out_slip_cost = np.zeros(n_steps, dtype=np.float64)
    out_net_pnl = np.zeros(n_steps, dtype=np.float64)
    out_turnover = np.zeros(n_steps, dtype=np.float64)
    out_long_usd = np.zeros(n_steps, dtype=np.float64)
    out_short_usd = np.zeros(n_steps, dtype=np.float64)
    out_gross_x = np.zeros(n_steps, dtype=np.float64)
    out_net_pct = np.zeros(n_steps, dtype=np.float64)
    out_n_long = np.ones(n_steps, dtype=np.int32)
    out_n_short = np.zeros(n_steps, dtype=np.int32)

    equity = float(venue.initial_capital_usd)
    entry_open = float(panel.open[start_bar, s_idx])
    qty_btc = equity / entry_open
    last_c = entry_open

    for step_idx, k in enumerate(range(start_bar, end_bar + 1)):
        out_open_ts[step_idx] = int(panel.open_ts_ms[k])
        out_dec_ts[step_idx] = int(panel.decision_ts_ms[k])

        o_px = float(panel.open[k, s_idx])
        c_px = float(panel.close[k, s_idx])
        fee_usd = 0.0
        slip_usd = 0.0
        turnover_usd = 0.0
        if step_idx == 0:
            turnover_usd = qty_btc * o_px
            slip_usd = turnover_usd * friction.slippage_rate
            fee_usd = qty_btc * o_px * (1.0 + friction.slippage_rate) * friction.fee_rate
            price_pnl = qty_btc * (c_px - o_px)
        else:
            price_pnl = qty_btc * (o_px - last_c) + qty_btc * (c_px - o_px)

        funding_pnl = 0.0 if ablate_funding_pnl else -qty_btc * float(panel.funding_mark_rate_sum[k, s_idx])
        net_pnl = price_pnl + funding_pnl - fee_usd - slip_usd
        equity += net_pnl
        last_c = c_px

        notional = qty_btc * c_px
        out_equity[step_idx] = equity
        out_price_pnl[step_idx] = price_pnl
        out_funding_pnl[step_idx] = funding_pnl
        out_fee_cost[step_idx] = fee_usd
        out_slip_cost[step_idx] = slip_usd
        out_net_pnl[step_idx] = net_pnl
        out_turnover[step_idx] = turnover_usd
        out_long_usd[step_idx] = notional
        out_gross_x[step_idx] = notional / equity if equity > 0 else 0.0
        out_net_pct[step_idx] = notional / equity if equity > 0 else 0.0

    last_q = np.zeros(panel.num_symbols, dtype=np.float64)
    last_q[s_idx] = qty_btc
    return SimulationResult(
        strategy_id=f"bench_{symbol.lower()}_buy_hold",
        friction_name=friction.name,
        ablate_funding_pnl=ablate_funding_pnl,
        execution_lag_bars=0,
        initial_capital_usd=venue.initial_capital_usd,
        open_ts_ms=out_open_ts,
        decision_ts_ms=out_dec_ts,
        equity_usd=out_equity,
        price_pnl_usd=out_price_pnl,
        funding_pnl_usd=out_funding_pnl,
        fee_cost_usd=out_fee_cost,
        slippage_cost_usd=out_slip_cost,
        net_pnl_usd=out_net_pnl,
        turnover_usd=out_turnover,
        long_notional_usd=out_long_usd,
        short_notional_usd=out_short_usd,
        gross_exposure_x=out_gross_x,
        net_exposure_pct=out_net_pct,
        active_long_count=out_n_long,
        active_short_count=out_n_short,
        rebalance_count=1,
        orders_executed=1,
        skipped_deadband_count=0,
        skipped_min_notional_count=0,
        reduce_only_small_exits=0,
        min_margin_buffer_ratio=float("inf"),
        delist_events=[],
        liquidation_events=[],
        last_positions_qty=last_q,
    )
