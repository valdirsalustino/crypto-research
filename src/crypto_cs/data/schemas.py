"""Strict PyArrow schemas and timestamp/OHLC validation helpers for curated Parquet tables."""

from __future__ import annotations

import logging

import numpy as np
import pyarrow as pa

logger = logging.getLogger(__name__)

MS_PER_HOUR = 3_600_000
MS_PER_4H = 4 * MS_PER_HOUR
MS_PER_DAY = 24 * MS_PER_HOUR

TS_MS_UTC = pa.timestamp("ms", tz="UTC")

KLINE_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("open_ts", TS_MS_UTC, nullable=False),
        pa.field("decision_ts", TS_MS_UTC, nullable=False),
        pa.field("open", pa.float64(), nullable=False),
        pa.field("high", pa.float64(), nullable=False),
        pa.field("low", pa.float64(), nullable=False),
        pa.field("close", pa.float64(), nullable=False),
        pa.field("base_volume", pa.float64(), nullable=False),
        pa.field("quote_volume_usdt", pa.float64(), nullable=False),
        pa.field("trade_count", pa.int64(), nullable=False),
        pa.field("taker_buy_quote_usdt", pa.float64(), nullable=False),
    ]
)

MARK_KLINE_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("open_ts", TS_MS_UTC, nullable=False),
        pa.field("decision_ts", TS_MS_UTC, nullable=False),
        pa.field("mark_open", pa.float64(), nullable=False),
        pa.field("mark_high", pa.float64(), nullable=False),
        pa.field("mark_low", pa.float64(), nullable=False),
        pa.field("mark_close", pa.float64(), nullable=False),
    ]
)

PREMIUM_KLINE_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("open_ts", TS_MS_UTC, nullable=False),
        pa.field("decision_ts", TS_MS_UTC, nullable=False),
        pa.field("premium_open", pa.float64(), nullable=False),
        pa.field("premium_high", pa.float64(), nullable=False),
        pa.field("premium_low", pa.float64(), nullable=False),
        pa.field("premium_close", pa.float64(), nullable=False),
    ]
)

FUNDING_RATE_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("funding_ts", TS_MS_UTC, nullable=False),
        pa.field("raw_calc_time_ms", pa.int64(), nullable=False),
        pa.field("funding_interval_hours", pa.int16(), nullable=False),
        pa.field("funding_rate", pa.float64(), nullable=False),
    ]
)

UNIVERSE_COVERAGE_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("first_open_ts", TS_MS_UTC, nullable=False),
        pa.field("last_decision_ts", TS_MS_UTC, nullable=False),
        pa.field("is_delisted_or_migrated", pa.bool_(), nullable=False),
        pa.field("successor_hint", pa.string(), nullable=False),
        pa.field("expected_4h_bars", pa.int64(), nullable=False),
        pa.field("observed_4h_bars", pa.int64(), nullable=False),
        pa.field("missing_4h_bars", pa.int64(), nullable=False),
        pa.field("peak_30d_quote_vol_usdt", pa.float64(), nullable=False),
        pa.field("min_30d_vol_rank", pa.int32(), nullable=False),
        pa.field("days_in_top30_is", pa.int32(), nullable=False),
    ]
)

EXCHANGE_FILTER_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("price_tick_size", pa.float64(), nullable=False),
        pa.field("qty_step_size", pa.float64(), nullable=False),
        pa.field("exchange_min_notional_usd", pa.float64(), nullable=False),
        pa.field("tier1_maint_margin_rate", pa.float64(), nullable=False),
        pa.field("contract_status", pa.string(), nullable=False),
    ]
)

SPOT_EXCHANGE_FILTER_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),  # Canonical Perp symbol key (e.g. 1000SHIBUSDT)
        pa.field("spot_symbol", pa.string(), nullable=False),  # Raw Binance Spot ticker (e.g. SHIBUSDT)
        pa.field("base_multiplier", pa.float64(), nullable=False),  # 1000.0 for 1000* Perp -> Spot bundles, else 1.0
        pa.field("price_tick_size", pa.float64(), nullable=False),  # Normalized by base_multiplier
        pa.field("qty_step_size", pa.float64(), nullable=False),  # Normalized by 1 / base_multiplier
        pa.field("exchange_min_notional_usd", pa.float64(), nullable=False),
        pa.field("spot_status", pa.string(), nullable=False),
    ]
)

