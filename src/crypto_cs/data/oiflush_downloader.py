"""Zero-API-key Binance Vision downloader for Priority 3 (BTCUSDT 5m OI metrics + 1m Spot/Perp/Premium)."""

from __future__ import annotations

import asyncio
import io
import logging
import zipfile
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from crypto_cs.data.downloader import _fetch_archive_zip, month_sequence

logger = logging.getLogger(__name__)

VISION_BASE = "https://data.binance.vision/data"
MS_PER_1M = 60_000
MS_PER_5M = 300_000

METRICS_5M_SCHEMA = pa.schema(
    [
        ("ts_ms", pa.int64()),
        ("sum_open_interest", pa.float64()),
        ("sum_open_interest_value", pa.float64()),
        ("count_toptrader_long_short_ratio", pa.float64()),
        ("sum_toptrader_long_short_ratio", pa.float64()),
        ("count_long_short_ratio", pa.float64()),
        ("sum_taker_long_short_vol_ratio", pa.float64()),
    ]
)

KLINE_1M_SCHEMA = pa.schema(
    [
        ("open_ts_ms", pa.int64()),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
        ("base_volume", pa.float64()),
        ("quote_volume_usdt", pa.float64()),
        ("taker_buy_quote_usdt", pa.float64()),
    ]
)

PREMIUM_1M_SCHEMA = pa.schema(
    [
        ("open_ts_ms", pa.int64()),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
    ]
)


@dataclass(frozen=True, slots=True)
class P3DownloadSummary:
    symbol: str
    start_date: str
    end_date: str
    metrics_5m_rows: int
    metrics_missing_days: int
    perp_1m_rows: int
    spot_1m_rows: int
    premium_1m_rows: int
    output_dir: Path


def _date_sequence(start_d: date, end_d: date) -> list[date]:
    out: list[date] = []
    cur = start_d
    while cur <= end_d:
        out.append(cur)
        cur += timedelta(days=1)
    return out


def _normalize_binance_ts_ms(raw_ts: int) -> int:
    """Normalize Binance Spot >= 2025-01-01 microsecond timestamps (16-digit) to milliseconds."""
    if raw_ts >= 10**14:
        return raw_ts // 1000
    return raw_ts


def _safe_float(val: str) -> float:
    val = val.strip()
    if not val:
        return float("nan")
    try:
        return float(val)
    except ValueError:
        return float("nan")


def parse_metrics_5m_zip(
    raw_zip: bytes,
) -> list[tuple[int, float, float, float, float, float, float]]:
    """Parse Binance Futures UM daily/metrics 5m CSV ZIP into UTC epoch-ms rows."""
    rows: list[tuple[int, float, float, float, float, float, float]] = []
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        for name in zf.namelist():
            if not name.endswith(".csv"):
                continue
            with zf.open(name) as fh:
                col_idx: dict[str, int] | None = None
                for raw_line in fh:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line:
                        continue
                    parts = line.split(",")
                    if parts[0].lower() == "create_time":
                        col_idx = {c.strip().lower(): idx for idx, c in enumerate(parts)}
                        continue
                    if len(parts) < 8:
                        continue
                    ts_str = parts[0].strip()
                    if ts_str.isdigit():
                        ts_ms = _normalize_binance_ts_ms(int(ts_str))
                    else:
                        try:
                            dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
                        except ValueError:
                            continue
                        ts_ms = int(dt.timestamp() * 1000)

                    if col_idx is not None:
                        c_oi = col_idx.get("sum_open_interest", 2)
                        c_oiv = col_idx.get("sum_open_interest_value", 3)
                        c_ctls = col_idx.get("count_toptrader_long_short_ratio", 4)
                        c_stls = col_idx.get("sum_toptrader_long_short_ratio", 5)
                        c_cls = col_idx.get("count_long_short_ratio", 6)
                        c_tkr = col_idx.get("sum_taker_long_short_vol_ratio", 7)
                    else:
                        c_oi, c_oiv, c_ctls, c_stls, c_cls, c_tkr = 2, 3, 4, 5, 6, 7

                    rows.append(
                        (
                            ts_ms,
                            _safe_float(parts[c_oi]),
                            _safe_float(parts[c_oiv]),
                            _safe_float(parts[c_ctls]),
                            _safe_float(parts[c_stls]),
                            _safe_float(parts[c_cls]),
                            _safe_float(parts[c_tkr]),
                        )
                    )
    return rows


