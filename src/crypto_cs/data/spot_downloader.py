"""Zero-API-key Binance Spot 4h kline & exchange filter downloader aligned to USDT-M Perps."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import zipfile
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq

from crypto_cs.data.downloader import (
    RateLimiter,
    _build_kline_table,
    _fetch_archive_zip,
    month_sequence,
)
from crypto_cs.data.schemas import MS_PER_4H, SPOT_EXCHANGE_FILTER_SCHEMA

logger = logging.getLogger(__name__)

SPOT_ARCHIVE_BASE_URL = "https://data.binance.vision/data/spot"
SPOT_API_BASE_URL = "https://api.binance.com"

# Tickers that already include the "1000" prefix natively on Binance Spot (multiplier == 1.0)
SPOT_NATIVE_1000_TICKERS: frozenset[str] = frozenset(
    {
        "1000SATSUSDT",
        "1000CATUSDT",
        "1000CHEEMSUSDT",
    }
)


def normalize_binance_timestamp_ms(raw_ts: int) -> int:
    """Normalize Binance Spot archive timestamps (ms before 2025-01, us starting 2025-01) to UTC ms."""
    if raw_ts >= 100_000_000_000_000:
        return raw_ts // 1000
    return raw_ts


def map_perp_to_spot_symbol(
    perp_symbol: str,
    live_spot_symbols: set[str] | None = None,
) -> tuple[str, float]:
    """Map a USDT-M Perp ticker to its matching `(spot_symbol, base_multiplier)`.

    For multiplier perpetuals (e.g. `1000SHIBUSDT` Perp vs `SHIBUSDT` Spot), `base_multiplier = 1000.0`,
    meaning 1 Perp contract corresponds to 1,000 raw Spot base units. Tickers already prefixed with
    `1000` on Spot (e.g. `1000SATSUSDT`) map 1:1 with `base_multiplier = 1.0`.
    """
    live = live_spot_symbols or set()
    if perp_symbol in live:
        return (perp_symbol, 1.0)
    if perp_symbol.startswith("1000") and perp_symbol.endswith("USDT"):
        stripped = perp_symbol[4:]
        if stripped in live:
            return (stripped, 1000.0)
        if perp_symbol in SPOT_NATIVE_1000_TICKERS:
            return (perp_symbol, 1.0)
        return (stripped, 1000.0)
    return (perp_symbol, 1.0)


def parse_spot_kline_zip(
    raw_zip: bytes,
    *,
    base_multiplier: float = 1.0,
) -> list[tuple[int, float, float, float, float, float, float, int, float]]:
    """Parse Binance Spot kline ZIP, normalizing 2025+ microsecond timestamps and 1000x bundles."""
    rows: list[tuple[int, float, float, float, float, float, float, int, float]] = []
    mult = float(base_multiplier)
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
                    open_ms = normalize_binance_timestamp_ms(int(cols[0]))
                    rows.append(
                        (
                            open_ms,
                            float(cols[1]) * mult,
                            float(cols[2]) * mult,
                            float(cols[3]) * mult,
                            float(cols[4]) * mult,
                            float(cols[5]) / mult,
                            float(cols[7]),  # quote_volume_usdt invariant to base bundle size
                            int(cols[8]),  # trade_count
                            float(cols[10]),  # taker_buy_quote_usdt
                        )
                    )
    return rows


async def _spot_api_get_json(
    client: httpx.AsyncClient,
    limiter: RateLimiter,
    endpoint: str,
    params: dict[str, str | int],
    weight: int = 2,
) -> list | dict | None:
    url = f"{SPOT_API_BASE_URL}{endpoint}"
    for attempt in range(5):
        await limiter.acquire(weight)
        try:
            resp = await client.get(url, params=params, timeout=25.0)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in (429, 418):
                retry_after = float(resp.headers.get("Retry-After", 5 * (attempt + 1)))
                logger.warning("Spot API rate limit %d on %s; sleeping %.1fs", resp.status_code, endpoint, retry_after)
                await asyncio.sleep(retry_after)
                continue
            if resp.status_code == 400:
                return None
            await asyncio.sleep(1.0 * (attempt + 1))
        except httpx.HTTPError:
            await asyncio.sleep(1.0 * (attempt + 1))
    return None


async def fetch_spot_exchange_info(
    client: httpx.AsyncClient,
    limiter: RateLimiter,
) -> dict[str, tuple[float, float, float, str]]:
    """Return mapping `spot_symbol -> (price_tick, qty_step, min_notional_usd, status)`."""
    payload = await _spot_api_get_json(client, limiter, "/api/v3/exchangeInfo", {}, weight=20)
    out: dict[str, tuple[float, float, float, str]] = {}
    if not isinstance(payload, dict):
        return out
    for s_info in payload.get("symbols", []):
        sym = str(s_info.get("symbol", ""))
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
            elif ft in ("NOTIONAL", "MIN_NOTIONAL"):
                raw_mn = f.get("minNotional")
                if raw_mn is not None:
                    min_not = max(min_not, float(raw_mn))
        status = str(s_info.get("status", "UNKNOWN"))
        out[sym] = (tick, step, min_not, status)
    return out


async def _fetch_spot_tail_klines(
    client: httpx.AsyncClient,
    limiter: RateLimiter,
    spot_symbol: str,
    start_ms: int,
    end_ms: int,
) -> list[list]:
    out: list[list] = []
    cursor = start_ms
    while cursor < end_ms:
        data = await _spot_api_get_json(
            client,
            limiter,
            "/api/v3/klines",
            {
                "symbol": spot_symbol,
                "interval": "4h",
                "startTime": cursor,
                "endTime": end_ms,
                "limit": 1000,
            },
            weight=2,
        )
        if not isinstance(data, list) or not data:
            break
        out.extend(data)
        last_open = normalize_binance_timestamp_ms(int(data[-1][0]))
        if last_open + MS_PER_4H <= cursor:
            break
        cursor = last_open + MS_PER_4H
        if len(data) < 1000:
            break
    return out


@dataclass(slots=True)
class SpotDownloadSummary:
    perp_symbols_requested: int
    spot_symbols_matched: int
    spot_4h_rows: int
    patched_symbol_days: int
    multiplier_1000_symbols: list[str]
    tail_cutoff_utc: str


async def download_binance_spot_dataset(
    data_root: Path,
    *,
    start_ym: str = "2020-11",
    concurrency: int = 32,
    verify_checksums: bool = False,
    symbols_override: list[str] | None = None,
) -> SpotDownloadSummary:
    """Download Binance Spot 4h klines and filters matching the discovered USDT-M Perp universe."""
    raw_dir = data_root / "raw_zips"
    curated_dir = data_root / "curated"
    meta_dir = data_root / "metadata"
    for d in (raw_dir, curated_dir, meta_dir):
        d.mkdir(parents=True, exist_ok=True)

    if symbols_override is not None:
        perp_symbols = sorted(set(symbols_override))
    else:
        manifest_path = meta_dir / "discovered_symbols.json"
        if not manifest_path.exists():
            raise FileNotFoundError(
                f"Symbol manifest missing at {manifest_path}. Run `crypto-cs download` first."
            )
        perp_symbols = sorted(set(json.loads(manifest_path.read_text(encoding="utf-8"))))

    # Load Perp exchange filters as fallback lot-step reference for delisted Spot pairs
    perp_steps: dict[str, float] = {}
    perp_filter_path = meta_dir / "exchange_filters.parquet"
    if perp_filter_path.exists():
        pf_tbl = pq.read_table(perp_filter_path)
        for sym, step in zip(
            pf_tbl["symbol"].to_pylist(),
            pf_tbl["qty_step_size"].to_pylist(),
            strict=True,
        ):
            perp_steps[str(sym)] = float(step)

    now_utc = datetime.now(UTC)
    hard_cap = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    effective_end_utc = min(now_utc, hard_cap)
    first_of_cur_month = date(effective_end_utc.year, effective_end_utc.month, 1)
    prev_month_end = first_of_cur_month - timedelta(days=1)
    last_monthly_ym = f"{prev_month_end.year:04d}-{prev_month_end.month:02d}"
    monthly_list = month_sequence(start_ym, last_monthly_ym)

    tail_start_dt = datetime(first_of_cur_month.year, first_of_cur_month.month, 1, tzinfo=UTC)
    tail_start_ms = int(tail_start_dt.timestamp() * 1000)
    tail_end_ms = (int(effective_end_utc.timestamp() * 1000) // MS_PER_4H) * MS_PER_4H

    limiter = RateLimiter(max_weight_per_min=450)
    limits = httpx.Limits(max_connections=concurrency + 8, max_keepalive_connections=concurrency)

    spot_k4h_map: dict[str, dict[int, tuple[float, float, float, float, float, float, int, float]]] = {
        s: {} for s in perp_symbols
    }

    async with httpx.AsyncClient(http2=False, limits=limits, follow_redirects=True) as client:
        live_spot_info = await fetch_spot_exchange_info(client, limiter)
        live_spot_syms = set(live_spot_info.keys())

        mapping: dict[str, tuple[str, float]] = {
            p_sym: map_perp_to_spot_symbol(p_sym, live_spot_syms) for p_sym in perp_symbols
        }
        mult_1000_syms = sorted(p for p, (_, m) in mapping.items() if m > 1.0)
        logger.info(
            "Downloading Binance Spot 4h klines (%s .. %s) for %d Perp symbols (%d with 1000x bundle mapping)...",
            monthly_list[0],
            monthly_list[-1],
            len(perp_symbols),
            len(mult_1000_syms),
        )

        # Persist normalized Spot exchange filters table
        f_perp_syms: list[str] = []
        f_spot_syms: list[str] = []
        f_mults: list[float] = []
        f_ticks: list[float] = []
        f_steps: list[float] = []
        f_mins: list[float] = []
        f_statuses: list[str] = []
        for p_sym in perp_symbols:
            s_sym, mult = mapping[p_sym]
            if s_sym in live_spot_info:
                tick, step, mn, status = live_spot_info[s_sym]
                norm_tick = tick * mult
                norm_step = step / mult if step > 0.0 else 0.0
            else:
                norm_tick = 0.0
                norm_step = perp_steps.get(p_sym, 0.0)
                mn = 10.0
                status = "DELISTED_OR_UNLISTED"
            f_perp_syms.append(p_sym)
            f_spot_syms.append(s_sym)
            f_mults.append(mult)
            f_ticks.append(norm_tick)
            f_steps.append(norm_step)
            f_mins.append(mn)
            f_statuses.append(status)

        spot_filters_tbl = pa.table(
            {
                "symbol": pa.array(f_perp_syms, type=pa.string()),
                "spot_symbol": pa.array(f_spot_syms, type=pa.string()),
                "base_multiplier": pa.array(f_mults, type=pa.float64()),
                "price_tick_size": pa.array(f_ticks, type=pa.float64()),
                "qty_step_size": pa.array(f_steps, type=pa.float64()),
                "exchange_min_notional_usd": pa.array(f_mins, type=pa.float64()),
                "spot_status": pa.array(f_statuses, type=pa.string()),
            },
            schema=SPOT_EXCHANGE_FILTER_SCHEMA,
        )
        pq.write_table(spot_filters_tbl, meta_dir / "spot_exchange_filters.parquet", compression="zstd")

        sem = asyncio.Semaphore(concurrency)

        async def _pull_spot_month(p_sym: str, ym: str) -> None:
            s_sym, mult = mapping[p_sym]
            z_raw = await _fetch_archive_zip(
                client,
                sem,
                f"{SPOT_ARCHIVE_BASE_URL}/monthly/klines/{s_sym}/4h/{s_sym}-4h-{ym}.zip",
                raw_dir / "spot_klines_4h" / s_sym / f"{s_sym}-4h-{ym}.zip",
                verify_checksum=verify_checksums,
            )
            if z_raw is None:
                return
            for ts, o, h, l_p, c, bv, qv, tc, tbq in parse_spot_kline_zip(z_raw, base_multiplier=mult):
                spot_k4h_map[p_sym][ts] = (o, h, l_p, c, bv, qv, tc, tbq)

        await asyncio.gather(*[_pull_spot_month(p_sym, ym) for p_sym in perp_symbols for ym in monthly_list])

        # Patch interior monthly-archive gaps via daily Spot ZIPs
        missing_sym_days: list[tuple[str, str]] = []
        for p_sym in perp_symbols:
            ts_sorted = sorted(spot_k4h_map[p_sym].keys())
            if len(ts_sorted) < 2:
                continue
            for idx_t in range(len(ts_sorted) - 1):
                gap_bars = (ts_sorted[idx_t + 1] - ts_sorted[idx_t]) // MS_PER_4H - 1
                if 1 <= gap_bars <= 60:
                    cur_ms = ts_sorted[idx_t] + MS_PER_4H
                    gap_dates: set[str] = set()
                    while cur_ms < ts_sorted[idx_t + 1]:
                        gap_dates.add(datetime.fromtimestamp(cur_ms / 1000, tz=UTC).strftime("%Y-%m-%d"))
                        cur_ms += MS_PER_4H
                    for d_str in sorted(gap_dates):
                        missing_sym_days.append((p_sym, d_str))

        if missing_sym_days:
            logger.info("Patching %d interior Spot symbol-days from daily archives...", len(missing_sym_days))

            async def _patch_spot_day(p_sym: str, ymd: str) -> None:
                s_sym, mult = mapping[p_sym]
                z_raw = await _fetch_archive_zip(
                    client,
                    sem,
                    f"{SPOT_ARCHIVE_BASE_URL}/daily/klines/{s_sym}/4h/{s_sym}-4h-{ymd}.zip",
                    raw_dir / "daily_spot_klines_4h" / s_sym / f"{s_sym}-4h-{ymd}.zip",
                    verify_checksum=verify_checksums,
                )
                if z_raw is None:
                    return
                for ts, o, h, l_p, c, bv, qv, tc, tbq in parse_spot_kline_zip(z_raw, base_multiplier=mult):
                    spot_k4h_map[p_sym][ts] = (o, h, l_p, c, bv, qv, tc, tbq)

            await asyncio.gather(*[_patch_spot_day(p_sym, ymd) for p_sym, ymd in missing_sym_days])

        # Backfill current in-progress month via Spot REST API /api/v3/klines
        if tail_end_ms > tail_start_ms:
            active_tail_syms = [
                p_sym
                for p_sym in perp_symbols
                if mapping[p_sym][0] in live_spot_info and live_spot_info[mapping[p_sym][0]][3] == "TRADING"
            ]
            logger.info(
                "Backfilling Spot current-month tail (%s -> %s) for %d trading symbols...",
                tail_start_dt.isoformat(),
                datetime.fromtimestamp(tail_end_ms / 1000, tz=UTC).isoformat(),
                len(active_tail_syms),
            )
            for p_sym in active_tail_syms:
                s_sym, mult = mapping[p_sym]
                raw_tail = await _fetch_spot_tail_klines(client, limiter, s_sym, tail_start_ms, tail_end_ms - 1)
                for row in raw_tail:
                    open_t = normalize_binance_timestamp_ms(int(row[0]))
                    if open_t + MS_PER_4H <= tail_end_ms:
                        spot_k4h_map[p_sym][open_t] = (
                            float(row[1]) * mult,
                            float(row[2]) * mult,
                            float(row[3]) * mult,
                            float(row[4]) * mult,
                            float(row[5]) / mult,
                            float(row[7]),
                            int(row[8]),
                            float(row[10]),
                        )

    tbl_spot_4h = _build_kline_table(spot_k4h_map, MS_PER_4H)
    pq.write_table(tbl_spot_4h, curated_dir / "spot_klines_4h.parquet", compression="zstd")

    matched_syms = len(set(tbl_spot_4h["symbol"].to_pylist()))
    return SpotDownloadSummary(
        perp_symbols_requested=len(perp_symbols),
        spot_symbols_matched=matched_syms,
        spot_4h_rows=tbl_spot_4h.num_rows,
        patched_symbol_days=len(missing_sym_days),
        multiplier_1000_symbols=mult_1000_syms,
        tail_cutoff_utc=datetime.fromtimestamp(tail_end_ms / 1000, tz=UTC).isoformat(),
    )
