"""Zero-API-key Bybit V5 Linear Perpetuals downloader aligned to Binance USDT-M symbols."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from crypto_cs.data.downloader import _build_funding_table, _build_kline_table, _build_mark_table
from crypto_cs.data.schemas import BYBIT_EXCHANGE_FILTER_SCHEMA, MS_PER_4H, MS_PER_HOUR

logger = logging.getLogger(__name__)

BYBIT_API_BASE_URL = "https://api.bybit.com"

# Explicit verified aliases from canonical Binance USDT-M ticker -> (Bybit ticker, base_multiplier)
# where `norm_price = bybit_price * base_multiplier` and `norm_qty = bybit_qty / base_multiplier`.
BYBIT_SYMBOL_ALIASES: dict[str, tuple[str, float]] = {
    "1000SHIBUSDT": ("SHIB1000USDT", 1.0),
    "1000SATSUSDT": ("10000SATSUSDT", 0.1),  # Bybit 10,000 SATS vs Binance 1,000 SATS
}


class BybitRateLimiter:
    """Async token-bucket limiter for Bybit V5 public REST (stay safely under IP burst limits)."""

    def __init__(self, max_req_per_sec: float = 25.0) -> None:
        self._capacity = max_req_per_sec
        self._tokens = max_req_per_sec
        self._refill_per_sec = max_req_per_sec
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self._last_refill
                self._tokens = min(self._capacity, self._tokens + elapsed * self._refill_per_sec)
                self._last_refill = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                wait_sec = (1.0 - self._tokens) / self._refill_per_sec
                await asyncio.sleep(max(0.02, wait_sec))


def map_binance_to_bybit_symbol(
    binance_symbol: str,
    bybit_instruments: dict[str, dict] | None = None,
) -> tuple[str, float]:
    """Map canonical Binance USDT-M ticker to `(bybit_symbol, base_multiplier)`."""
    if binance_symbol in BYBIT_SYMBOL_ALIASES:
        alias_sym, mult = BYBIT_SYMBOL_ALIASES[binance_symbol]
        if bybit_instruments is None or alias_sym in bybit_instruments:
            return (alias_sym, mult)
    if bybit_instruments is not None and binance_symbol in bybit_instruments:
        return (binance_symbol, 1.0)
    return (binance_symbol, 1.0)


def normalize_bybit_kline_rows(
    raw_rows: list[list],
    *,
    base_multiplier: float,
    start_ms: int,
    end_ms: int,
) -> dict[int, tuple[float, float, float, float, float, float, int, float]]:
    """Normalize Bybit V5 kline rows `[start, o, h, l, c, vol, turnover]` to Binance unit scale."""
    mult = float(base_multiplier)
    out: dict[int, tuple[float, float, float, float, float, float, int, float]] = {}
    for row in raw_rows:
        if len(row) < 7:
            continue
        ts = int(row[0])
        if ts < start_ms or ts + MS_PER_4H > end_ms:
            continue
        o = float(row[1]) * mult
        h = float(row[2]) * mult
        l_p = float(row[3]) * mult
        c = float(row[4]) * mult
        bv = float(row[5]) / mult
        qv = float(row[6])  # USDT turnover is invariant to base contract multiplier
        if o <= 0.0 or h <= 0.0 or l_p <= 0.0 or c <= 0.0:
            continue
        # Bybit public kline omits trade_count & taker_buy_quote_usdt; mark active bars with volume > 0
        trade_cnt = 1 if (bv > 0.0 or qv > 0.0) else 0
        out[ts] = (o, h, l_p, c, bv, qv, trade_cnt, 0.0)
    return out


def normalize_bybit_mark_rows(
    raw_rows: list[list],
    *,
    base_multiplier: float,
    start_ms: int,
    end_ms: int,
) -> dict[int, tuple[float, float, float, float]]:
    """Normalize Bybit V5 mark-price kline rows `[start, o, h, l, c]` to Binance unit scale."""
    mult = float(base_multiplier)
    out: dict[int, tuple[float, float, float, float]] = {}
    for row in raw_rows:
        if len(row) < 5:
            continue
        ts = int(row[0])
        if ts < start_ms or ts + MS_PER_4H > end_ms:
            continue
        o = float(row[1]) * mult
        h = float(row[2]) * mult
        l_p = float(row[3]) * mult
        c = float(row[4]) * mult
        if o <= 0.0 or h <= 0.0 or l_p <= 0.0 or c <= 0.0:
            continue
        out[ts] = (o, h, l_p, c)
    return out


def infer_funding_intervals(
    raw_entries: list[tuple[int, float]],
    *,
    default_interval_hours: int = 8,
) -> list[tuple[int, int, float]]:
    """Deduplicate Bybit `(raw_ts_ms, rate)` pairs and infer dynamic `1h`/`2h`/`4h`/`8h` intervals."""
    if not raw_entries:
        return []
    dedup: dict[int, float] = {}
    for ts, rate in raw_entries:
        dedup[int(ts)] = float(rate)
    sorted_ts = sorted(dedup.keys())
    out: list[tuple[int, int, float]] = []
    prev_ts: int | None = None
    for ts in sorted_ts:
        interval_h = default_interval_hours
        if prev_ts is not None and ts > prev_ts:
            diff_h = round((ts - prev_ts) / MS_PER_HOUR)
            if diff_h in (1, 2, 4, 8):
                interval_h = int(diff_h)
        prev_ts = ts
        out.append((ts, interval_h, dedup[ts]))
    return out


async def _bybit_get_json(
    client: httpx.AsyncClient,
    limiter: BybitRateLimiter,
    endpoint: str,
    params: dict[str, str | int],
) -> dict | None:
    url = f"{BYBIT_API_BASE_URL}{endpoint}"
    for attempt in range(6):
        await limiter.acquire()
        try:
            resp = await client.get(url, params=params, timeout=25.0)
            if resp.status_code == 200:
                payload = resp.json()
                ret_code = int(payload.get("retCode", -1))
                if ret_code == 0:
                    return payload.get("result", {})
                if ret_code == 10006:  # Rate limit exceeded
                    await asyncio.sleep(1.0 * (attempt + 1))
                    continue
                if ret_code == 10001:  # Invalid symbol / parameter
                    return None
                logger.warning("Bybit %s retCode=%d msg=%s", endpoint, ret_code, payload.get("retMsg"))
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            if resp.status_code in (403, 429):
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            await asyncio.sleep(0.75 * (attempt + 1))
        except httpx.HTTPError:
            await asyncio.sleep(0.75 * (attempt + 1))
    logger.warning("Exhausted retries for Bybit %s params=%s", endpoint, params)
    return None


async def fetch_bybit_instruments_info(
    client: httpx.AsyncClient,
    limiter: BybitRateLimiter,
) -> dict[str, dict]:
    """Fetch ALL Bybit USDT Linear instruments across both `status=Trading` and `status=Closed`."""
    out: dict[str, dict] = {}
    for status in ("Trading", "Closed"):
        cursor = ""
        while True:
            params: dict[str, str | int] = {
                "category": "linear",
                "status": status,
                "limit": 1000,
            }
            if cursor:
                params["cursor"] = cursor
            res = await _bybit_get_json(client, limiter, "/v5/market/instruments-info", params)
            if not isinstance(res, dict):
                break
            items = res.get("list", [])
            for item in items:
                if item.get("quoteCoin") != "USDT":
                    continue
                ctype = str(item.get("contractType", ""))
                if ctype and ctype != "LinearPerpetual":
                    continue
                sym = str(item.get("symbol", ""))
                if not sym:
                    continue
                lf = item.get("lotSizeFilter", {}) or {}
                pf = item.get("priceFilter", {}) or {}
                out[sym] = {
                    "symbol": sym,
                    "status": status,
                    "launch_ms": int(item.get("launchTime") or 0),
                    "delivery_ms": int(item.get("deliveryTime") or 0),
                    "price_tick_size": float(pf.get("tickSize") or 0.0),
                    "qty_step_size": float(lf.get("qtyStep") or 0.0),
                    "exchange_min_notional_usd": float(lf.get("minNotionalValue") or 5.0),
                    "funding_interval_min": int(item.get("fundingInterval") or 480),
                }
            cursor = str(res.get("nextPageCursor") or "")
            if not cursor or not items:
                break
    return out


async def _fetch_paginated_klines(
    client: httpx.AsyncClient,
    limiter: BybitRateLimiter,
    sem: asyncio.Semaphore,
    bybit_symbol: str,
    *,
    start_ms: int,
    end_ms: int,
    mark_price: bool,
    cache_path: Path,
) -> list[list]:
    """Fetch complete 4h klines (trade or mark) backwards from `end_ms` to `start_ms` with JSON cache."""
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))

    endpoint = "/v5/market/mark-price-kline" if mark_price else "/v5/market/kline"
    rows: list[list] = []
    seen_ts: set[int] = set()
    cursor_end = end_ms - 1

    async with sem:
        while cursor_end >= start_ms:
            res = await _bybit_get_json(
                client,
                limiter,
                endpoint,
                {
                    "category": "linear",
                    "symbol": bybit_symbol,
                    "interval": "240",
                    "start": start_ms,
                    "end": cursor_end,
                    "limit": 1000,
                },
            )
            batch = res.get("list", []) if isinstance(res, dict) else []
            if not batch:
                break
            min_ts = cursor_end + 1
            for item in batch:
                ts = int(item[0])
                if ts not in seen_ts:
                    seen_ts.add(ts)
                    rows.append(item)
                if ts < min_ts:
                    min_ts = ts
            if min_ts <= start_ms or min_ts > cursor_end:
                break
            cursor_end = min_ts - 1
            if len(batch) < 1000:
                break

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


async def _fetch_paginated_funding(
    client: httpx.AsyncClient,
    limiter: BybitRateLimiter,
    sem: asyncio.Semaphore,
    bybit_symbol: str,
    *,
    start_ms: int,
    end_ms: int,
    cache_path: Path,
) -> list[tuple[int, float]]:
    """Fetch complete historical funding settlements backwards from `end_ms` to `start_ms`."""
    if cache_path.exists():
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        return [(int(t), float(r)) for t, r in raw]

    rows: list[tuple[int, float]] = []
    seen_ts: set[int] = set()
    cursor_end = end_ms

    async with sem:
        while cursor_end >= start_ms:
            res = await _bybit_get_json(
                client,
                limiter,
                "/v5/market/funding/history",
                {
                    "category": "linear",
                    "symbol": bybit_symbol,
                    "endTime": cursor_end,
                    "limit": 200,
                },
            )
            batch = res.get("list", []) if isinstance(res, dict) else []
            if not batch:
                break
            min_ts = cursor_end + 1
            for item in batch:
                ts = int(item["fundingRateTimestamp"])
                if ts < start_ms:
                    if ts < min_ts:
                        min_ts = ts
                    continue
                if ts <= end_ms and ts not in seen_ts:
                    seen_ts.add(ts)
                    rows.append((ts, float(item["fundingRate"])))
                if ts < min_ts:
                    min_ts = ts
            if min_ts <= start_ms or min_ts > cursor_end:
                break
            cursor_end = min_ts - 1
            if len(batch) < 200:
                break

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def _ym_to_start_ms(ym: str) -> int:
    y, m = map(int, ym.split("-"))
    return int(datetime(y, m, 1, 0, 0, 0, tzinfo=UTC).timestamp() * 1000)


@dataclass(slots=True)
class BybitDownloadSummary:
    binance_symbols_requested: int
    bybit_symbols_matched: int
    klines_4h_rows: int
    mark_4h_rows: int
    funding_rows: int
    aliased_symbols: dict[str, str]
    closed_symbols_count: int
    parity_warnings: list[str]
    tail_cutoff_utc: str


async def download_bybit_public_dataset(
    data_root: Path,
    *,
    start_ym: str = "2020-11",
    concurrency: int = 12,
    refresh_cache: bool = False,
    symbols_override: list[str] | None = None,
) -> BybitDownloadSummary:
    """Download zero-key Bybit V5 Linear 4h klines, mark klines, funding & filters (Trading+Closed)."""
    raw_dir = data_root / "raw_bybit"
    curated_dir = data_root / "curated"
    meta_dir = data_root / "metadata"
    for d in (raw_dir, curated_dir, meta_dir):
        d.mkdir(parents=True, exist_ok=True)

    if symbols_override is not None:
        canonical_symbols = sorted(set(symbols_override))
    else:
        manifest_path = meta_dir / "discovered_symbols.json"
        if not manifest_path.exists():
            raise FileNotFoundError(
                f"Symbol manifest missing at {manifest_path}. Run `crypto-cs download` first."
            )
        canonical_symbols = sorted(set(json.loads(manifest_path.read_text(encoding="utf-8"))))

    start_ms = _ym_to_start_ms(start_ym)
    now_utc = datetime.now(UTC)
    hard_cap = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    effective_end_utc = min(now_utc, hard_cap)
    # Floor end_ms to last completely closed 4h bar
    end_ms = (int(effective_end_utc.timestamp() * 1000) // MS_PER_4H) * MS_PER_4H
    cutoff_tag = datetime.fromtimestamp(end_ms / 1000, tz=UTC).strftime("%Y%m%d_%H")

    limiter = BybitRateLimiter(max_req_per_sec=25.0)
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency + 8, max_keepalive_connections=concurrency)

    async with httpx.AsyncClient(http2=False, limits=limits, follow_redirects=True) as client:
        logger.info("Fetching Bybit V5 instruments-info across status=Trading and status=Closed...")
        bybit_instruments = await fetch_bybit_instruments_info(client, limiter)
        logger.info("Found %d total Bybit USDT Linear instruments (Trading + Closed).", len(bybit_instruments))

        mapping: dict[str, tuple[str, float]] = {}
        aliased: dict[str, str] = {}
        closed_count = 0

        f_sym: list[str] = []
        f_by_sym: list[str] = []
        f_mult: list[float] = []
        f_tick: list[float] = []
        f_step: list[float] = []
        f_min_not: list[float] = []
        f_mmr: list[float] = []
        f_fint: list[int] = []
        f_status: list[str] = []

        for c_sym in canonical_symbols:
            by_sym, mult = map_binance_to_bybit_symbol(c_sym, bybit_instruments)
            mapping[c_sym] = (by_sym, mult)
            if by_sym != c_sym:
                aliased[c_sym] = f"{by_sym} (x{mult:g})"
            info = bybit_instruments.get(by_sym)
            if info is not None:
                status = str(info["status"])
                if status == "Closed":
                    closed_count += 1
                raw_step = float(info["qty_step_size"])
                raw_tick = float(info["price_tick_size"])
                f_sym.append(c_sym)
                f_by_sym.append(by_sym)
                f_mult.append(mult)
                f_tick.append(raw_tick * mult)
                f_step.append(raw_step / mult if raw_step > 0.0 else 0.0)
                f_min_not.append(float(info["exchange_min_notional_usd"]))
                f_mmr.append(0.025)
                f_fint.append(int(info["funding_interval_min"]))
                f_status.append(status)
            else:
                f_sym.append(c_sym)
                f_by_sym.append(by_sym)
                f_mult.append(mult)
                f_tick.append(0.0)
                f_step.append(0.0)
                f_min_not.append(5.0)
                f_mmr.append(0.025)
                f_fint.append(480)
                f_status.append("MISSING")

        filters_tbl = pa.table(
            {
                "symbol": pa.array(f_sym, type=pa.string()),
                "bybit_symbol": pa.array(f_by_sym, type=pa.string()),
                "base_multiplier": pa.array(f_mult, type=pa.float64()),
                "price_tick_size": pa.array(f_tick, type=pa.float64()),
                "qty_step_size": pa.array(f_step, type=pa.float64()),
                "exchange_min_notional_usd": pa.array(f_min_not, type=pa.float64()),
                "tier1_maint_margin_rate": pa.array(f_mmr, type=pa.float64()),
                "funding_interval_min": pa.array(f_fint, type=pa.int32()),
                "bybit_status": pa.array(f_status, type=pa.string()),
            },
            schema=BYBIT_EXCHANGE_FILTER_SCHEMA,
        )
        pq.write_table(filters_tbl, meta_dir / "bybit_exchange_filters.parquet", compression="zstd")

        k4h_map: dict[str, dict[int, tuple[float, float, float, float, float, float, int, float]]] = {}
        m4h_map: dict[str, dict[int, tuple[float, float, float, float]]] = {}
        fund_map: dict[str, list[tuple[int, int, float]]] = {}

        async def _pull_one_symbol(c_sym: str) -> None:
            by_sym, mult = mapping[c_sym]
            info = bybit_instruments.get(by_sym)
            if info is None:
                return
            eff_start = max(start_ms, int(info["launch_ms"]) - MS_PER_4H) if info["launch_ms"] > 0 else start_ms
            eff_start = (eff_start // MS_PER_4H) * MS_PER_4H
            eff_end = end_ms
            if info["status"] == "Closed" and info["delivery_ms"] > 0:
                eff_end = min(end_ms, int(info["delivery_ms"]) + MS_PER_4H)
            if eff_end <= eff_start:
                return

            sym_cache = raw_dir / by_sym
            sym_cache.mkdir(parents=True, exist_ok=True)
            tag = "closed" if info["status"] == "Closed" else cutoff_tag
            k_cache = sym_cache / f"kline_4h_{tag}.json"
            m_cache = sym_cache / f"mark_4h_{tag}.json"
            f_cache = sym_cache / f"funding_{tag}.json"
            if refresh_cache:
                for p in (k_cache, m_cache, f_cache):
                    if p.exists():
                        p.unlink()

            raw_k, raw_m, raw_f = await asyncio.gather(
                _fetch_paginated_klines(
                    client, limiter, sem, by_sym,
                    start_ms=eff_start, end_ms=eff_end, mark_price=False, cache_path=k_cache,
                ),
                _fetch_paginated_klines(
                    client, limiter, sem, by_sym,
                    start_ms=eff_start, end_ms=eff_end, mark_price=True, cache_path=m_cache,
                ),
                _fetch_paginated_funding(
                    client, limiter, sem, by_sym,
                    start_ms=eff_start, end_ms=eff_end, cache_path=f_cache,
                ),
            )
            k_norm = normalize_bybit_kline_rows(raw_k, base_multiplier=mult, start_ms=start_ms, end_ms=end_ms)
            m_norm = normalize_bybit_mark_rows(raw_m, base_multiplier=mult, start_ms=start_ms, end_ms=end_ms)
            def_int_h = max(1, int(info["funding_interval_min"]) // 60)
            f_norm = infer_funding_intervals(raw_f, default_interval_hours=def_int_h)
            if k_norm:
                k4h_map[c_sym] = k_norm
            if m_norm:
                m4h_map[c_sym] = m_norm
            if f_norm:
                fund_map[c_sym] = f_norm

        logger.info(
            "Downloading Bybit V5 4h klines, mark klines & funding (%s .. %s) for %d symbols (%d aliased, %d Closed)...",
            start_ym,
            effective_end_utc.strftime("%Y-%m-%d"),
            len(canonical_symbols),
            len(aliased),
            closed_count,
        )
        await asyncio.gather(*[_pull_one_symbol(s) for s in canonical_symbols])

    tbl_k4h = _build_kline_table(k4h_map, MS_PER_4H)
    tbl_m4h = _build_mark_table(m4h_map, MS_PER_4H)
    tbl_fund = _build_funding_table(fund_map)

    pq.write_table(tbl_k4h, curated_dir / "bybit_klines_4h.parquet", compression="zstd")
    pq.write_table(tbl_m4h, curated_dir / "bybit_mark_klines_4h.parquet", compression="zstd")
    pq.write_table(tbl_fund, curated_dir / "bybit_funding_rates.parquet", compression="zstd")

    # Automated price-parity sanity check strictly against Binance TRAIN window (<= 2024-01-01)
    # so we never peek at Validation/Holdout data during ingestion verification.
    parity_warnings: list[str] = []
    bn_k_path = curated_dir / "klines_4h.parquet"
    if bn_k_path.exists():
        import pyarrow.compute as pc

        train_end_ms = int(datetime(2024, 1, 1, 0, 0, 0, tzinfo=UTC).timestamp() * 1000)
        bn_tbl = pq.read_table(bn_k_path, columns=["symbol", "open_ts", "close", "trade_count"])
        bn_tbl = bn_tbl.filter(
            pc.and_(
                pc.less_equal(bn_tbl["open_ts"].cast(pa.int64()), train_end_ms),
                pc.greater(bn_tbl["trade_count"], 0),
            )
        )
        bn_close_map: dict[str, dict[int, float]] = {}
        for s, ts, c_px in zip(
            bn_tbl["symbol"].to_pylist(),
            bn_tbl["open_ts"].cast(pa.int64()).to_pylist(),
            bn_tbl["close"].to_pylist(),
            strict=True,
        ):
            bn_close_map.setdefault(str(s), {})[int(ts)] = float(c_px)

        for c_sym, rows_dict in sorted(k4h_map.items()):
            bn_dict = bn_close_map.get(c_sym)
            if not bn_dict:
                continue
            ratios = [
                bn_dict[ts] / r[3]
                for ts, r in rows_dict.items()
                if ts <= train_end_ms and ts in bn_dict and r[3] > 0.0
            ]
            if len(ratios) >= 10:
                med = float(np.median(ratios))
                if not (0.90 <= med <= 1.10):
                    msg = f"{c_sym}: median(P_bn/P_by)={med:.4f} (n={len(ratios)})"
                    parity_warnings.append(msg)
                    logger.warning("Price-parity warning: %s", msg)

    matched = len(set(tbl_k4h["symbol"].to_pylist()))
    return BybitDownloadSummary(
        binance_symbols_requested=len(canonical_symbols),
        bybit_symbols_matched=matched,
        klines_4h_rows=tbl_k4h.num_rows,
        mark_4h_rows=tbl_m4h.num_rows,
        funding_rows=tbl_fund.num_rows,
        aliased_symbols=aliased,
        closed_symbols_count=closed_count,
        parity_warnings=parity_warnings,
        tail_cutoff_utc=datetime.fromtimestamp(end_ms / 1000, tz=UTC).isoformat(),
    )