def parse_kline_1m_zip(
    raw_zip: bytes,
) -> list[tuple[int, float, float, float, float, float, float, float]]:
    """Parse Binance 1m Spot or Futures kline CSV ZIP with microsecond timestamp normalization."""
    rows: list[tuple[int, float, float, float, float, float, float, float]] = []
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        for name in zf.namelist():
            if not name.endswith(".csv"):
                continue
            with zf.open(name) as fh:
                for raw_line in fh:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line or not line[0].isdigit():
                        continue
                    cols = line.split(",")
                    if len(cols) < 11:
                        continue
                    open_ts = _normalize_binance_ts_ms(int(cols[0]))
                    # Snap to exact 1m floor just in case
                    open_ts = (open_ts // MS_PER_1M) * MS_PER_1M
                    rows.append(
                        (
                            open_ts,
                            float(cols[1]),
                            float(cols[2]),
                            float(cols[3]),
                            float(cols[4]),
                            float(cols[5]),
                            float(cols[7]),
                            float(cols[10]),
                        )
                    )
    return rows


def parse_premium_1m_zip(
    raw_zip: bytes,
) -> list[tuple[int, float, float, float, float]]:
    """Parse Binance USDT-M 1m premiumIndexKlines CSV ZIP."""
    rows: list[tuple[int, float, float, float, float]] = []
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        for name in zf.namelist():
            if not name.endswith(".csv"):
                continue
            with zf.open(name) as fh:
                for raw_line in fh:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line or not line[0].isdigit():
                        continue
                    cols = line.split(",")
                    if len(cols) < 5:
                        continue
                    open_ts = (_normalize_binance_ts_ms(int(cols[0])) // MS_PER_1M) * MS_PER_1M
                    rows.append(
                        (
                            open_ts,
                            float(cols[1]),
                            float(cols[2]),
                            float(cols[3]),
                            float(cols[4]),
                        )
                    )
    return rows


def _dedup_and_write_metrics(
    rows: list[tuple[int, float, float, float, float, float, float]],
    out_path: Path,
) -> int:
    if not rows:
        pq.write_table(pa.Table.from_pylist([], schema=METRICS_5M_SCHEMA), out_path)
        return 0
    by_ts: dict[int, tuple[int, float, float, float, float, float, float]] = {}
    for r in rows:
        by_ts[r[0]] = r
    ordered = [by_ts[k] for k in sorted(by_ts)]
    arr_ts = np.array([r[0] for r in ordered], dtype=np.int64)
    table = pa.table(
        {
            "ts_ms": pa.array(arr_ts, type=pa.int64()),
            "sum_open_interest": pa.array([r[1] for r in ordered], type=pa.float64()),
            "sum_open_interest_value": pa.array([r[2] for r in ordered], type=pa.float64()),
            "count_toptrader_long_short_ratio": pa.array([r[3] for r in ordered], type=pa.float64()),
            "sum_toptrader_long_short_ratio": pa.array([r[4] for r in ordered], type=pa.float64()),
            "count_long_short_ratio": pa.array([r[5] for r in ordered], type=pa.float64()),
            "sum_taker_long_short_vol_ratio": pa.array([r[6] for r in ordered], type=pa.float64()),
        },
        schema=METRICS_5M_SCHEMA,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out_path, compression="zstd")
    return table.num_rows


def _dedup_and_write_klines(
    rows: list[tuple[int, float, float, float, float, float, float, float]],
    out_path: Path,
) -> int:
    if not rows:
        pq.write_table(pa.Table.from_pylist([], schema=KLINE_1M_SCHEMA), out_path)
        return 0
    by_ts: dict[int, tuple[int, float, float, float, float, float, float, float]] = {}
    for r in rows:
        by_ts[r[0]] = r
    ordered = [by_ts[k] for k in sorted(by_ts)]
    table = pa.table(
        {
            "open_ts_ms": pa.array([r[0] for r in ordered], type=pa.int64()),
            "open": pa.array([r[1] for r in ordered], type=pa.float64()),
            "high": pa.array([r[2] for r in ordered], type=pa.float64()),
            "low": pa.array([r[3] for r in ordered], type=pa.float64()),
            "close": pa.array([r[4] for r in ordered], type=pa.float64()),
            "base_volume": pa.array([r[5] for r in ordered], type=pa.float64()),
            "quote_volume_usdt": pa.array([r[6] for r in ordered], type=pa.float64()),
            "taker_buy_quote_usdt": pa.array([r[7] for r in ordered], type=pa.float64()),
        },
        schema=KLINE_1M_SCHEMA,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out_path, compression="zstd")
    return table.num_rows


def _dedup_and_write_premium(
    rows: list[tuple[int, float, float, float, float]],
    out_path: Path,
) -> int:
    if not rows:
        pq.write_table(pa.Table.from_pylist([], schema=PREMIUM_1M_SCHEMA), out_path)
        return 0
    by_ts: dict[int, tuple[int, float, float, float, float]] = {}
    for r in rows:
        by_ts[r[0]] = r
    ordered = [by_ts[k] for k in sorted(by_ts)]
    table = pa.table(
        {
            "open_ts_ms": pa.array([r[0] for r in ordered], type=pa.int64()),
            "open": pa.array([r[1] for r in ordered], type=pa.float64()),
            "high": pa.array([r[2] for r in ordered], type=pa.float64()),
            "low": pa.array([r[3] for r in ordered], type=pa.float64()),
            "close": pa.array([r[4] for r in ordered], type=pa.float64()),
        },
        schema=PREMIUM_1M_SCHEMA,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out_path, compression="zstd")
    return table.num_rows


async def download_p3_oiflush_dataset(
    *,
    data_root: Path,
    symbol: str = "BTCUSDT",
    start_date_str: str = "2021-11-01",
    end_date_str: str = "2026-12-25",
    concurrency: int = 48,
    verify_checksums: bool = False,
) -> P3DownloadSummary:
    """Download 5m Futures metrics + 1m Perp, Spot, and Premium klines for Priority 3."""
    start_d = date.fromisoformat(start_date_str)
    end_d = date.fromisoformat(end_date_str)
    all_days = _date_sequence(start_d, end_d)

    # Monthly archives cover all full months strictly before the end_d's month;
    # daily archives fill end_d's month (and any missing monthly archive fallback).
    start_ym = f"{start_d.year:04d}-{start_d.month:02d}"
    prev_month_end = date(end_d.year, end_d.month, 1) - timedelta(days=1)
    end_monthly_ym = f"{prev_month_end.year:04d}-{prev_month_end.month:02d}"
    months = month_sequence(start_ym, end_monthly_ym) if prev_month_end >= start_d else []
    tail_days = [d for d in all_days if d > prev_month_end]

    raw_root = data_root / "raw" / "binance_vision_p3" / symbol
    curated_dir = data_root / "curated" / "p3_oiflush" / symbol
    curated_dir.mkdir(parents=True, exist_ok=True)

    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency + 8, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(limits=limits, http2=False) as client:
        # 1) Daily 5m Futures UM metrics (sum_open_interest in base BTC)
        logger.info("Fetching %d daily 5m metrics ZIPs for %s...", len(all_days), symbol)

        async def _get_metric(d: date) -> tuple[date, bytes | None]:
            ds = d.isoformat()
            url = f"{VISION_BASE}/futures/um/daily/metrics/{symbol}/{symbol}-metrics-{ds}.zip"
            cache = raw_root / "metrics_5m" / f"{symbol}-metrics-{ds}.zip"
            return d, await _fetch_archive_zip(client, sem, url, cache, verify_checksums)

        metric_results = await asyncio.gather(*(_get_metric(d) for d in all_days))
        metric_rows: list[tuple[int, float, float, float, float, float, float]] = []
        missing_metric_days = 0
        for _, blob in metric_results:
            if blob is None:
                missing_metric_days += 1
            else:
                metric_rows.extend(parse_metrics_5m_zip(blob))
        metrics_n = _dedup_and_write_metrics(metric_rows, curated_dir / "metrics_5m.parquet")
        logger.info(
            "Saved %d 5m metrics rows (%d missing days out of %d).",
            metrics_n,
            missing_metric_days,
            len(all_days),
        )

        # Helper to fetch monthly + daily tail 1m archives for a given stream
        async def _fetch_1m_stream(
            subdir: str,
            monthly_prefix: str,
            daily_prefix: str,
        ) -> list[bytes]:
            async def _get_m(ym: str) -> tuple[str, bytes | None]:
                url = f"{VISION_BASE}/{monthly_prefix}/{symbol}/1m/{symbol}-1m-{ym}.zip"
                cache = raw_root / subdir / f"{symbol}-1m-{ym}.zip"
                return ym, await _fetch_archive_zip(client, sem, url, cache, verify_checksums)

            async def _get_d(d: date) -> bytes | None:
                ds = d.isoformat()
                url = f"{VISION_BASE}/{daily_prefix}/{symbol}/1m/{symbol}-1m-{ds}.zip"
                cache = raw_root / subdir / f"{symbol}-1m-{ds}.zip"
                return await _fetch_archive_zip(client, sem, url, cache, verify_checksums)

            m_res = await asyncio.gather(*(_get_m(ym) for ym in months))
            blobs: list[bytes] = []
            fallback_days: list[date] = list(tail_days)
            for ym, blob in m_res:
                if blob is not None:
                    blobs.append(blob)
                else:
                    # Fallback to daily zips for any month whose monthly zip isn't published yet
                    y_i, m_i = map(int, ym.split("-"))
                    fallback_days.extend([d for d in all_days if d.year == y_i and d.month == m_i])
            if fallback_days:
                d_res = await asyncio.gather(*(_get_d(d) for d in sorted(set(fallback_days))))
                blobs.extend([b for b in d_res if b is not None])
            return blobs

        # 2) 1m Perp klines, 1m Spot klines, 1m Premium klines
        logger.info("Fetching 1m Perp, Spot, and Premium klines (%d months + %d tail days)...", len(months), len(tail_days))
        perp_blobs, spot_blobs, prem_blobs = await asyncio.gather(
            _fetch_1m_stream("perp_1m", "futures/um/monthly/klines", "futures/um/daily/klines"),
            _fetch_1m_stream("spot_1m", "spot/monthly/klines", "spot/daily/klines"),
            _fetch_1m_stream("premium_1m", "futures/um/monthly/premiumIndexKlines", "futures/um/daily/premiumIndexKlines"),
        )

        perp_rows: list[tuple[int, float, float, float, float, float, float, float]] = []
        for b in perp_blobs:
            perp_rows.extend(parse_kline_1m_zip(b))
        perp_n = _dedup_and_write_klines(perp_rows, curated_dir / "perp_1m.parquet")

        spot_rows: list[tuple[int, float, float, float, float, float, float, float]] = []
        for b in spot_blobs:
            spot_rows.extend(parse_kline_1m_zip(b))
        spot_n = _dedup_and_write_klines(spot_rows, curated_dir / "spot_1m.parquet")

        prem_rows: list[tuple[int, float, float, float, float]] = []
        for b in prem_blobs:
            prem_rows.extend(parse_premium_1m_zip(b))
        prem_n = _dedup_and_write_premium(prem_rows, curated_dir / "premium_1m.parquet")

    logger.info(
        "P3 download complete: metrics_5m=%d, perp_1m=%d, spot_1m=%d, premium_1m=%d -> %s",
        metrics_n,
        perp_n,
        spot_n,
        prem_n,
        curated_dir,
    )
    return P3DownloadSummary(
        symbol=symbol,
        start_date=start_date_str,
        end_date=end_date_str,
        metrics_5m_rows=metrics_n,
        metrics_missing_days=missing_metric_days,
        perp_1m_rows=perp_n,
        spot_1m_rows=spot_n,
        premium_1m_rows=prem_n,
        output_dir=curated_dir,
    )
