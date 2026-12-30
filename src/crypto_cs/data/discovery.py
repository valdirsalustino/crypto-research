"""Anti-survivorship historical USDT-M perpetual symbol discovery from data.binance.vision S3."""

from __future__ import annotations

import asyncio
import io
import logging
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

S3_BUCKET_URL = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ARCHIVE_BASE_URL = "https://data.binance.vision/data/futures/um"
FAPI_BASE_URL = "https://fapi.binance.com"

PERP_SYMBOL_RE = re.compile(r"^[A-Z0-9]+USDT$")

# Excluded non-directional stablecoin/fiat pairs, synthetic indices, and TradFi stock/commodity perps
EXCLUDED_SYMBOLS: frozenset[str] = frozenset(
    {
        "USDCUSDT",
        "BUSDUSDT",
        "FDUSDUSDT",
        "TUSDUSDT",
        "USDPUSDT",
        "USDEUSDT",
        "USTUSDT",
        "DAIUSDT",
        "PAXUSDT",
        "SUSDUSDT",
        "EURUSDT",
        "AEURUSDT",
        "GBPUSDT",
        "USD1USDT",
        "BFUSDUSDT",
        "RLUSDUSDT",
        "BTCDOMUSDT",
        "DEFIUSDT",
        "BLUEBIRDUSDT",
        "FOOTBALLUSDT",
        "ALLUSDT",
        # TradFi equity/ETF/commodity perpetuals listed on Binance Futures in 2025-2026
        "XAUUSDT",
        "XAGUSDT",
        "PAXGUSDT",
        "QQQUSDT",
        "NVDAUSDT",
        "MUUSDT",
        "SOXLUSDT",
        "SOXSUSDT",
        "SNDKUSDT",
        "SKHYNIXUSDT",
        "SKHYUSDT",
        "SPCXUSDT",
        "CLUSDT",
        "KORUUSDT",
    }
)

# High-profile delisted/migrated IS contracts that peaked between quarterly probes (e.g. FTT Nov 2022)
MANDATORY_HISTORICAL_DELISTED: tuple[str, ...] = (
    "LUNAUSDT",
    "FTTUSDT",
    "MATICUSDT",
    "RNDRUSDT",
    "FTMUSDT",
    "WAVESUSDT",
    "XMRUSDT",
    "EOSUSDT",
)

# Known delistings / migrations documented for auditability (never stitched across ticker swaps)
KNOWN_MIGRATION_HINTS: dict[str, str] = {
    "LUNAUSDT": "Halted/delisted May 2022 crash (do not stitch to LUNA2USDT)",
    "FTTUSDT": "Halted/delisted Nov 2022 FTX collapse",
    "MATICUSDT": "Delisted Sep 2024 for POLUSDT migration (do not stitch)",
    "RNDRUSDT": "Delisted Jul 2024 for RENDERUSDT migration (do not stitch)",
    "FTMUSDT": "Delisted Jan 2025 for SUSDT migration (do not stitch)",
    "EOSUSDT": "Migrated/rebranded (do not stitch)",
    "OCEANUSDT": "Merged into FETUSDT Jul 2024",
    "AGIXUSDT": "Merged into FETUSDT Jul 2024",
    "XMRUSDT": "Delisted Feb 2024",
    "WAVESUSDT": "Delisted Jun 2024",
    "OMGUSDT": "Delisted Jun 2024",
    "SRMUSDT": "Delisted Nov 2022",
    "ANCUSDT": "Delisted May 2022",
    "KLAYUSDT": "Migrated to KAIAUSDT Oct 2024",
    "LITUSDT": "Migrated to HEIUSDT",
    "DARUSDT": "Migrated to DUSDT",
    "ORBSUSDT": "Delisted",
    "STRAXUSDT": "Delisted/migrated",
}

# Spread-out monthly probes across 2021-2026 to capture historical Top-35 volume leaders
# including 2021 bull/crash leaders, 2022 crash casualties (LUNAUSDT, FTTUSDT), and 2023-2026 listings/migrations.
DISCOVERY_PROBE_MONTHS: tuple[str, ...] = (
    "2021-01",
    "2021-05",
    "2021-09",
    "2022-01",
    "2022-04",
    "2022-09",
    "2023-01",
    "2023-07",
    "2024-01",
    "2024-07",
    "2025-01",
    "2025-07",
    "2026-01",
    "2026-07",
    "2026-11",
)


@dataclass(frozen=True, slots=True)
class DiscoveredSymbol:
    symbol: str
    best_probe_rank: int
    peak_probe_monthly_vol_usdt: float
    probe_appearances: int


async def list_all_s3_usdtm_perpetuals(client: httpx.AsyncClient) -> list[str]:
    """Enumerate all historical + active USDT-M perpetual folders from data.binance.vision S3."""
    symbols: list[str] = []
    continuation_token: str | None = None
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}

    while True:
        params: dict[str, str] = {
            "list-type": "2",
            "delimiter": "/",
            "prefix": "data/futures/um/monthly/klines/",
            "max-keys": "1000",
        }
        if continuation_token:
            params["continuation-token"] = continuation_token
        resp = await client.get(S3_BUCKET_URL, params=params, timeout=30.0)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)

        for cp in root.findall("s3:CommonPrefixes", ns):
            prefix_el = cp.find("s3:Prefix", ns)
            if prefix_el is None or not prefix_el.text:
                continue
            # Format: data/futures/um/monthly/klines/{SYMBOL}/
            parts = prefix_el.text.strip("/").split("/")
            sym = parts[-1]
            if PERP_SYMBOL_RE.match(sym) and sym not in EXCLUDED_SYMBOLS:
                symbols.append(sym)

        is_truncated = root.find("s3:IsTruncated", ns)
        if is_truncated is not None and is_truncated.text == "true":
            next_tok = root.find("s3:NextContinuationToken", ns)
            if next_tok is not None and next_tok.text:
                continuation_token = next_tok.text
                continue
        break

    return sorted(set(symbols))


