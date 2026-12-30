# Binance USDT-M Public Dataset & Anti-Survivorship Audit

- **Generated (UTC):** `2026-12-30T00:20:24.891762+00:00`
- **Symbols Downloaded:** `74` (`65` entered Top-30 during `2022–2024` IS)
- **Delisted / Migrated Contracts Captured:** `10`
- **Curated Row Counts:** `klines_4h=650,633`, `klines_1d=108,456`, `mark_klines_4h=649,932`, `funding_rates=383,719`

## Survivorship & Delisting Caveats
- Candidate discovery enumerated **all historical + active S3 folders** on `data.binance.vision/data/futures/um/monthly/klines/` across 12 spread-out probe months (`2022-01` through `2026-11`), rather than querying today's live tickers.
- Ticker migrations (e.g., `MATICUSDT -> POLUSDT`, `RNDRUSDT -> RENDERUSDT`, `FTMUSDT -> SUSDT`) are **never stitched**; each contract trades causally until halt, triggering `FORCED_DELIST_SETTLEMENT` if held at delist.
- Residual caveat: If Binance fully purged an early delisted contract's S3 folder prior to snapshot date, it cannot be recovered from public `data.binance.vision` alone.

## Delisted / Migrated Contracts in Dataset

| Symbol | First Bar (UTC) | Last Decision (UTC) | Missing 4h Bars | Peak 30d Vol (USDT) | IS Top-30 Days | Note |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `LUNAUSDT` | `2021-12-01 00:00:00` | `2022-05-12 16:00:00` | 0 | $102.95B | 162 | Halted/delisted May 2022 crash (do not stitch to LUNA2USDT) |
| `FTMUSDT` | `2021-12-01 00:00:00` | `2025-01-06 12:00:00` | 0 | $54.57B | 899 | Delisted Jan 2025 for SUSDT migration (do not stitch) |
| `MATICUSDT` | `2021-12-01 00:00:00` | `2024-09-04 12:00:00` | 0 | $41.11B | 995 | Delisted Sep 2024 for POLUSDT migration (do not stitch) |
| `WAVESUSDT` | `2021-12-01 00:00:00` | `2024-06-11 12:00:00` | 0 | $28.59B | 364 | Delisted Jun 2024 |
| `EOSUSDT` | `2021-12-01 00:00:00` | `2025-05-21 12:00:00` | 0 | $22.11B | 644 | Migrated/rebranded (do not stitch) |
| `PNUTUSDT` | `2024-11-11 12:00:00` | `2026-12-01 00:00:00` | 0 | $50.37B | 49 |  |
| `RNDRUSDT` | `2023-02-03 00:00:00` | `2024-07-16 12:00:00` | 0 | $10.10B | 203 | Delisted Jul 2024 for RENDERUSDT migration (do not stitch) |
| `FTTUSDT` | `2022-04-15 00:00:00` | `2022-11-14 08:00:00` | 0 | $15.67B | 33 | Halted/delisted Nov 2022 FTX collapse |
| `STMXUSDT` | `2021-12-01 00:00:00` | `2025-02-21 12:00:00` | 0 | $9.91B | 128 |  |
| `MKRUSDT` | `2021-12-01 00:00:00` | `2025-09-08 12:00:00` | 0 | $9.24B | 186 |  |

## Live Binance Exchange Filters Sample (`$800` Sizing Reference)

| Symbol | Qty Step Size | Exchange Min Notional (USDT) | Tier-1 MMR | Status |
| :--- | ---: | ---: | ---: | :--- |
| `BTCUSDT` | `0.001` | `$50.00` | `2.50%` | `TRADING` |
| `ETHUSDT` | `0.001` | `$20.00` | `2.50%` | `TRADING` |
| `SOLUSDT` | `0.01` | `$5.00` | `2.50%` | `TRADING` |
| `BNBUSDT` | `0.01` | `$5.00` | `2.50%` | `TRADING` |
| `XRPUSDT` | `0.1` | `$5.00` | `2.50%` | `TRADING` |
| `DOGEUSDT` | `1.0` | `$5.00` | `2.50%` | `TRADING` |

## Full Per-Symbol Coverage Table

