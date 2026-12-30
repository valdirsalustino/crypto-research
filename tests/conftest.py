"""Shared deterministic synthetic 4h panel and Parquet lake fixtures for pytest."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.data.portal import AlignedPanel, ExchangeFilter
from crypto_cs.data.schemas import (
    FUNDING_RATE_SCHEMA,
    KLINE_SCHEMA,
    MARK_KLINE_SCHEMA,
    MS_PER_4H,
)


def make_synthetic_panel(
    *,
    num_bars: int = 360,  # 60 days of 4h bars
    num_symbols: int = 35,
    start_utc: datetime = datetime(2021, 11, 25, 0, 0, 0, tzinfo=UTC),
    seed: int = 42,
) -> AlignedPanel:
    """Create a deterministic, realistic synthetic 4h AlignedPanel with BTCUSDT + alts."""
    rng = np.random.default_rng(seed)
    start_ms = int(start_utc.timestamp() * 1000)
    open_ts_ms = start_ms + np.arange(num_bars, dtype=np.int64) * MS_PER_4H
    decision_ts_ms = open_ts_ms + MS_PER_4H

    symbols = tuple(["BTCUSDT", "ETHUSDT"] + [f"ALT{i:02d}USDT" for i in range(1, num_symbols - 1)])
    s_len = len(symbols)

    # Distinct per-symbol volatility and volume tiers so Top-30 and inverse-vol weighting are nontrivial
    base_vols = np.linspace(0.012, 0.045, s_len)
    drifts = rng.normal(0.0, 0.0005, size=s_len)
    log_rets = rng.normal(drifts, base_vols, size=(num_bars, s_len))

    init_px = np.linspace(50_000.0, 1.5, s_len)
    close = init_px * np.exp(np.cumsum(log_rets, axis=0))
    open_px = np.empty_like(close)
    open_px[0] = init_px
    # Small realistic open/close gap (1-3 bps)
    open_px[1:] = close[:-1] * (1.0 + rng.normal(0.0, 0.0002, size=(num_bars - 1, s_len)))
    high = np.maximum(open_px, close) * (1.0 + np.abs(rng.normal(0.0, 0.004, size=(num_bars, s_len))))
    low = np.minimum(open_px, close) * (1.0 - np.abs(rng.normal(0.0, 0.004, size=(num_bars, s_len))))

    # Mark prices closely track trade prices
    mark_open = open_px * (1.0 + rng.normal(0.0, 0.0001, size=(num_bars, s_len)))
    mark_close = close * (1.0 + rng.normal(0.0, 0.0001, size=(num_bars, s_len)))
    mark_high = np.maximum(mark_open, mark_close) * 1.003
    mark_low = np.minimum(mark_open, mark_close) * 0.997

    vol_tiers = np.geomspace(5e8, 1e6, s_len)
    quote_vol = vol_tiers * rng.uniform(0.7, 1.3, size=(num_bars, s_len))
    taker_buy_quote = quote_vol * rng.uniform(0.42, 0.58, size=(num_bars, s_len))
    base_vol = quote_vol / close
    trade_cnt = np.full((num_bars, s_len), 1000, dtype=np.int64)
    premium_close = rng.normal(0.0001, 0.0004, size=(num_bars, s_len))

    # 8h funding settlements at decision_ts divisible by 8h (00:00, 08:00, 16:00 UTC)
    is_8h_boundary = (decision_ts_ms % (8 * 3_600_000)) == 0
    funding_rate_sum = np.zeros((num_bars, s_len), dtype=np.float64)
    funding_mark_rate_sum = np.zeros((num_bars, s_len), dtype=np.float64)
    funding_event_count = np.zeros((num_bars, s_len), dtype=np.int16)

    sym_funding_bias = np.linspace(-0.0003, 0.0008, s_len)
    for k in range(num_bars):
        if is_8h_boundary[k]:
            rates = sym_funding_bias + rng.normal(0.0, 0.0001, size=s_len)
            funding_rate_sum[k] = rates
            funding_mark_rate_sum[k] = mark_close[k] * rates
            funding_event_count[k] = 1

    filters = {
        sym: ExchangeFilter(
            symbol=sym,
            price_tick_size=0.01,
            qty_step_size=0.001 if sym == "BTCUSDT" else 0.01,
            exchange_min_notional_usd=50.0 if sym == "BTCUSDT" else 5.0,
            tier1_maint_margin_rate=0.025,
        )
        for sym in symbols
    }

    return AlignedPanel(
        open_ts_ms=open_ts_ms,
        decision_ts_ms=decision_ts_ms,
        symbols=symbols,
        open=open_px,
        high=high,
        low=low,
        close=close,
        base_volume=base_vol,
        quote_volume_usdt=quote_vol,
        taker_buy_quote_usdt=taker_buy_quote,
        trade_count=trade_cnt,
        mark_open=mark_open,
        mark_high=mark_high,
        mark_low=mark_low,
        mark_close=mark_close,
        premium_close=premium_close,
        funding_rate_sum=funding_rate_sum,
        funding_mark_rate_sum=funding_mark_rate_sum,
        funding_event_count=funding_event_count,
        exchange_filters=filters,
    )


def write_synthetic_parquet_lake(
    data_root: Path,
    *,
    start_utc: datetime = datetime(2024, 12, 20, 0, 0, 0, tzinfo=UTC),
    num_bars: int = 120,  # spans 2024-12-20 -> 2025-01-09 (crosses IS/OOS vault boundary)
) -> Path:
    """Write minimal curated Parquet files spanning IS and OOS for VaultLock / Portal testing."""
    curated = data_root / "curated"
    meta = data_root / "metadata"
    curated.mkdir(parents=True, exist_ok=True)
    meta.mkdir(parents=True, exist_ok=True)

    start_ms = int(start_utc.timestamp() * 1000)
    syms = ["BTCUSDT", "ETHUSDT"]
    k_rows: dict[str, list] = {c: [] for c in KLINE_SCHEMA.names}
    m_rows: dict[str, list] = {c: [] for c in MARK_KLINE_SCHEMA.names}
    f_rows: dict[str, list] = {c: [] for c in FUNDING_RATE_SCHEMA.names}

    for s_idx, sym in enumerate(syms):
        px = 50_000.0 if s_idx == 0 else 3_000.0
        for b in range(num_bars):
            ot = start_ms + b * MS_PER_4H
            dt = ot + MS_PER_4H
            c_px = px * (1.0 + 0.001 * ((b % 5) - 2))
            k_rows["symbol"].append(sym)
            k_rows["open_ts"].append(ot)
            k_rows["decision_ts"].append(dt)
            k_rows["open"].append(px)
            k_rows["high"].append(max(px, c_px) * 1.002)
            k_rows["low"].append(min(px, c_px) * 0.998)
            k_rows["close"].append(c_px)
            k_rows["base_volume"].append(100.0)
            k_rows["quote_volume_usdt"].append(100.0 * c_px)
            k_rows["trade_count"].append(500)
            k_rows["taker_buy_quote_usdt"].append(50.0 * c_px)

            m_rows["symbol"].append(sym)
            m_rows["open_ts"].append(ot)
            m_rows["decision_ts"].append(dt)
            m_rows["mark_open"].append(px)
            m_rows["mark_high"].append(max(px, c_px) * 1.001)
            m_rows["mark_low"].append(min(px, c_px) * 0.999)
            m_rows["mark_close"].append(c_px)

            if dt % (8 * 3_600_000) == 0:
                f_rows["symbol"].append(sym)
                f_rows["funding_ts"].append(dt)
                f_rows["raw_calc_time_ms"].append(dt + 7)  # 7ms jitter
                f_rows["funding_interval_hours"].append(8)
                f_rows["funding_rate"].append(0.0001 if s_idx == 0 else -0.0002)
            px = c_px

    pq.write_table(
        pa.table(
            {
                "symbol": pa.array(k_rows["symbol"], type=pa.string()),
                "open_ts": pa.array(k_rows["open_ts"], type=pa.timestamp("ms", tz="UTC")),
                "decision_ts": pa.array(k_rows["decision_ts"], type=pa.timestamp("ms", tz="UTC")),
                "open": pa.array(k_rows["open"], type=pa.float64()),
                "high": pa.array(k_rows["high"], type=pa.float64()),
                "low": pa.array(k_rows["low"], type=pa.float64()),
                "close": pa.array(k_rows["close"], type=pa.float64()),
                "base_volume": pa.array(k_rows["base_volume"], type=pa.float64()),
                "quote_volume_usdt": pa.array(k_rows["quote_volume_usdt"], type=pa.float64()),
                "trade_count": pa.array(k_rows["trade_count"], type=pa.int64()),
                "taker_buy_quote_usdt": pa.array(k_rows["taker_buy_quote_usdt"], type=pa.float64()),
            },
            schema=KLINE_SCHEMA,
        ),
        curated / "klines_4h.parquet",
    )
    pq.write_table(
        pa.table(
            {
                "symbol": pa.array(m_rows["symbol"], type=pa.string()),
                "open_ts": pa.array(m_rows["open_ts"], type=pa.timestamp("ms", tz="UTC")),
                "decision_ts": pa.array(m_rows["decision_ts"], type=pa.timestamp("ms", tz="UTC")),
                "mark_open": pa.array(m_rows["mark_open"], type=pa.float64()),
                "mark_high": pa.array(m_rows["mark_high"], type=pa.float64()),
                "mark_low": pa.array(m_rows["mark_low"], type=pa.float64()),
                "mark_close": pa.array(m_rows["mark_close"], type=pa.float64()),
            },
            schema=MARK_KLINE_SCHEMA,
        ),
        curated / "mark_klines_4h.parquet",
    )
    pq.write_table(
        pa.table(
            {
                "symbol": pa.array(f_rows["symbol"], type=pa.string()),
                "funding_ts": pa.array(f_rows["funding_ts"], type=pa.timestamp("ms", tz="UTC")),
                "raw_calc_time_ms": pa.array(f_rows["raw_calc_time_ms"], type=pa.int64()),
                "funding_interval_hours": pa.array(f_rows["funding_interval_hours"], type=pa.int16()),
                "funding_rate": pa.array(f_rows["funding_rate"], type=pa.float64()),
            },
            schema=FUNDING_RATE_SCHEMA,
        ),
        curated / "funding_rates.parquet",
    )
    return data_root


@pytest.fixture
def default_venue() -> VenueConfig:
    return VenueConfig()


@pytest.fixture
def synthetic_panel() -> AlignedPanel:
    return make_synthetic_panel()
