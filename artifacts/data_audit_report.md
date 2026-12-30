# Binance USDT-M Public Dataset & Anti-Survivorship Audit

- **Generated (UTC):** `2026-12-30T14:41:54.624059+00:00`
- **Symbols Downloaded:** `97` (`75` entered Top-30 during `2022–2024` IS)
- **Delisted / Migrated Contracts Captured:** `10`
- **Curated Row Counts:** `klines_4h=906,363`, `klines_1d=151,043`, `mark_klines_4h=904,755`, `funding_rates=526,096`
- **Matched Binance Spot 4h:** `868,207` rows across `82` matched symbols (`4` with `1000x` bundle normalization)
- **Matched Bybit V5 Linear 4h:** `804,544` rows across `97` matched symbols (`11` `Closed` delisted contracts, `funding=477,792`)

## Survivorship & Delisting Caveats
- Candidate discovery enumerated **all historical + active S3 folders** on `data.binance.vision/data/futures/um/monthly/klines/` across 12 spread-out probe months (`2022-01` through `2026-11`), rather than querying today's live tickers.
- Ticker migrations (e.g., `MATICUSDT -> POLUSDT`, `RNDRUSDT -> RENDERUSDT`, `FTMUSDT -> SUSDT`) are **never stitched**; each contract trades causally until halt, triggering `FORCED_DELIST_SETTLEMENT` if held at delist.
- Residual caveat: If Binance fully purged an early delisted contract's S3 folder prior to snapshot date, it cannot be recovered from public `data.binance.vision` alone.

## Delisted / Migrated Contracts in Dataset