BYBIT_EXCHANGE_FILTER_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),  # Canonical Binance Perp symbol key
        pa.field("bybit_symbol", pa.string(), nullable=False),  # Raw Bybit ticker (e.g. SHIB1000USDT, 10000SATSUSDT)
        pa.field("base_multiplier", pa.float64(), nullable=False),  # Price mult to normalize Bybit -> Binance units
        pa.field("price_tick_size", pa.float64(), nullable=False),  # Normalized by base_multiplier
        pa.field("qty_step_size", pa.float64(), nullable=False),  # Normalized by 1 / base_multiplier
        pa.field("exchange_min_notional_usd", pa.float64(), nullable=False),
        pa.field("tier1_maint_margin_rate", pa.float64(), nullable=False),
        pa.field("funding_interval_min", pa.int32(), nullable=False),
        pa.field("bybit_status", pa.string(), nullable=False),  # Trading or Closed
    ]
)


def snap_funding_timestamps_ms(
    raw_ms: np.ndarray,
    *,
    tolerance_ms: int = 30_000,
    max_warn_tolerance_ms: int = 300_000,
) -> np.ndarray:
    """Snap Binance funding timestamps with millisecond jitter to exact UTC hour boundaries.

    Raises ValueError if any timestamp deviates beyond `tolerance_ms` (unless `max_warn_tolerance_ms`
    is explicitly elevated by the caller).
    """
    arr = np.asarray(raw_ms, dtype=np.int64)
    if arr.size == 0:
        return arr.copy()
    snapped = np.rint(arr / MS_PER_HOUR).astype(np.int64) * MS_PER_HOUR
    drift = np.abs(arr - snapped)
    max_drift = int(drift.max())
    if max_drift > tolerance_ms:
        if max_drift <= max_warn_tolerance_ms and max_warn_tolerance_ms > tolerance_ms:
            logger.warning(
                "Funding timestamp drift up to %d ms exceeded %d ms nominal tolerance; snapped to hour.",
                max_drift,
                tolerance_ms,
            )
        else:
            raise ValueError(
                f"Funding timestamp drift {max_drift} ms exceeds allowed tolerance {tolerance_ms} ms."
            )
    return snapped


def validate_kline_table(table: pa.Table, bar_duration_ms: int) -> None:
    """Assert dual-timestamp invariant (decision_ts == open_ts + bar_duration_ms) and OHLC sanity."""
    if table.num_rows == 0:
        return
    open_ms = table["open_ts"].cast(pa.int64()).to_numpy()
    dec_ms = table["decision_ts"].cast(pa.int64()).to_numpy()
    if not np.all(dec_ms - open_ms == bar_duration_ms):
        raise ValueError(f"decision_ts != open_ts + {bar_duration_ms}ms in kline table")
    opens = table["open"].to_numpy()
    highs = table["high"].to_numpy()
    lows = table["low"].to_numpy()
    closes = table["close"].to_numpy()
    if np.any((opens <= 0) | (highs <= 0) | (lows <= 0) | (closes <= 0)):
        raise ValueError("Non-positive OHLC price detected in kline table")
    if np.any(highs < np.maximum(opens, closes) - 1e-12):
        raise ValueError("Kline high < max(open, close) detected")
    if np.any(lows > np.minimum(opens, closes) + 1e-12):
        raise ValueError("Kline low > min(open, close) detected")


def validate_premium_kline_table(table: pa.Table, bar_duration_ms: int) -> None:
    """Assert dual-timestamp invariant and signed OHLC consistency for perpetual-spot premium index."""
    if table.num_rows == 0:
        return
    open_ms = table["open_ts"].cast(pa.int64()).to_numpy()
    dec_ms = table["decision_ts"].cast(pa.int64()).to_numpy()
    if not np.all(dec_ms - open_ms == bar_duration_ms):
        raise ValueError(f"decision_ts != open_ts + {bar_duration_ms}ms in premium kline table")
    opens = table["premium_open"].to_numpy()
    highs = table["premium_high"].to_numpy()
    lows = table["premium_low"].to_numpy()
    closes = table["premium_close"].to_numpy()
    if not (
        np.all(np.isfinite(opens))
        and np.all(np.isfinite(highs))
        and np.all(np.isfinite(lows))
        and np.all(np.isfinite(closes))
    ):
        raise ValueError("Non-finite signed premium index detected")
    if np.any(highs < np.maximum(opens, closes) - 1e-12):
        raise ValueError("Premium kline high < max(open, close) detected")
    if np.any(lows > np.minimum(opens, closes) + 1e-12):
        raise ValueError("Premium kline low > min(open, close) detected")