| Symbol | First Bar (UTC) | Last Decision (UTC) | Delisted | Missing 4h | Min 30d Rank | IS Top-30 Days | Peak 30d Vol (B) |
| :--- | :--- | :--- | :---: | ---: | ---: | ---: | ---: |
| `BTCUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 1 | 1097 | $868.62B |
| `ETHUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 1 | 1097 | $825.79B |
| `DOGEUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 1097 | $210.63B |
| `XRPUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 1097 | $198.18B |
| `SOLUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 1097 | $193.95B |
| `GMTUSDT` | `2022-03-15` | `2026-12-30` | no | 0 | 3 | 582 | $125.60B |
| `LUNAUSDT` | `2021-12-01` | `2022-05-12` | YES | 0 | 3 | 162 | $102.95B |
| `1000PEPEUSDT` | `2023-05-05` | `2026-12-30` | no | 0 | 3 | 563 | $89.70B |
| `ZECUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 82 | $81.82B |
| `BNBUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 1097 | $74.44B |
| `APTUSDT` | `2022-10-19` | `2026-12-30` | no | 0 | 3 | 668 | $61.50B |
| `BCHUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 957 | $58.93B |
| `ETCUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 933 | $58.86B |
| `FTMUSDT` | `2021-12-01` | `2025-01-06` | YES | 0 | 3 | 899 | $54.57B |
| `GALAUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 723 | $45.82B |
| `ARBUSDT` | `2023-03-23` | `2026-12-30` | no | 0 | 3 | 539 | $43.11B |
| `TRBUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 3 | 402 | $30.89B |
| `OPUSDT` | `2022-06-01` | `2026-12-30` | no | 0 | 3 | 839 | $24.05B |
| `TRUMPUSDT` | `2025-01-18` | `2026-12-30` | no | 0 | 4 | 0 | $128.24B |
| `APEUSDT` | `2022-03-17` | `2026-12-30` | no | 0 | 4 | 694 | $92.24B |
| `ORDIUSDT` | `2023-11-07` | `2026-12-30` | no | 0 | 4 | 419 | $48.85B |
| `HYPEUSDT` | `2025-05-30` | `2026-12-30` | no | 0 | 4 | 0 | $48.76B |
| `NOTUSDT` | `2024-05-16` | `2026-12-30` | no | 0 | 4 | 170 | $47.81B |
| `ZILUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 4 | 141 | $44.47B |
| `SUIUSDT` | `2023-05-03` | `2026-12-30` | no | 0 | 4 | 532 | $43.92B |
| `WLDUSDT` | `2023-07-24` | `2026-12-30` | no | 0 | 4 | 492 | $42.03B |
| `MATICUSDT` | `2021-12-01` | `2024-09-04` | YES | 0 | 4 | 995 | $41.11B |
| `SANDUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 4 | 591 | $40.91B |
| `1000LUNCUSDT` | `2022-09-09` | `2026-12-30` | no | 0 | 4 | 241 | $18.20B |
| `BANKUSDT` | `2025-04-18` | `2026-12-30` | no | 0 | 4 | 0 | $16.85B |
| `1000SHIBUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 5 | 1039 | $59.03B |
| `ADAUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 5 | 1097 | $43.25B |
| `NEARUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 5 | 976 | $37.98B |
| `WIFUSDT` | `2024-01-18` | `2026-12-30` | no | 0 | 5 | 327 | $37.57B |
| `ENAUSDT` | `2024-04-02` | `2026-12-30` | no | 0 | 5 | 269 | $37.34B |
| `ATOMUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 5 | 659 | $36.75B |
| `AVAXUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 5 | 1097 | $33.04B |
| `RIVERUSDT` | `2025-10-17` | `2026-12-30` | no | 0 | 5 | 0 | $31.03B |
| `LINKUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 5 | 1097 | $29.90B |
| `WAVESUSDT` | `2021-12-01` | `2024-06-11` | YES | 0 | 5 | 364 | $28.59B |
| `LTCUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 5 | 1051 | $24.87B |
| `EOSUSDT` | `2021-12-01` | `2025-05-21` | YES | 0 | 5 | 644 | $22.11B |
| `PEOPLEUSDT` | `2021-12-24` | `2026-12-30` | no | 0 | 6 | 483 | $29.55B |
| `CHZUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 6 | 292 | $23.22B |
| `LABUSDT` | `2025-10-17` | `2026-12-30` | no | 0 | 6 | 0 | $20.50B |
| `1000SATSUSDT` | `2023-12-12` | `2026-12-30` | no | 0 | 6 | 239 | $15.13B |
| `PNUTUSDT` | `2024-11-11` | `2026-12-01` | YES | 0 | 7 | 49 | $50.37B |
| `PUMPUSDT` | `2025-04-12` | `2026-12-30` | no | 160 | 7 | 0 | $23.05B |
| `1000BONKUSDT` | `2023-11-22` | `2026-12-30` | no | 0 | 7 | 341 | $23.01B |
| `FARTCOINUSDT` | `2024-12-20` | `2026-12-30` | no | 0 | 7 | 0 | $22.89B |
| `TIAUSDT` | `2023-10-31` | `2026-12-30` | no | 0 | 7 | 344 | $20.92B |
| `SEIUSDT` | `2023-08-17` | `2026-12-30` | no | 0 | 7 | 237 | $18.52B |
| `AXSUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 7 | 527 | $14.65B |
| `UMAUSDT` | `2023-05-10` | `2026-12-30` | no | 0 | 7 | 62 | $14.00B |
| `XLMUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 8 | 214 | $38.42B |
| `PENGUUSDT` | `2024-12-17` | `2026-12-30` | no | 0 | 8 | 0 | $24.50B |
| `COMPUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 8 | 113 | $16.61B |
| `ZROUSDT` | `2024-06-20` | `2026-12-30` | no | 0 | 8 | 112 | $15.96B |
| `RNDRUSDT` | `2023-02-03` | `2024-07-16` | YES | 0 | 8 | 203 | $10.10B |
| `FTTUSDT` | `2022-04-15` | `2022-11-14` | YES | 0 | 9 | 33 | $15.67B |
| `UNIUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 9 | 355 | $14.29B |
| `MTLUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 9 | 178 | $12.61B |
| `LUNA2USDT` | `2022-09-10` | `2026-12-30` | no | 0 | 9 | 72 | $11.08B |
| `MANAUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 10 | 379 | $23.52B |
| `KNCUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 10 | 249 | $15.32B |
| `DASHUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 10 | 5 | $10.97B |
| `MEWUSDT` | `2024-06-17` | `2026-12-30` | no | 0 | 10 | 104 | $10.82B |
| `STMXUSDT` | `2021-12-01` | `2025-02-21` | YES | 0 | 10 | 128 | $9.91B |
| `MKRUSDT` | `2021-12-01` | `2025-09-08` | YES | 0 | 11 | 186 | $9.24B |
| `DOTUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 12 | 982 | $20.33B |
| `RVNUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 12 | 62 | $10.76B |
| `HYPERUSDT` | `2025-04-22` | `2026-12-30` | no | 0 | 14 | 0 | $13.25B |
| `XMRUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 16 | 49 | $6.49B |
| `ONEUSDT` | `2021-12-01` | `2026-12-30` | no | 0 | 19 | 86 | $13.30B |