| Symbol | First Bar (UTC) | Last Decision (UTC) | Missing 4h Bars | Peak 30d Vol (USDT) | IS Top-30 Days | Note |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `LUNAUSDT` | `2021-01-28 04:00:00` | `2022-05-12 16:00:00` | 0 | $102.95B | 162 | Halted/delisted May 2022 crash (do not stitch to LUNA2USDT) |
| `FTMUSDT` | `2020-11-01 00:00:00` | `2025-01-06 12:00:00` | 0 | $54.57B | 776 | Delisted Jan 2025 for SUSDT migration (do not stitch) |
| `MATICUSDT` | `2020-11-01 00:00:00` | `2024-09-04 12:00:00` | 0 | $60.37B | 959 | Delisted Sep 2024 for POLUSDT migration (do not stitch) |
| `EOSUSDT` | `2020-11-01 00:00:00` | `2025-05-21 12:00:00` | 0 | $60.95B | 501 | Migrated/rebranded (do not stitch) |
| `WAVESUSDT` | `2020-11-01 00:00:00` | `2024-06-11 12:00:00` | 0 | $28.59B | 277 | Delisted Jun 2024 |
| `PNUTUSDT` | `2024-11-11 12:00:00` | `2026-12-01 00:00:00` | 0 | $50.37B | 49 |  |
| `RNDRUSDT` | `2023-02-03 00:00:00` | `2024-07-16 12:00:00` | 0 | $10.10B | 121 | Delisted Jul 2024 for RENDERUSDT migration (do not stitch) |
| `FTTUSDT` | `2022-04-15 00:00:00` | `2022-11-14 08:00:00` | 0 | $15.67B | 33 | Halted/delisted Nov 2022 FTX collapse |
| `STMXUSDT` | `2021-03-22 04:00:00` | `2025-02-21 12:00:00` | 0 | $9.91B | 116 |  |
| `MKRUSDT` | `2020-11-01 00:00:00` | `2025-09-08 12:00:00` | 0 | $10.02B | 157 |  |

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
| `BTCUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 1 | 1097 | $868.62B |
| `ETHUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 1 | 1097 | $825.79B |
| `DOGEUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 1097 | $210.63B |
| `XRPUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 1097 | $198.18B |
| `SOLUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 1097 | $193.95B |
| `1000SHIBUSDT` | `2021-05-10` | `2026-12-30` | no | 0 | 3 | 993 | $151.97B |
| `GMTUSDT` | `2022-03-15` | `2026-12-30` | no | 0 | 3 | 526 | $125.60B |
| `BNBUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 1097 | $120.63B |
| `LUNAUSDT` | `2021-01-28` | `2022-05-12` | YES | 0 | 3 | 162 | $102.95B |
| `SANDUSDT` | `2021-01-25` | `2026-12-30` | no | 0 | 3 | 554 | $94.15B |
| `1000PEPEUSDT` | `2023-05-05` | `2026-12-30` | no | 0 | 3 | 553 | $89.70B |
| `ETCUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 807 | $86.83B |
| `ZECUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 28 | $81.82B |
| `ADAUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 1097 | $79.56B |
| `AXSUSDT` | `2020-11-20` | `2026-12-30` | no | 0 | 3 | 441 | $78.43B |
| `GALAUSDT` | `2021-09-18` | `2026-12-30` | no | 0 | 3 | 638 | $65.18B |
| `APTUSDT` | `2022-10-19` | `2026-12-30` | no | 0 | 3 | 622 | $61.50B |
| `BCHUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 593 | $58.93B |
| `FTMUSDT` | `2020-11-01` | `2025-01-06` | YES | 0 | 3 | 776 | $54.57B |
| `ARBUSDT` | `2023-03-23` | `2026-12-30` | no | 0 | 3 | 486 | $43.11B |
| `FILUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 918 | $35.52B |
| `TRBUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 355 | $30.89B |
| `LINKUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 3 | 1089 | $29.90B |
| `OPUSDT` | `2022-06-01` | `2026-12-30` | no | 0 | 3 | 738 | $24.05B |
| `TRUMPUSDT` | `2025-01-18` | `2026-12-30` | no | 0 | 4 | 0 | $128.24B |
| `APEUSDT` | `2022-03-17` | `2026-12-30` | no | 0 | 4 | 640 | $92.24B |
| `MANAUSDT` | `2021-03-15` | `2026-12-30` | no | 0 | 4 | 292 | $82.77B |
| `MATICUSDT` | `2020-11-01` | `2024-09-04` | YES | 0 | 4 | 959 | $60.37B |
| `ORDIUSDT` | `2023-11-07` | `2026-12-30` | no | 0 | 4 | 418 | $48.85B |
| `HYPEUSDT` | `2025-05-30` | `2026-12-30` | no | 0 | 4 | 0 | $48.76B |
| `NOTUSDT` | `2024-05-16` | `2026-12-30` | no | 0 | 4 | 167 | $47.81B |
| `LTCUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 4 | 922 | $47.33B |
| `AVAXUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 4 | 1083 | $44.74B |
| `ZILUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 4 | 105 | $44.47B |
| `SUIUSDT` | `2023-05-03` | `2026-12-30` | no | 0 | 4 | 497 | $43.92B |
| `WLDUSDT` | `2023-07-24` | `2026-12-30` | no | 0 | 4 | 489 | $42.03B |
| `1000LUNCUSDT` | `2022-09-09` | `2026-12-30` | no | 0 | 4 | 167 | $18.20B |
| `BANKUSDT` | `2025-04-18` | `2026-12-30` | no | 0 | 4 | 0 | $16.85B |
| `SNXXUSDT` | `2026-07-09` | `2026-12-30` | no | 0 | 4 | 0 | $16.40B |
| `EOSUSDT` | `2020-11-01` | `2025-05-21` | YES | 0 | 5 | 501 | $60.95B |
| `NEARUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 5 | 925 | $37.98B |
| `WIFUSDT` | `2024-01-18` | `2026-12-30` | no | 0 | 5 | 326 | $37.57B |
| `ENAUSDT` | `2024-04-02` | `2026-12-30` | no | 0 | 5 | 262 | $37.34B |
| `ATOMUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 5 | 566 | $36.75B |
| `ANTUSDT` | `2021-12-27` | `2026-12-30` | no | 5759 | 5 | 0 | $33.02B |
| `RIVERUSDT` | `2025-10-17` | `2026-12-30` | no | 0 | 5 | 0 | $31.03B |
| `WAVESUSDT` | `2020-11-01` | `2024-06-11` | YES | 0 | 5 | 277 | $28.59B |
| `CHZUSDT` | `2021-01-21` | `2026-12-30` | no | 0 | 5 | 236 | $23.22B |
| `YFIUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 5 | 51 | $11.18B |
| `DOTUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 6 | 889 | $40.09B |
| `XLMUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 6 | 137 | $38.42B |
| `BOMEUSDT` | `2024-03-16` | `2026-12-30` | no | 0 | 6 | 258 | $29.70B |
| `PEOPLEUSDT` | `2021-12-24` | `2026-12-30` | no | 0 | 6 | 388 | $29.55B |
| `PIPPINUSDT` | `2025-01-24` | `2026-12-30` | no | 0 | 6 | 0 | $24.96B |
| `EVAAUSDT` | `2025-10-03` | `2026-12-30` | no | 0 | 6 | 0 | $20.57B |
| `LABUSDT` | `2025-10-17` | `2026-12-30` | no | 0 | 6 | 0 | $20.50B |
| `1000SATSUSDT` | `2023-12-12` | `2026-12-30` | no | 0 | 6 | 230 | $15.13B |
| `PNUTUSDT` | `2024-11-11` | `2026-12-01` | YES | 0 | 7 | 49 | $50.37B |
| `TRXUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 7 | 199 | $32.31B |
| `PUMPUSDT` | `2025-04-12` | `2026-12-30` | no | 160 | 7 | 0 | $23.05B |
| `1000BONKUSDT` | `2023-11-22` | `2026-12-30` | no | 0 | 7 | 304 | $23.01B |
| `FARTCOINUSDT` | `2024-12-20` | `2026-12-30` | no | 0 | 7 | 0 | $22.89B |
| `TIAUSDT` | `2023-10-31` | `2026-12-30` | no | 0 | 7 | 323 | $20.92B |
| `SEIUSDT` | `2023-08-17` | `2026-12-30` | no | 0 | 7 | 210 | $18.52B |
| `SUSHIUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 7 | 165 | $16.44B |
| `BZUSDT` | `2026-04-01` | `2026-12-30` | no | 0 | 7 | 0 | $15.99B |
| `UMAUSDT` | `2023-05-10` | `2026-12-30` | no | 0 | 7 | 50 | $14.00B |
| `PENGUUSDT` | `2024-12-17` | `2026-12-30` | no | 0 | 8 | 0 | $24.50B |
| `COMPUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 8 | 90 | $16.61B |
| `ZROUSDT` | `2024-06-20` | `2026-12-30` | no | 0 | 8 | 86 | $15.96B |
| `RNDRUSDT` | `2023-02-03` | `2024-07-16` | YES | 0 | 8 | 121 | $10.10B |
| `AKEUSDT` | `2025-09-26` | `2026-12-30` | no | 0 | 8 | 0 | $9.99B |
| `DYDXUSDT` | `2021-09-10` | `2026-12-30` | no | 0 | 9 | 545 | $25.85B |
| `FTTUSDT` | `2022-04-15` | `2022-11-14` | YES | 0 | 9 | 33 | $15.67B |
| `UNIUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 9 | 121 | $14.79B |
| `MTLUSDT` | `2021-03-31` | `2026-12-30` | no | 0 | 9 | 128 | $12.61B |
| `LUNA2USDT` | `2022-09-10` | `2026-12-30` | no | 0 | 9 | 58 | $11.08B |
| `AAVEUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 10 | 273 | $16.48B |
| `KNCUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 10 | 152 | $15.32B |
| `CRVUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 10 | 583 | $13.85B |
| `DASHUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 10 | 0 | $10.97B |
| `MEWUSDT` | `2024-06-17` | `2026-12-30` | no | 0 | 10 | 91 | $10.82B |
| `STMXUSDT` | `2021-03-22` | `2025-02-21` | YES | 0 | 10 | 116 | $9.91B |
| `DRAMUSDT` | `2026-05-18` | `2026-12-30` | no | 0 | 10 | 0 | $8.02B |
| `HBARUSDT` | `2021-03-17` | `2026-12-30` | no | 0 | 11 | 106 | $28.29B |
| `RVNUSDT` | `2021-02-23` | `2026-12-30` | no | 0 | 12 | 40 | $10.76B |
| `MKRUSDT` | `2020-11-01` | `2025-09-08` | YES | 0 | 12 | 157 | $10.02B |
| `MSTRUSDT` | `2026-02-09` | `2026-12-30` | no | 0 | 12 | 0 | $7.88B |
| `DEXEUSDT` | `2024-12-24` | `2026-12-30` | no | 0 | 12 | 0 | $6.98B |
| `INTCUSDT` | `2026-02-02` | `2026-12-30` | no | 0 | 13 | 0 | $8.61B |
| `VETUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 14 | 16 | $18.52B |
| `GOOGLUSDT` | `2026-03-26` | `2026-12-30` | no | 0 | 14 | 0 | $8.53B |
| `EWYUSDT` | `2026-03-16` | `2026-12-30` | no | 0 | 14 | 0 | $6.60B |
| `XTZUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 15 | 59 | $20.73B |
| `HYPERUSDT` | `2025-04-22` | `2026-12-30` | no | 0 | 15 | 0 | $13.25B |
| `XMRUSDT` | `2020-11-01` | `2026-12-30` | no | 0 | 16 | 10 | $6.49B |
| `ONEUSDT` | `2021-03-18` | `2026-12-30` | no | 0 | 19 | 82 | $13.30B |