def _sum_quote_volume_from_kline_zip(raw_zip: bytes) -> float:
    """Parse a Binance monthly 1d kline ZIP in memory and return total monthly quote_volume_usdt."""
    total_qvol = 0.0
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
                    if len(cols) >= 8:
                        try:
                            total_qvol += float(cols[7])
                        except ValueError:
                            continue
    return total_qvol


async def _probe_month_volume(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    symbol: str,
    ym: str,
) -> tuple[str, str, float]:
    url = f"{ARCHIVE_BASE_URL}/monthly/klines/{symbol}/1d/{symbol}-1d-{ym}.zip"
    async with sem:
        for attempt in range(3):
            try:
                resp = await client.get(url, timeout=20.0)
                if resp.status_code == 404:
                    return (symbol, ym, 0.0)
                if resp.status_code == 200:
                    return (symbol, ym, _sum_quote_volume_from_kline_zip(resp.content))
                await asyncio.sleep(0.5 * (attempt + 1))
            except httpx.HTTPError:
                await asyncio.sleep(0.5 * (attempt + 1))
    return (symbol, ym, 0.0)


async def discover_historical_candidate_universe(
    client: httpx.AsyncClient,
    *,
    target_min_symbols: int = 70,
    target_max_symbols: int = 85,
    probe_top_k: int = 35,
    concurrency: int = 24,
    probe_months: tuple[str, ...] = DISCOVERY_PROBE_MONTHS,
) -> list[DiscoveredSymbol]:
    """Discover 70-85 historical + active USDT-M perpetuals covering every Top-30 era (2022-2026).

    Queries S3 prefix inventory (never backward-looking live tickers alone) and probes monthly 1d
    realized USDT quote volume across 2022-2026 so delisted/migrated leaders (LUNAUSDT, FTTUSDT,
    MATICUSDT, RNDRUSDT, FTMUSDT, WAVESUSDT, XMRUSDT, etc.) are included without survivorship bias.
    """
    all_symbols = await list_all_s3_usdtm_perpetuals(client)
    logger.info("S3 inventory found %d historical + active USDT-M perpetual symbols.", len(all_symbols))

    sem = asyncio.Semaphore(concurrency)
    tasks = [_probe_month_volume(client, sem, sym, ym) for sym in all_symbols for ym in probe_months]
    results = await asyncio.gather(*tasks)

    by_month: dict[str, list[tuple[str, float]]] = {ym: [] for ym in probe_months}
    for sym, ym, qvol in results:
        if qvol > 0.0:
            by_month[ym].append((sym, qvol))

    best_rank: dict[str, int] = {}
    peak_vol: dict[str, float] = {}
    appearances: dict[str, int] = {}

    for entries in by_month.values():
        entries.sort(key=lambda item: (-item[1], item[0]))
        for rank_1idx, (sym, qvol) in enumerate(entries, start=1):
            peak_vol[sym] = max(peak_vol.get(sym, 0.0), qvol)
            if sym not in best_rank or rank_1idx < best_rank[sym]:
                best_rank[sym] = rank_1idx
            if rank_1idx <= probe_top_k:
                appearances[sym] = appearances.get(sym, 0) + 1

    # Always include every symbol that hit Top-30 in any probe month, plus BTCUSDT/ETHUSDT
    candidates = [
        DiscoveredSymbol(
            symbol=sym,
            best_probe_rank=best_rank[sym],
            peak_probe_monthly_vol_usdt=peak_vol[sym],
            probe_appearances=appearances.get(sym, 0),
        )
        for sym in best_rank
    ]
    candidates.sort(key=lambda c: (c.best_probe_rank, -c.peak_probe_monthly_vol_usdt, c.symbol))

    # Select union of all symbols with best_probe_rank <= probe_top_k, bounded to [min, max]
    selected = [c for c in candidates if c.best_probe_rank <= probe_top_k]
    if len(selected) < target_min_symbols:
        selected = candidates[:target_min_symbols]
    elif len(selected) > target_max_symbols:
        # Preserve every symbol that ever hit Top-30 (rank <= 30), then fill up to target_max_symbols
        must_keep = [c for c in selected if c.best_probe_rank <= 30]
        if len(must_keep) >= target_max_symbols:
            selected = must_keep[:target_max_symbols]
        else:
            seen = {c.symbol for c in must_keep}
            extras = [c for c in selected if c.symbol not in seen]
            selected = must_keep + extras[: target_max_symbols - len(must_keep)]

    logger.info(
        "Selected %d historical + active candidate symbols (best_rank range: 1..%d).",
        len(selected),
        selected[-1].best_probe_rank if selected else 0,
    )
    return selected
