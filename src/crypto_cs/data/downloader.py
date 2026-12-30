"""Reproducible zero-API-key Binance USDT-M Public Data downloader (S3 archives + FAPI tail)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import time
import zipfile
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from crypto_cs.data.discovery import (
    ARCHIVE_BASE_URL,
    EXCLUDED_SYMBOLS,
    FAPI_BASE_URL,
    KNOWN_MIGRATION_HINTS,
    MANDATORY_HISTORICAL_DELISTED,
    discover_historical_candidate_universe,
)
from crypto_cs.data.schemas import (
    EXCHANGE_FILTER_SCHEMA,
    FUNDING_RATE_SCHEMA,
    KLINE_SCHEMA,
    MARK_KLINE_SCHEMA,
    MS_PER_4H,
    MS_PER_DAY,
    PREMIUM_KLINE_SCHEMA,
    UNIVERSE_COVERAGE_SCHEMA,
    snap_funding_timestamps_ms,
    validate_kline_table,
    validate_premium_kline_table,
)

logger = logging.getLogger(__name__)


def month_sequence(start_ym: str, end_ym: str) -> list[str]:
    """Generate inclusive YYYY-MM strings from `start_ym` to `end_ym`."""
    sy, sm = map(int, start_ym.split("-"))
    ey, em = map(int, end_ym.split("-"))
    out: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            m = 1
            y += 1
    return out


class RateLimiter:
    """Async token-bucket limiter for Binance FAPI REST fallback (stay well under 2400 weight/min)."""

    def __init__(self, max_weight_per_min: int = 500) -> None:
        self._capacity = float(max_weight_per_min)
        self._tokens = float(max_weight_per_min)
        self._refill_per_sec = max_weight_per_min / 60.0
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, weight: int = 1) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self._last_refill
                self._tokens = min(self._capacity, self._tokens + elapsed * self._refill_per_sec)
                self._last_refill = now
                if self._tokens >= weight:
                    self._tokens -= weight
                    return
                wait_sec = (weight - self._tokens) / self._refill_per_sec
                await asyncio.sleep(max(0.05, wait_sec))


def _verify_checksum_text(zip_bytes: bytes, checksum_text: str) -> bool:
    expected = checksum_text.strip().split()[0].lower()
    actual = hashlib.sha256(zip_bytes).hexdigest().lower()
    return actual == expected


async def _fetch_archive_zip(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    url: str,
    cache_path: Path | None = None,
    verify_checksum: bool = True,
) -> bytes | None:
    """Fetch a data.binance.vision ZIP with optional disk caching and SHA-256 .CHECKSUM check."""
    if cache_path is not None and cache_path.exists():
        raw = cache_path.read_bytes()
        if raw == b"__404__":
            return None
        return raw

    async with sem:
        for attempt in range(4):
            try:
                resp = await client.get(url, timeout=30.0)
                if resp.status_code == 404:
                    if cache_path is not None:
                        cache_path.parent.mkdir(parents=True, exist_ok=True)
                        cache_path.write_bytes(b"__404__")
                    return None
                if resp.status_code == 200:
                    content = resp.content
                    if verify_checksum:
                        cs_resp = await client.get(f"{url}.CHECKSUM", timeout=15.0)
                        if cs_resp.status_code == 200 and not _verify_checksum_text(content, cs_resp.text):
                            logger.warning("Checksum mismatch on %s (attempt %d)", url, attempt + 1)
                            await asyncio.sleep(0.5 * (attempt + 1))
                            continue
                    if cache_path is not None:
                        cache_path.parent.mkdir(parents=True, exist_ok=True)
                        cache_path.write_bytes(content)
                    return content
                await asyncio.sleep(0.75 * (attempt + 1))
            except httpx.HTTPError:
                await asyncio.sleep(0.75 * (attempt + 1))
    logger.warning("Exhausted retries for archive %s", url)
    return None


def _parse_kline_zip(raw_zip: bytes) -> list[tuple[int, float, float, float, float, float, float, int, float]]:
    rows: list[tuple[int, float, float, float, float, float, float, int, float]] = []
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
                    rows.append(
                        (
                            int(cols[0]),  # open_time ms
                            float(cols[1]),  # open
                            float(cols[2]),  # high
                            float(cols[3]),  # low
                            float(cols[4]),  # close
                            float(cols[5]),  # base_volume
                            float(cols[7]),  # quote_volume_usdt
                            int(cols[8]),  # trade_count
                            float(cols[10]),  # taker_buy_quote_usdt
                        )
                    )
    return rows


def _parse_mark_kline_zip(raw_zip: bytes) -> list[tuple[int, float, float, float, float]]:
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
                    rows.append(
                        (
                            int(cols[0]),
                            float(cols[1]),
                            float(cols[2]),
                            float(cols[3]),
                            float(cols[4]),
                        )
                    )
    return rows


def _parse_funding_zip(raw_zip: bytes) -> list[tuple[int, int, float]]:
    """Parse Binance monthly fundingRate CSV (handles both 3-col with/without header)."""
    rows: list[tuple[int, int, float]] = []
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
                    if len(cols) >= 3:
                        raw_ts = int(cols[0])
                        interval_h = int(cols[1]) if cols[1] else 8
                        rate = float(cols[2])
                        rows.append((raw_ts, interval_h, rate))
                    elif len(cols) == 2:
                        rows.append((int(cols[0]), 8, float(cols[1])))
    return rows


async def _fapi_get_json(
    client: httpx.AsyncClient,
    limiter: RateLimiter,
    endpoint: str,
    params: dict[str, str | int],
    weight: int = 5,
) -> list | dict | None:
    url = f"{FAPI_BASE_URL}{endpoint}"
    for attempt in range(5):
        await limiter.acquire(weight)
        try:
            resp = await client.get(url, params=params, timeout=25.0)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in (429, 418):
                retry_after = float(resp.headers.get("Retry-After", 5 * (attempt + 1)))
                logger.warning("FAPI rate limit %d on %s; sleeping %.1fs", resp.status_code, endpoint, retry_after)
                await asyncio.sleep(retry_after)
                continue
            if resp.status_code == 400:
                # Delisted symbol queried on live FAPI returns 400 Invalid symbol
                return None
            await asyncio.sleep(1.0 * (attempt + 1))
        except httpx.HTTPError:
            await asyncio.sleep(1.0 * (attempt + 1))
    return None


async def fetch_fapi_exchange_filters(
    client: httpx.AsyncClient,
    limiter: RateLimiter,
) -> pa.Table:
    """Download live /fapi/v1/exchangeInfo filters (lot stepSize, minNotional, status)."""
    payload = await _fapi_get_json(client, limiter, "/fapi/v1/exchangeInfo", {}, weight=10)
    syms: list[str] = []
    ticks: list[float] = []
    steps: list[float] = []
    min_nots: list[float] = []
    mmrs: list[float] = []
    statuses: list[str] = []

    if isinstance(payload, dict):
        for s_info in payload.get("symbols", []):
            sym = s_info.get("symbol", "")
            if not sym.endswith("USDT"):
                continue
            tick = 0.0
            step = 0.0
            min_not = 5.0
            for f in s_info.get("filters", []):
                ft = f.get("filterType")
                if ft == "PRICE_FILTER":
                    tick = float(f.get("tickSize", 0.0))
                elif ft == "LOT_SIZE":
                    step = float(f.get("stepSize", 0.0))
                elif ft == "MIN_NOTIONAL":
                    min_not = float(f.get("notional", 5.0))
            mmr = float(s_info.get("maintMarginPercent", 2.5)) / 100.0
            syms.append(sym)
            ticks.append(tick)
            steps.append(step)
            min_nots.append(min_not)
            mmrs.append(mmr)
            statuses.append(str(s_info.get("status", "UNKNOWN")))

    return pa.table(
        {
            "symbol": pa.array(syms, type=pa.string()),
            "price_tick_size": pa.array(ticks, type=pa.float64()),
            "qty_step_size": pa.array(steps, type=pa.float64()),
            "exchange_min_notional_usd": pa.array(min_nots, type=pa.float64()),
            "tier1_maint_margin_rate": pa.array(mmrs, type=pa.float64()),
            "contract_status": pa.array(statuses, type=pa.string()),
        },
        schema=EXCHANGE_FILTER_SCHEMA,
    )


async def _fetch_fapi_tail_klines(
    client: httpx.AsyncClient,
    limiter: RateLimiter,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    *,
    mark_price: bool = False,
) -> list[list]:
    endpoint = "/fapi/v1/markPriceKlines" if mark_price else "/fapi/v1/klines"
    bar_ms = MS_PER_4H if interval == "4h" else MS_PER_DAY
    out: list[list] = []
    cursor = start_ms
    while cursor < end_ms:
        data = await _fapi_get_json(
            client,
            limiter,
            endpoint,
            {"symbol": symbol, "interval": interval, "startTime": cursor, "endTime": end_ms, "limit": 1000},
            weight=5,
        )
        if not isinstance(data, list) or not data:
            break
        out.extend(data)
        last_open = int(data[-1][0])
        if last_open + bar_ms <= cursor:
            break
        cursor = last_open + bar_ms
        if len(data) < 1000:
            break
    return out


async def _fetch_fapi_tail_funding(
    client: httpx.AsyncClient,
    limiter: RateLimiter,
    symbol: str,
    start_ms: int,
    end_ms: int,
) -> list[tuple[int, int, float]]:
    out: list[tuple[int, int, float]] = []
    cursor = start_ms
    while cursor < end_ms:
        data = await _fapi_get_json(
            client,
            limiter,
            "/fapi/v1/fundingRate",
            {"symbol": symbol, "startTime": cursor, "endTime": end_ms, "limit": 1000},
            weight=1,
        )
        if not isinstance(data, list) or not data:
            break
        prev_ts: int | None = None
        for row in data:
            ts = int(row["fundingTime"])
            rate = float(row["fundingRate"])
            interval_h = 8
            if prev_ts is not None and ts > prev_ts:
                diff_h = round((ts - prev_ts) / 3_600_000)
                if diff_h in (1, 2, 4, 8):
                    interval_h = int(diff_h)
            prev_ts = ts
            out.append((ts, interval_h, rate))
        last_ts = int(data[-1]["fundingTime"])
        if last_ts + 1 <= cursor:
            break
        cursor = last_ts + 1
        if len(data) < 1000:
            break
    return out


def _build_kline_table(
    rows_by_sym: dict[str, dict[int, tuple[float, float, float, float, float, float, int, float]]],
    bar_duration_ms: int,
) -> pa.Table:
    syms: list[str] = []
    open_ms: list[int] = []
    dec_ms: list[int] = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    bvols: list[float] = []
    qvols: list[float] = []
    tcnts: list[int] = []
    tbqs: list[float] = []

    for sym in sorted(rows_by_sym):
        per_ts = rows_by_sym[sym]
        for ts in sorted(per_ts):
            o, h, low_p, c, bv, qv, tc, tbq = per_ts[ts]
            if o <= 0 or h <= 0 or low_p <= 0 or c <= 0:
                continue
            # Guard rare raw exchange glitch where high < max(open, close)
            h_fix = max(h, o, c)
            l_fix = min(low_p, o, c)
            syms.append(sym)
            open_ms.append(ts)
            dec_ms.append(ts + bar_duration_ms)
            opens.append(o)
            highs.append(h_fix)
            lows.append(l_fix)
            closes.append(c)
            bvols.append(max(0.0, bv))
            qvols.append(max(0.0, qv))
            tcnts.append(max(0, tc))
            tbqs.append(max(0.0, tbq))

    tbl = pa.table(
        {
            "symbol": pa.array(syms, type=pa.string()),
            "open_ts": pa.array(open_ms, type=pa.timestamp("ms", tz="UTC")),
            "decision_ts": pa.array(dec_ms, type=pa.timestamp("ms", tz="UTC")),
            "open": pa.array(opens, type=pa.float64()),
            "high": pa.array(highs, type=pa.float64()),
            "low": pa.array(lows, type=pa.float64()),
            "close": pa.array(closes, type=pa.float64()),
            "base_volume": pa.array(bvols, type=pa.float64()),
            "quote_volume_usdt": pa.array(qvols, type=pa.float64()),
            "trade_count": pa.array(tcnts, type=pa.int64()),
            "taker_buy_quote_usdt": pa.array(tbqs, type=pa.float64()),
        },
        schema=KLINE_SCHEMA,
    )
    validate_kline_table(tbl, bar_duration_ms)
    return tbl


def _build_mark_table(
    rows_by_sym: dict[str, dict[int, tuple[float, float, float, float]]],
    bar_duration_ms: int = MS_PER_4H,
) -> pa.Table:
    syms: list[str] = []
    open_ms: list[int] = []
    dec_ms: list[int] = []
    mo: list[float] = []
    mh: list[float] = []
    ml: list[float] = []
    mc: list[float] = []

    for sym in sorted(rows_by_sym):
        per_ts = rows_by_sym[sym]
        for ts in sorted(per_ts):
            o, h, low_p, c = per_ts[ts]
            if o <= 0 or h <= 0 or low_p <= 0 or c <= 0:
                continue
            syms.append(sym)
            open_ms.append(ts)
            dec_ms.append(ts + bar_duration_ms)
            mo.append(o)
            mh.append(max(h, o, c))
            ml.append(min(low_p, o, c))
            mc.append(c)

    return pa.table(
        {
            "symbol": pa.array(syms, type=pa.string()),
            "open_ts": pa.array(open_ms, type=pa.timestamp("ms", tz="UTC")),
            "decision_ts": pa.array(dec_ms, type=pa.timestamp("ms", tz="UTC")),
            "mark_open": pa.array(mo, type=pa.float64()),
            "mark_high": pa.array(mh, type=pa.float64()),
            "mark_low": pa.array(ml, type=pa.float64()),
            "mark_close": pa.array(mc, type=pa.float64()),
        },
        schema=MARK_KLINE_SCHEMA,
    )


def _build_funding_table(
    rows_by_sym: dict[str, list[tuple[int, int, float]]],
) -> pa.Table:
    syms: list[str] = []
    snapped_ts: list[int] = []
    raw_ts_list: list[int] = []
    intervals: list[int] = []
    rates: list[float] = []

    for sym in sorted(rows_by_sym):
        raw_rows = rows_by_sym[sym]
        if not raw_rows:
            continue
        raw_arr = np.fromiter((r[0] for r in raw_rows), dtype=np.int64, count=len(raw_rows))
        snapped_arr = snap_funding_timestamps_ms(
            raw_arr,
            tolerance_ms=30_000,
            max_warn_tolerance_ms=300_000,
        )
        dedup: dict[int, tuple[int, int, float]] = {}
        for i, (r_ts, int_h, rate) in enumerate(raw_rows):
            dedup[int(snapped_arr[i])] = (r_ts, int_h, rate)
        for s_ts in sorted(dedup):
            r_ts, int_h, rate = dedup[s_ts]
            syms.append(sym)
            snapped_ts.append(s_ts)
            raw_ts_list.append(r_ts)
            intervals.append(int_h)
            rates.append(rate)

    return pa.table(
        {
            "symbol": pa.array(syms, type=pa.string()),
            "funding_ts": pa.array(snapped_ts, type=pa.timestamp("ms", tz="UTC")),
            "raw_calc_time_ms": pa.array(raw_ts_list, type=pa.int64()),
            "funding_interval_hours": pa.array(intervals, type=pa.int16()),
            "funding_rate": pa.array(rates, type=pa.float64()),
        },
        schema=FUNDING_RATE_SCHEMA,
    )


def _compute_universe_coverage(
    klines_4h: pa.Table,
    active_exchange_symbols: set[str],
    dataset_end_ms: int,
) -> pa.Table:
    """Compute per-symbol coverage, missing bars, delisting flags, and IS Top-30 days."""
    syms_arr = klines_4h["symbol"].to_pylist()
    open_ms = klines_4h["open_ts"].cast(pa.int64()).to_numpy()
    dec_ms = klines_4h["decision_ts"].cast(pa.int64()).to_numpy()
    qvol = klines_4h["quote_volume_usdt"].to_numpy()
    tcnt = klines_4h["trade_count"].to_numpy()

    by_sym: dict[str, list[int]] = {}
    for idx, s in enumerate(syms_arr):
        by_sym.setdefault(s, []).append(idx)

    # Compute daily 30d rolling volume rank strictly within IS (2022-01-01 .. 2024-12-31)
    is_start_ms = int(datetime(2022, 1, 1, tzinfo=UTC).timestamp() * 1000)
    is_end_ms = int(datetime(2025, 1, 1, tzinfo=UTC).timestamp() * 1000)

    sym_list = sorted(by_sym)
    min_open = int(open_ms.min())
    max_open = int(open_ms.max())
    n_days = (max_open - min_open) // MS_PER_DAY + 1
    daily_vol = np.zeros((n_days, len(sym_list)), dtype=np.float64)
    for s_i, sym in enumerate(sym_list):
        idxs = np.array(by_sym[sym], dtype=np.int64)
        valid = tcnt[idxs] > 0
        d_idxs = (open_ms[idxs[valid]] - min_open) // MS_PER_DAY
        np.add.at(daily_vol[:, s_i], d_idxs, qvol[idxs[valid]])

    # Rolling 30-day sum
    csum = np.zeros((n_days + 1, len(sym_list)), dtype=np.float64)
    csum[1:] = np.cumsum(daily_vol, axis=0)
    peak_30d = np.zeros(len(sym_list), dtype=np.float64)
    min_rank = np.full(len(sym_list), 999, dtype=np.int32)
    days_top30_is = np.zeros(len(sym_list), dtype=np.int32)

    for d in range(29, n_days):
        day_end_ms = min_open + (d + 1) * MS_PER_DAY
        vol30 = csum[d + 1] - csum[d - 29]
        peak_30d = np.maximum(peak_30d, vol30)
        order = np.argsort(-vol30)
        ranks = np.empty_like(order)
        ranks[order] = np.arange(1, len(sym_list) + 1)
        pos_mask = vol30 > 0
        min_rank = np.where(pos_mask, np.minimum(min_rank, ranks), min_rank)
        if is_start_ms <= day_end_ms <= is_end_ms:
            days_top30_is += ((ranks <= 30) & pos_mask).astype(np.int32)

    first_ts_out: list[int] = []
    last_ts_out: list[int] = []
    delisted_out: list[bool] = []
    hints_out: list[str] = []
    exp_bars_out: list[int] = []
    obs_bars_out: list[int] = []
    miss_bars_out: list[int] = []

    delist_cutoff_ms = dataset_end_ms - 3 * MS_PER_DAY

    for sym in sym_list:
        idxs = np.array(by_sym[sym], dtype=np.int64)
        active_idxs = idxs[tcnt[idxs] > 0]
        use_idxs = active_idxs if active_idxs.size > 0 else idxs
        f_open = int(open_ms[use_idxs].min())
        l_dec = int(dec_ms[use_idxs].max())
        expected = int((l_dec - f_open) // MS_PER_4H)
        observed = int(use_idxs.size)
        missing = max(0, expected - observed)
        is_delisted = (l_dec < delist_cutoff_ms) or (
            bool(active_exchange_symbols) and sym not in active_exchange_symbols
        )
        first_ts_out.append(f_open)
        last_ts_out.append(l_dec)
        delisted_out.append(is_delisted)
        hints_out.append(KNOWN_MIGRATION_HINTS.get(sym, ""))
        exp_bars_out.append(expected)
        obs_bars_out.append(observed)
        miss_bars_out.append(missing)

    return pa.table(
        {
            "symbol": pa.array(sym_list, type=pa.string()),
            "first_open_ts": pa.array(first_ts_out, type=pa.timestamp("ms", tz="UTC")),
            "last_decision_ts": pa.array(last_ts_out, type=pa.timestamp("ms", tz="UTC")),
            "is_delisted_or_migrated": pa.array(delisted_out, type=pa.bool_()),
            "successor_hint": pa.array(hints_out, type=pa.string()),
            "expected_4h_bars": pa.array(exp_bars_out, type=pa.int64()),
            "observed_4h_bars": pa.array(obs_bars_out, type=pa.int64()),
            "missing_4h_bars": pa.array(miss_bars_out, type=pa.int64()),
            "peak_30d_quote_vol_usdt": pa.array(peak_30d, type=pa.float64()),
            "min_30d_vol_rank": pa.array(min_rank, type=pa.int32()),
            "days_in_top30_is": pa.array(days_top30_is, type=pa.int32()),
        },
        schema=UNIVERSE_COVERAGE_SCHEMA,
    )


def _build_premium_table(
    rows_by_sym: dict[str, dict[int, tuple[float, float, float, float]]],
    bar_duration_ms: int = MS_PER_4H,
) -> pa.Table:
    syms: list[str] = []
    open_ms: list[int] = []
    dec_ms: list[int] = []
    po: list[float] = []
    ph: list[float] = []
    pl: list[float] = []
    pc_list: list[float] = []

    for sym in sorted(rows_by_sym):
        per_ts = rows_by_sym[sym]
        for ts in sorted(per_ts):
            o, h, low_p, c = per_ts[ts]
            if not (np.isfinite(o) and np.isfinite(h) and np.isfinite(low_p) and np.isfinite(c)):
                continue
            syms.append(sym)
            open_ms.append(ts)
            dec_ms.append(ts + bar_duration_ms)
            po.append(o)
            ph.append(max(h, o, c))
            pl.append(min(low_p, o, c))
            pc_list.append(c)

    tbl = pa.table(
        {
            "symbol": pa.array(syms, type=pa.string()),
            "open_ts": pa.array(open_ms, type=pa.timestamp("ms", tz="UTC")),
            "decision_ts": pa.array(dec_ms, type=pa.timestamp("ms", tz="UTC")),
            "premium_open": pa.array(po, type=pa.float64()),
            "premium_high": pa.array(ph, type=pa.float64()),
            "premium_low": pa.array(pl, type=pa.float64()),
            "premium_close": pa.array(pc_list, type=pa.float64()),
        },
        schema=PREMIUM_KLINE_SCHEMA,
    )
    validate_premium_kline_table(tbl, bar_duration_ms)
    return tbl


@dataclass(slots=True)
class PremiumDownloadSummary:
    symbols_count: int
    premium_4h_rows: int
    patched_symbol_days: int
    tail_cutoff_utc: str


async def download_premium_index_dataset(
    data_root: Path,
    *,
    start_ym: str = "2020-11",
    concurrency: int = 32,
    verify_checksums: bool = False,
) -> PremiumDownloadSummary:
    """Incrementally download signed 4h perpetual-spot premiumIndexKlines for the frozen universe."""
    raw_dir = data_root / "raw_zips"
    curated_dir = data_root / "curated"
    meta_dir = data_root / "metadata"
    manifest_path = meta_dir / "discovered_symbols.json"
    if not manifest_path.exists():
        raise FileNotFoundError(
            f"Symbol manifest missing at {manifest_path}. Run `crypto-cs download` first."
        )
    symbols: list[str] = json.loads(manifest_path.read_text(encoding="utf-8"))

    now_utc = datetime.now(UTC)
    hard_cap = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    effective_end_utc = min(now_utc, hard_cap)
    first_of_cur_month = date(effective_end_utc.year, effective_end_utc.month, 1)
    prev_month_end = first_of_cur_month - timedelta(days=1)
    last_monthly_ym = f"{prev_month_end.year:04d}-{prev_month_end.month:02d}"
    monthly_list = month_sequence(start_ym, last_monthly_ym)

    # Active daily tail dates for current in-progress month (up to yesterday UTC)
    tail_days: list[str] = []
    cur_d = first_of_cur_month
    last_closed_day = effective_end_utc.date() - timedelta(days=1)
    while cur_d <= last_closed_day:
        tail_days.append(cur_d.strftime("%Y-%m-%d"))
        cur_d += timedelta(days=1)

    prem_map: dict[str, dict[int, tuple[float, float, float, float]]] = {s: {} for s in symbols}
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency + 8, max_keepalive_connections=concurrency)

    async with httpx.AsyncClient(http2=False, limits=limits, follow_redirects=True) as client:
        logger.info(
            "Downloading monthly 4h premiumIndexKlines (%s .. %s) for %d symbols...",
            monthly_list[0],
            monthly_list[-1],
            len(symbols),
        )

        async def _pull_month(sym: str, ym: str) -> None:
            z_raw = await _fetch_archive_zip(
                client,
                sem,
                f"{ARCHIVE_BASE_URL}/monthly/premiumIndexKlines/{sym}/4h/{sym}-4h-{ym}.zip",
                raw_dir / "premium_4h" / sym / f"{sym}-4h-{ym}.zip",
                verify_checksum=verify_checksums,
            )
            if z_raw is not None:
                for ts, o, h, l_p, c in _parse_mark_kline_zip(z_raw):
                    prem_map[sym][ts] = (o, h, l_p, c)

        await asyncio.gather(*[_pull_month(sym, ym) for sym in symbols for ym in monthly_list])

        # Detect interior gaps (e.g., 2022-02-26..28 & 2022-04-01..02) + current-month daily tail
        patch_pairs: set[tuple[str, str]] = set()
        for sym in symbols:
            ts_sorted = sorted(prem_map[sym].keys())
            if not ts_sorted:
                continue
            for idx_t in range(len(ts_sorted) - 1):
                gap_bars = (ts_sorted[idx_t + 1] - ts_sorted[idx_t]) // MS_PER_4H - 1
                if 1 <= gap_bars <= 60:
                    cur_ms = ts_sorted[idx_t] + MS_PER_4H
                    while cur_ms < ts_sorted[idx_t + 1]:
                        patch_pairs.add(
                            (sym, datetime.fromtimestamp(cur_ms / 1000, tz=UTC).strftime("%Y-%m-%d"))
                        )
                        cur_ms += MS_PER_4H
            # Only fetch current-month tail if symbol was active in last monthly archive
            last_dt = datetime.fromtimestamp(ts_sorted[-1] / 1000, tz=UTC).date()
            if last_dt >= prev_month_end - timedelta(days=5):
                for ymd in tail_days:
                    patch_pairs.add((sym, ymd))

        sorted_patches = sorted(patch_pairs)
        if sorted_patches:
            logger.info("Downloading %d daily 4h premiumIndexKlines patches/tail files...", len(sorted_patches))

            async def _pull_day(sym: str, ymd: str) -> None:
                z_raw = await _fetch_archive_zip(
                    client,
                    sem,
                    f"{ARCHIVE_BASE_URL}/daily/premiumIndexKlines/{sym}/4h/{sym}-4h-{ymd}.zip",
                    raw_dir / "daily_premium_4h" / sym / f"{sym}-4h-{ymd}.zip",
                    verify_checksum=verify_checksums,
                )
                if z_raw is not None:
                    for ts, o, h, l_p, c in _parse_mark_kline_zip(z_raw):
                        prem_map[sym][ts] = (o, h, l_p, c)

            await asyncio.gather(*[_pull_day(sym, ymd) for sym, ymd in sorted_patches])

    tbl_prem = _build_premium_table(prem_map, MS_PER_4H)
    pq.write_table(tbl_prem, curated_dir / "premium_klines_4h.parquet", compression="zstd")
    return PremiumDownloadSummary(
        symbols_count=len(set(tbl_prem["symbol"].to_pylist())),
        premium_4h_rows=tbl_prem.num_rows,
        patched_symbol_days=len(sorted_patches),
        tail_cutoff_utc=effective_end_utc.isoformat(),
    )


@dataclass(slots=True)
class DownloadSummary:
    symbols_count: int
    klines_4h_rows: int
    klines_1d_rows: int
    mark_4h_rows: int
    funding_rows: int
    delisted_symbols: list[str]
    tail_cutoff_utc: str


async def download_binance_public_dataset(
    data_root: Path,
    *,
    start_ym: str = "2020-11",
    target_min_symbols: int = 70,
    target_max_symbols: int = 95,
    concurrency: int = 24,
    verify_checksums: bool = False,
    symbols_override: list[str] | None = None,
    refresh_discovery: bool = False,
) -> DownloadSummary:
    """Download start_ym (default 2020-11) -> latest closed UTC bar (up to 2026-12-31) for USDT-M perpetuals.

    Uses data.binance.vision monthly archives for all completed months and FAPI REST backfill
    for the current in-progress month (e.g., 2026-12). Zero API keys required.
    """
    raw_dir = data_root / "raw_zips"
    curated_dir = data_root / "curated"
    meta_dir = data_root / "metadata"
    for d in (raw_dir, curated_dir, meta_dir):
        d.mkdir(parents=True, exist_ok=True)

    now_utc = datetime.now(UTC)
    # Clamp ceiling to 2027-01-01T00:00:00Z (covers 2022-01-01 -> 2026-12-31 UTC)
    hard_cap = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    effective_end_utc = min(now_utc, hard_cap)
    # Latest completed monthly archive is previous calendar month
    first_of_cur_month = date(effective_end_utc.year, effective_end_utc.month, 1)
    prev_month_end = first_of_cur_month - timedelta(days=1)
    last_monthly_ym = f"{prev_month_end.year:04d}-{prev_month_end.month:02d}"
    monthly_list = month_sequence(start_ym, last_monthly_ym)

    tail_start_dt = datetime(first_of_cur_month.year, first_of_cur_month.month, 1, tzinfo=UTC)
    tail_start_ms = int(tail_start_dt.timestamp() * 1000)
    # Floor tail_end_ms to last fully completed 4h bar
    raw_end_ms = int(effective_end_utc.timestamp() * 1000)
    tail_end_ms = (raw_end_ms // MS_PER_4H) * MS_PER_4H

    limiter = RateLimiter(max_weight_per_min=500)
    limits = httpx.Limits(max_connections=concurrency + 8, max_keepalive_connections=concurrency)

    async with httpx.AsyncClient(http2=False, limits=limits, follow_redirects=True) as client:
        # 1. Fetch exchange filters (live contract metadata)
        filters_tbl = await fetch_fapi_exchange_filters(client, limiter)
        pq.write_table(filters_tbl, meta_dir / "exchange_filters.parquet", compression="zstd")
        active_exchange_syms = {
            s
            for s, st in zip(
                filters_tbl["symbol"].to_pylist(),
                filters_tbl["contract_status"].to_pylist(),
                strict=True,
            )
            if st == "TRADING"
        }

        # 2. Discover anti-survivorship symbol pool
        if symbols_override is not None:
            symbols = sorted(set(symbols_override))
        else:
            cache_manifest = meta_dir / "discovered_symbols.json"
            existing_syms: set[str] = set()
            if cache_manifest.exists():
                existing_syms = set(json.loads(cache_manifest.read_text(encoding="utf-8")))

            if existing_syms and not refresh_discovery:
                symbols = sorted(
                    (existing_syms - set(EXCLUDED_SYMBOLS)) | set(MANDATORY_HISTORICAL_DELISTED)
                )
                cache_manifest.write_text(json.dumps(symbols, indent=2) + "\n", encoding="utf-8")
                logger.info("Loaded %d curated historical symbols from %s", len(symbols), cache_manifest)
            else:
                discovered = await discover_historical_candidate_universe(
                    client,
                    target_min_symbols=target_min_symbols,
                    target_max_symbols=target_max_symbols,
                    concurrency=concurrency,
                )
                merged = existing_syms | {d.symbol for d in discovered} | set(MANDATORY_HISTORICAL_DELISTED)
                symbols = sorted(merged - set(EXCLUDED_SYMBOLS))
                cache_manifest.write_text(json.dumps(symbols, indent=2) + "\n", encoding="utf-8")
                logger.info(
                    "Refreshed historical symbol manifest: %d total symbols (%d existing, %d newly added).",
                    len(symbols),
                    len(existing_syms),
                    len(set(symbols) - existing_syms),
                )

        sem = asyncio.Semaphore(concurrency)
        k4h_map: dict[str, dict[int, tuple[float, float, float, float, float, float, int, float]]] = {
            s: {} for s in symbols
        }
        k1d_map: dict[str, dict[int, tuple[float, float, float, float, float, float, int, float]]] = {
            s: {} for s in symbols
        }
        m4h_map: dict[str, dict[int, tuple[float, float, float, float]]] = {s: {} for s in symbols}
        fund_map: dict[str, list[tuple[int, int, float]]] = {s: [] for s in symbols}

        # 3. Bulk download monthly ZIPs from data.binance.vision
        logger.info(
            "Downloading monthly archives (%s .. %s) for %d symbols...",
            monthly_list[0],
            monthly_list[-1],
            len(symbols),
        )

        async def _pull_symbol_month(sym: str, ym: str) -> None:
            # 4h klines
            z_4h = await _fetch_archive_zip(
                client,
                sem,
                f"{ARCHIVE_BASE_URL}/monthly/klines/{sym}/4h/{sym}-4h-{ym}.zip",
                raw_dir / "klines_4h" / sym / f"{sym}-4h-{ym}.zip",
                verify_checksum=verify_checksums,
            )
            if z_4h is None:
                # If 4h kline doesn't exist for this symbol-month (pre-listing or post-delisting), skip sibling assets
                return
            for ts, o, h, l_p, c, bv, qv, tc, tbq in _parse_kline_zip(z_4h):
                k4h_map[sym][ts] = (o, h, l_p, c, bv, qv, tc, tbq)

            # 1d klines, 4h markPriceKlines, fundingRate in parallel for active month
            z_1d, z_m4h, z_fund = await asyncio.gather(
                _fetch_archive_zip(
                    client,
                    sem,
                    f"{ARCHIVE_BASE_URL}/monthly/klines/{sym}/1d/{sym}-1d-{ym}.zip",
                    raw_dir / "klines_1d" / sym / f"{sym}-1d-{ym}.zip",
                    verify_checksum=verify_checksums,
                ),
                _fetch_archive_zip(
                    client,
                    sem,
                    f"{ARCHIVE_BASE_URL}/monthly/markPriceKlines/{sym}/4h/{sym}-4h-{ym}.zip",
                    raw_dir / "mark_4h" / sym / f"{sym}-4h-{ym}.zip",
                    verify_checksum=verify_checksums,
                ),
                _fetch_archive_zip(
                    client,
                    sem,
                    f"{ARCHIVE_BASE_URL}/monthly/fundingRate/{sym}/{sym}-fundingRate-{ym}.zip",
                    raw_dir / "funding" / sym / f"{sym}-fundingRate-{ym}.zip",
                    verify_checksum=verify_checksums,
                ),
            )
            if z_1d is not None:
                for ts, o, h, l_p, c, bv, qv, tc, tbq in _parse_kline_zip(z_1d):
                    k1d_map[sym][ts] = (o, h, l_p, c, bv, qv, tc, tbq)
            if z_m4h is not None:
                for ts, o, h, l_p, c in _parse_mark_kline_zip(z_m4h):
                    m4h_map[sym][ts] = (o, h, l_p, c)
            if z_fund is not None:
                fund_map[sym].extend(_parse_funding_zip(z_fund))

        await asyncio.gather(*[_pull_symbol_month(sym, ym) for sym in symbols for ym in monthly_list])

        # 3b. Automatically patch interior monthly-archive gaps (e.g., Binance 2022-02-26..28 & 2022-04-01..02)
        # using data.binance.vision daily ZIP archives
        missing_sym_days: list[tuple[str, str]] = []
        for sym in symbols:
            ts_sorted = sorted(k4h_map[sym].keys())
            if len(ts_sorted) < 2:
                continue
            for idx_t in range(len(ts_sorted) - 1):
                gap_bars = (ts_sorted[idx_t + 1] - ts_sorted[idx_t]) // MS_PER_4H - 1
                if 1 <= gap_bars <= 60:
                    cur_ms = ts_sorted[idx_t] + MS_PER_4H
                    gap_dates: set[str] = set()
                    while cur_ms < ts_sorted[idx_t + 1]:
                        d_str = datetime.fromtimestamp(cur_ms / 1000, tz=UTC).strftime("%Y-%m-%d")
                        gap_dates.add(d_str)
                        cur_ms += MS_PER_4H
                    for d_str in sorted(gap_dates):
                        missing_sym_days.append((sym, d_str))

        if missing_sym_days:
            logger.info("Patching %d interior symbol-days from daily archives...", len(missing_sym_days))

            async def _patch_symbol_day(sym: str, ymd: str) -> None:
                z_4h, z_1d, z_m4h = await asyncio.gather(
                    _fetch_archive_zip(
                        client,
                        sem,
                        f"{ARCHIVE_BASE_URL}/daily/klines/{sym}/4h/{sym}-4h-{ymd}.zip",
                        raw_dir / "daily_klines_4h" / sym / f"{sym}-4h-{ymd}.zip",
                        verify_checksum=verify_checksums,
                    ),
                    _fetch_archive_zip(
                        client,
                        sem,
                        f"{ARCHIVE_BASE_URL}/daily/klines/{sym}/1d/{sym}-1d-{ymd}.zip",
                        raw_dir / "daily_klines_1d" / sym / f"{sym}-1d-{ymd}.zip",
                        verify_checksum=verify_checksums,
                    ),
                    _fetch_archive_zip(
                        client,
                        sem,
                        f"{ARCHIVE_BASE_URL}/daily/markPriceKlines/{sym}/4h/{sym}-4h-{ymd}.zip",
                        raw_dir / "daily_mark_4h" / sym / f"{sym}-4h-{ymd}.zip",
                        verify_checksum=verify_checksums,
                    ),
                )
                if z_4h is not None:
                    for ts, o, h, l_p, c, bv, qv, tc, tbq in _parse_kline_zip(z_4h):
                        k4h_map[sym][ts] = (o, h, l_p, c, bv, qv, tc, tbq)
                if z_1d is not None:
                    for ts, o, h, l_p, c, bv, qv, tc, tbq in _parse_kline_zip(z_1d):
                        k1d_map[sym][ts] = (o, h, l_p, c, bv, qv, tc, tbq)
                if z_m4h is not None:
                    for ts, o, h, l_p, c in _parse_mark_kline_zip(z_m4h):
                        m4h_map[sym][ts] = (o, h, l_p, c)

            await asyncio.gather(*[_patch_symbol_day(sym, ymd) for sym, ymd in missing_sym_days])

        # 4. Patch current in-progress month via FAPI REST (only for active symbols)
        if tail_end_ms > tail_start_ms:
            tail_syms = [s for s in symbols if (not active_exchange_syms or s in active_exchange_syms)]
            logger.info(
                "Backfilling current-month tail (%s -> %s) via public FAPI for %d active symbols...",
                tail_start_dt.isoformat(),
                datetime.fromtimestamp(tail_end_ms / 1000, tz=UTC).isoformat(),
                len(tail_syms),
            )
            for sym in tail_syms:
                raw_4h = await _fetch_fapi_tail_klines(client, limiter, sym, "4h", tail_start_ms, tail_end_ms - 1)
                for row in raw_4h:
                    open_t = int(row[0])
                    if open_t + MS_PER_4H <= tail_end_ms:
                        k4h_map[sym][open_t] = (
                            float(row[1]),
                            float(row[2]),
                            float(row[3]),
                            float(row[4]),
                            float(row[5]),
                            float(row[7]),
                            int(row[8]),
                            float(row[10]),
                        )
                raw_1d = await _fetch_fapi_tail_klines(client, limiter, sym, "1d", tail_start_ms, tail_end_ms - 1)
                for row in raw_1d:
                    open_t = int(row[0])
                    if open_t + MS_PER_DAY <= tail_end_ms:
                        k1d_map[sym][open_t] = (
                            float(row[1]),
                            float(row[2]),
                            float(row[3]),
                            float(row[4]),
                            float(row[5]),
                            float(row[7]),
                            int(row[8]),
                            float(row[10]),
                        )
                raw_m4h = await _fetch_fapi_tail_klines(
                    client, limiter, sym, "4h", tail_start_ms, tail_end_ms - 1, mark_price=True
                )
                for row in raw_m4h:
                    open_t = int(row[0])
                    if open_t + MS_PER_4H <= tail_end_ms:
                        m4h_map[sym][open_t] = (
                            float(row[1]),
                            float(row[2]),
                            float(row[3]),
                            float(row[4]),
                        )
                raw_f = await _fetch_fapi_tail_funding(client, limiter, sym, tail_start_ms, tail_end_ms)
                fund_map[sym].extend(raw_f)

    # 5. Validate & write curated Parquet tables
    tbl_4h = _build_kline_table(k4h_map, MS_PER_4H)
    tbl_1d = _build_kline_table(k1d_map, MS_PER_DAY)
    tbl_mark = _build_mark_table(m4h_map, MS_PER_4H)
    tbl_fund = _build_funding_table(fund_map)
    tbl_cov = _compute_universe_coverage(tbl_4h, active_exchange_syms, tail_end_ms)

    pq.write_table(tbl_4h, curated_dir / "klines_4h.parquet", compression="zstd")
    pq.write_table(tbl_1d, curated_dir / "klines_1d.parquet", compression="zstd")
    pq.write_table(tbl_mark, curated_dir / "mark_klines_4h.parquet", compression="zstd")
    pq.write_table(tbl_fund, curated_dir / "funding_rates.parquet", compression="zstd")
    pq.write_table(tbl_cov, meta_dir / "universe_coverage.parquet", compression="zstd")

    delisted_syms = [
        s
        for s, flag in zip(
            tbl_cov["symbol"].to_pylist(),
            tbl_cov["is_delisted_or_migrated"].to_pylist(),
            strict=True,
        )
        if flag
    ]
    return DownloadSummary(
        symbols_count=len(set(tbl_4h["symbol"].to_pylist())),
        klines_4h_rows=tbl_4h.num_rows,
        klines_1d_rows=tbl_1d.num_rows,
        mark_4h_rows=tbl_mark.num_rows,
        funding_rows=tbl_fund.num_rows,
        delisted_symbols=delisted_syms,
        tail_cutoff_utc=datetime.fromtimestamp(tail_end_ms / 1000, tz=UTC).isoformat(),
    )
