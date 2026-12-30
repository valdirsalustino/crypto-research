# Crypto Perpetuals & Market-Neutral Quantitative Research Engine (`crypto-cs`)

> **LLM / Agent Context Notice — Read This File First:**
> This `README.md` is the canonical institutional memory for this repository. Before proposing new strategies, editing configs, running backtests, or committing code, read **Sections 3–8** below so you do **not** repeat already-falsified hypotheses, violate the **3-Stage Temporal Vault** disclosure, hit known Binance/Bybit data quirks, or breach **Security by Design**.

---

## 1. Mission, Capital & Venue Physics

Standalone, 100% deterministic, zero-LLM-cost (`$0`) Python quantitative research and backtesting engine built for **small retail capital (`$800 USD`)** across three strictly modeled market-neutral architectures:

1. **Waves 1–3 — Cross-Sectional USDT-M Perpetuals (`configs/venues/binance_usdtm.toml`):** `1.0x` gross (`$400` Long Top-10 + `$400` Short Bottom-10, inverse-vol water-fill capped at `15%`/side, `5 bps` taker + `3 bps` slippage = `8 bps`/side baseline, `16 bps`/side `2x` stress). *Live Binance lot filters now **ON** by default.*
2. **Wave 4 — Segregated Two-Wallet Same-Asset Spot-vs-Perp Cash-and-Carry (`configs/venues/binance_spot_perp.toml`):** Models Binance Regular Tier **without** institutional Portfolio Margin (`L_perp = 2.5x`, max `71.4%` deployed = `~$571` Long Spot + `-$571` Short Perp backed by `~$229` Futures USDT margin; `0.22` margin-trim floor; exact `lcm` common-lattice `q_spot == -q_perp` quantization; `42 bps` RT baseline / `84 bps` RT `2x` stress / `35 bps` RT blended BNB).
3. **Wave 5 — Split-Collateral Cross-Exchange Perp Funding Arbitrage (`configs/venues/binance_bybit_perps.toml`):** `$400` Binance USDT-M + `$400` Bybit Linear (`L_venue = 1.5x`, max `$600` matched pair notional; independent per-venue intra-bar Mark-Price liquidation checks; `in_transit_usd` escrow transfers with `4h` cooldown and `$1.00` / `$2.00` flat on-chain fees; causal `6-sigma` tail-squeeze vol cap; `$5M/day` dual-venue liquidity floor; `150 bps` entry / `300 bps` emergency de-peg circuit breakers; `33 bps` RT baseline / `66 bps` RT `2x` stress / `24.5 bps` RT blended).

### Core Accounting & Execution Invariants
- **Exact `4h` Master Clock:** Signals computed strictly on completed bar `t` (`decision_ts <= T`); orders execute at bar `t+1` `open` ± slippage **after** `T` funding settles on prior positions.
- **Exact 4-Term Telescoping Identity (`< 1e-9`–`1e-10` USD every bar):** `net_pnl == price_pnl + funding_pnl - fee_cost - slippage_cost` *(in Wave 5, on-chain transfer fees are folded into `fee_cost` and also reported separately)*.
- **Small-Wallet Rules:** `$10` minimum new-entry notional, `$10` active-leg rebalance deadband, `reduceOnly=True` full-exit exemption, and live exchange lot/step quantization (`BTCUSDT` `stepSize = 0.001` [`~$65–$105`], `ETHUSDT` Binance `$20` / Bybit `0.01` step, alts `$5`).
- **Mandatory Counterfactuals:** Every strategy evaluation runs Baseline, **`2x` Friction Stress**, **`0`-Funding Ablation**, **`+4h` Execution Lag**, **Inverted/Worst-Direction Placebo**, and **5-Seed Random Placebo** — plus `DSR` multiple-testing adjustment across both family (`M_family`) and cumulative global trials (`M_global`).

---

## 2. Runtime Environment, Architecture & Commands

- **Runtime:** WSL2 Ubuntu Python `3.12` (`.venv/bin/python`, managed with `uv`).
- **Verification Status:** **`65/65` `pytest` unit & invariant tests passing** (`ruff check src tests` clean, `0` warnings), covering legacy Vault Lock + **double-locked 3-Stage Temporal Vault**, Spot `2025+` microsecond & `1000x` normalization, Bybit `10000SATS` (`0.1x`) & `SHIB1000` (`1.0x`) mapping, `8h` funding-cycle alignment guard, segregated two-wallet & split-collateral liquidation audits, `in_transit_usd` escrow accounting, asymmetric single-venue delist settlement, de-peg circuit breakers, bitwise truncation invariance under `100x` future spikes, strictly causal `+15s` `5m` OI lag & Spot-anchored Pepperstone MT5 fill physics, and exact PnL telescoping identities.

```bash
# Environment & verification (run inside WSL2 Ubuntu)
uv sync --python /usr/bin/python3.12
.venv/bin/pytest -v
.venv/bin/ruff check src tests

# Zero-API-key public data ingestion (2020-11 -> latest closed UTC 4h bar)
.venv/bin/crypto-cs download --start-ym 2020-11 --min-symbols 70 --max-symbols 95 --concurrency 32 --refresh-discovery
.venv/bin/crypto-cs download-premium --start-ym 2020-11 --concurrency 32
.venv/bin/crypto-cs download-spot --start-ym 2020-11 --concurrency 32
.venv/bin/crypto-cs download-bybit --start-ym 2020-11 --concurrency 12
.venv/bin/crypto-cs audit-data

# Legacy Waves 1-3 (IS 2022-2024 only; OOS vault locked)
.venv/bin/crypto-cs run-is --wave-config configs/preregistered_wave1.toml
.venv/bin/crypto-cs run-is --wave-config configs/preregistered_wave2.toml
.venv/bin/crypto-cs run-is --wave-config configs/preregistered_wave3.toml

# Wave 4 Spot-vs-Perp Cash-and-Carry (3-Stage Vault: Train -> Validation -> Holdout)
.venv/bin/crypto-cs run-spot-perp-train --venue-config configs/venues/binance_spot_perp.toml --wave-config configs/preregistered_wave4_spot_perp.toml
.venv/bin/crypto-cs unlock-spot-perp-validation --strategy-id w4_sp_majors_btc_eth_k2 --allow-vault-validation
.venv/bin/crypto-cs unlock-spot-perp-holdout --strategy-id w4_sp_majors_btc_eth_k2 --allow-vault-holdout

# Wave 5 Cross-Venue Perp Funding Arbitrage (Binance USDT-M vs Bybit Linear; Train only unless certified)
.venv/bin/crypto-cs run-cross-venue-train --venue-config configs/venues/binance_bybit_perps.toml --wave-config configs/preregistered_wave5_cross_venue.toml

# Priority 3 & 4 — Single-Asset BTCUSDT 5m OI + 1m Spot/Perp Pepperstone MT5 Tier-1 Screens (Train only unless certified)
.venv/bin/crypto-cs download-p3 --start-date 2021-11-01 --end-date 2026-12-25 --concurrency 48
.venv/bin/crypto-cs run-p3-train --wave-config configs/preregistered_p3_oiflush.toml
.venv/bin/crypto-cs run-p4-train --wave-config configs/preregistered_p4_oimom.toml
```

### Repository Map
- `configs/venues/` — `binance_usdtm.toml`, `binance_spot_perp.toml`, `binance_bybit_perps.toml`.
- `configs/` — Frozen pre-registered wave tables: `preregistered_wave{1,2,3}.toml`, `preregistered_wave4_spot_perp.toml`, `preregistered_wave5_cross_venue.toml`, `preregistered_p3_oiflush.toml`, `preregistered_p4_oimom.toml`.
- `src/crypto_cs/vault.py` — Hard Temporal Vault firewalls (`VaultLockError`, `VaultToken`, legacy IS/OOS lock + double-locked **3-Stage Vault**: `Train <= 2024-01-01`, `Validation <= 2025-07-01`, `Holdout > 2025-07-01`, SHA-256 codebase hash, append-only `artifacts/vault_access_audit.jsonl`).
- `src/crypto_cs/data/` — `discovery.py`, `downloader.py` (Binance Perp + Premium), `spot_downloader.py` (Binance Spot `4h`), `bybit_downloader.py` (Bybit V5 Linear `Trading` + `Closed`), `oiflush_downloader.py` (`BTCUSDT` `5m` daily/metrics OI + `1m` Spot/Perp/Premium), `schemas.py`, `portal.py` (`AlignedPanel`, `SpotPerpAlignedPanel`, `CrossVenueAlignedPanel`), `universe.py`.
- `src/crypto_cs/engine/` — `simulator.py`, `spot_perp_simulator.py`, `cross_venue_simulator.py`, `oiflush_simulator.py`, `oimom_simulator.py`, `weights.py`, `rebalance.py`, `accounting.py`.
- `src/crypto_cs/strategies/` — Waves 1–3 cross-sectional modules + `spot_perp_carry.py` + `cross_venue_carry.py` + `placebos.py`.
- `src/crypto_cs/evaluation/` — `metrics.py` (Sharpe, Daily PF, `4h` MaxDD, Newey-West HAC `t`, DSR), `gates.py` (`evaluate_is_gates`, `evaluate_spot_perp_gates`, `evaluate_cross_venue_gates`), `reporting.py`.
- `artifacts/` — Saved Markdown/JSON scorecards, gate certificates (`train_gate_certificate.json`, `validation_gate_certificate.json`), `data_audit_report.md`, and append-only `vault_access_audit.jsonl`.

---

## 3. Local Parquet Data Lake & Verified Exchange Quirks

Local gitignored Parquet lake (`data/curated/`, `data/metadata/`, `data/raw_zips/`, `data/raw_bybit/`) spans **`2020-11-01 → 2026-12-30 UTC`**:
- **Binance USDT-M Perps (`97` historical + active crypto symbols, `10` delisted/migrated):** `klines_4h.parquet` (`906,363` rows), `klines_1d.parquet` (`151,043` rows), `mark_klines_4h.parquet` (`904,755` rows), `premium_klines_4h.parquet`, `funding_rates.parquet` (`526,096` rows).
- **Binance Spot (`82` matched symbols, `4` with `1000x` bundle map):** `spot_klines_4h.parquet` (`868,207` rows, `0` price-parity anomalies across all `69` Train pairs), `spot_exchange_filters.parquet`.
- **Bybit V5 Linear (`97/97` matched symbols, `11` `Closed` delisted contracts):** `bybit_klines_4h.parquet` (`804,544` rows), `bybit_mark_klines_4h.parquet` (`804,560` rows), `bybit_funding_rates.parquet` (`477,792` rows, **`0` Train price-parity warnings**), `bybit_exchange_filters.parquet`.
- **Single-Asset `BTCUSDT` High-Resolution Dataset (`2021-11-01 → 2026-12-25 UTC`, `data/curated/p3_oiflush/BTCUSDT/`):** `metrics_5m.parquet` (`541,531` rows, **`0` missing days**, base-BTC `sum_open_interest` + L/S & taker ratios), `perp_1m.parquet` (`2,708,640` rows), `spot_1m.parquet` (`2,708,560` rows), `premium_1m.parquet` (`2,704,254` rows).

### Verified Data Quirks (Already Handled — Do Not Re-Discover)
1. **Anti-Survivorship Delisted Contracts (`10` Binance / `11` Bybit `Closed`):** `LUNAUSDT` (halted `2022-05-12`; never stitched to `LUNA2USDT` on either Binance or Bybit), `FTTUSDT` (`2022-11-14`), `WAVESUSDT` (`2024-06-11`; remained `Trading` on Bybit), `XMRUSDT` (delisted Binance `2024-02`; remained `Trading` on Bybit), `RNDRUSDT` (`2024-07-16`), `MATICUSDT` (`2024-09-04`), `FTMUSDT` (`2025-01-06`), `STMXUSDT` (`2025-02-21`), `EOSUSDT` (`2025-05-21`), `MKRUSDT` (`2025-09-08`), `PNUTUSDT` (`2026-12-01`).
2. **Binance Post-Delisting Zombie Candles:** `data.binance.vision` emits flat zero-trade candles (`trade_count == 0`) post-delisting; `is_tradable_bar()` strictly requires `trade_count > 0`.
3. **`2022-02` & `2022-04` Monthly Archive Bug:** Interior missing bars auto-patched from `daily/` ZIPs.
4. **TradFi Perps Excluded:** Equity/commodity perps (`XAU`, `XAG`, `PAXG`, `QQQ`, `NVDA`, `MU`, `SOXL`, `SOXS`, `SNDK`, `SKHYNIX`, `SPCX`, `CL`, `KORU`) excluded via `EXCLUDED_SYMBOLS`.
5. **Earliest Viable USDT-M History (`2021-01`, NOT `2018–2020`):** `< 15` major USDT-M contracts existed before `2021-01`.
6. **Funding-Rate Deadzone Clamp:** Binance clamps settled `fundingRate` to `+0.01%/8h` (`+10.95%` APR) whenever perp-spot premium lies inside `[-0.04%, +0.06%]`.
7. **Binance Spot `2025-01+` Microsecond Timestamps:** Public Spot archives switched from 13-digit milliseconds to 16-digit microseconds in `2025-01`; `spot_downloader.py` auto-converts (`raw_ts >= 1e14 -> raw_ts // 1000`).
8. **Contract-Multiplier & Ticker Aliases:**
   - Binance Spot vs Perp: `1000SHIBUSDT`, `1000PEPEUSDT`, `1000BONKUSDT`, `1000LUNCUSDT` normalized via `base_multiplier = 1000.0` (`1000SATSUSDT` is native `1.0` on Spot).
   - Bybit V5 vs Binance Perp: `1000SHIBUSDT ↔ SHIB1000USDT` (`base_multiplier = 1.0`) and **`1000SATSUSDT ↔ 10000SATSUSDT` (`base_multiplier = 0.1`)**.
9. **Bybit V5 Historical Metadata & API Limits:** Querying `/v5/market/instruments-info?category=linear` with **both** `status=Trading` and `status=Closed` (`nextPageCursor`) yields official historical filters for delisted pairs. Hyperliquid only launched `2023-05` (no `2021–2023` `4h` candles), and OKX V5 does not serve `2021` funding history.
10. **Open Interest `metrics` Format & Anti-Collinearity:** `futures/um/monthly/metrics` returns `404` on `data.binance.vision`; historical `5m` OI lives exclusively in `daily/metrics` starting `2021-11-01` (now ingested by `oiflush_downloader.py`). Always use **coin-denominated `sum_open_interest` (base BTC)** — never USD `sum_open_interest_value`, which drops mechanically with price — and enforce a causal `+15s` publication lag.

---

## 4. Complete Experimental Record (Waves 1–5)

### 4.1 Waves 1–3 — Cross-Sectional USDT-M Perpetuals (`2022–2024` IS + One-Shot `2025–2026` OOS)
*(All 14 pre-registered cross-sectional strategies failed the `2022–2024` Hard IS Gates under `2x` stress; see git history / `artifacts/wave{1,2,3}_is_scorecard.md` for full table. Key highlights below.)*

| Wave | Strategy ID | Base Net / Sharpe | `2x` Stress Net / Sharpe (`t`) | `2x` 4h MaxDD | 2022 / 2023 / 2024 (Base) | Gate |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: |
| **W3** | **`w3_idio_mom_14d_168h`** *(Best IS)* | `+$702.86` / `1.22` | `+$510.74` / `0.98` (`1.69`) | `25.5%` | `+$127 / +$203 / +$373` | FAIL |
| **W3** | `w3_orth_triad_168h` | `+$570.80` / `1.10` | `+$400.48` / `0.85` (`1.48`) | `24.2%` | `+$103 / +$110 / +$358` | FAIL |
| **W1** | `cs_vol_adj_mom_14d_168h` | `+$546.77` / `1.03` | `+$413.75` / `0.84` (`1.45`) | `21.1%` | `+$100 / +$120 / +$327` | FAIL |
| **W1** | `cs_funding_carry_7d_72h` | `+$154.59` / `0.42` | `+$47.10` / `0.20` (`0.34`) | `23.6%` | `-$83 / +$23 / +$214` | FAIL |
| **W1** | `cs_short_term_rev_24h` | `-$602.17` / `-2.55` | `-$666.82` / `-4.36` (`-7.55`) | `83.4%` | `-$384 / -$135 / -$83` | FAIL |

**One-Shot `2025–2026` OOS Check (`w3_idio_mom_14d_168h`, `artifacts/oos_vault_report_w3_idio_mom_14d_168h.md`):**
- `1.0x` Baseline: `+$113.15` (`0.46` Sharpe, `18.2%` MaxDD; `2025 +$274 / 2026 -$161`).
- `1.0x` `2x` Stress: `+$10.23` (`0.13` Sharpe, `22.9%` MaxDD).
- `1.0x` Live Binance Lot Filters: **`+$21.12` (`0.16` Sharpe, `22.4%` MaxDD)** — `BTCUSDT` `0.001 BTC` step floor broke `$800` 20-leg neutrality. **Not deployable.**

---

### 4.2 Wave 4 — Segregated Two-Wallet Same-Asset Spot-vs-Perp Cash-and-Carry (`M_family = 4`, `M_global = 18`)

#### Stage-0 Train Scorecard (`2021-01-01 → 2023-12-31 UTC`, Live Lot Filters ON)
| Strategy ID | Base Net / Sharpe (`42 bp`) | `2x` Stress Net / Sharpe (`84 bp`, `t`) | `2x` PF / MaxDD | Ann Turn | Cash % | `2021 / 2022 / 2023` (`2x`) | Min Fut Buf | Train Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`w4_sp_majors_btc_eth_k2`** | **`+$226.40` / `7.48`** | **`+$212.43` / `6.86` (`5.64`)** | **`10.60` / `1.08%`** | **`4.8x`** | `54.2%` | `+$193 / -$1.14 / +$20.25` | **`3.87x`** | **PASS (14/14)** |
| `w4_sp_top20_hyst_k3` | `+$349.56` / `6.39` | `+$263.98` / `4.94` (`4.58`) | `3.78` / `1.85%` | `23.7x` | `51.9%` | `+$243 / $0.00 / +$20.74` | `1.13x` | FAIL (`buf < 2x`) |
| `w4_sp_top15_hyst_k2` | `+$331.29` / `6.17` | `+$229.44` / `4.34` (`4.26`) | `2.96` / `2.29%` | `29.2x` | `54.7%` | `+$212 / $0.00 / +$17.45` | `1.13x` | FAIL (`buf < 2x`) |
| `w4_sp_top15_always_in_k2` | `+$364.86` / `6.85` | `+$248.99` / `4.73` (`4.57`) | `2.60` / `2.97%` | `32.0x` | `0.0%` | `+$225 / -$25.81 / +$49.65` | `2.05x` | FAIL (`2022` floor) |
| `BTC B&H (0-Fund Spot Eq)` | `+$368.73` / `0.52` | — | `1.03` / `77.11%` | `0.3x` | `0.0%` | `+$476 / -$820 / +$712` | — | BENCH |

#### Complete 6-Year Frozen Track Record — `w4_sp_majors_btc_eth_k2` (`$800` Reset Per Stage, Zero Re-Tuning)
| Vault Stage | Base Net (`42 bp` RT) | `2x` Stress Net (`84 bp` RT) | `2x` Sharpe (`t`) / MaxDD | Cash % | `BTC B&H (0-Fund Spot Eq)` | Stage Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Train (`2021–2023`)** | **`+$226.40`** (`21: +$201 / 22: +$0.39 / 23: +$25`) | **`+$212.43`** | **`6.86` (`5.64`) / `1.08%`** | `54.2%` | `+$368.73` (`77.1%` DD) | **PASS (14/14)** |
| **Validation (`2024–2025 H1`)** | **`+$62.31`** (`24: +$58.06 / 25H1: +$4.25`) | **`+$54.32`** | **`7.67` (`5.36`) / `0.58%`** | `38.2%` | `+$1,223.98` (`30.7%` DD) | **PASS (14/14)** |
| **Final Holdout (`2025 H2–2026`)** | **`$0.00`** (`25H2: $0 / 26: $0`) | **`$0.00`** | `0.00` / **`0.00%`** | **`100.0%`** | **`-$437.16`** (`66.4%` DD) | CASH-PARKED* |

*\*Holdout missed the `> $0` active-profit gate solely because BTC/ETH `7d` funding stayed below `15%` APR throughout the `2025 H2–2026` bear market, causing the regime gate to park `100%` in cash (`0` trades, `0%` DD) while Worst-Carry lost `-$283.20` (`-4.68` Sharpe), best random seed lost `-$26.50` (`-2.36` Sharpe), and BTC fell `-$437.16` (`-54.6%`). Across **all 6 calendar years**, Baseline had **`0` negative years, `0` liquidations, `0.00%` unit delta drift, and `1.08%` worst `4h` MaxDD**.*

---

### 4.3 Wave 5 — Split-Collateral Cross-Exchange Perp Funding Arbitrage (`Binance` vs `Bybit`, `Train 2021–2023`, `M_family = 4`, `M_global = 22`)
| Strategy ID | Base Net / Sharpe (`33 bp`) | `2x` Stress Net / Sharpe (`66 bp`) | Blended Net / Sharpe (`24.5 bp`) | Ann Turn | `2x` Xfers | Cash % | Min BN / BY Buf | Train Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `w5_xv_top30_hyst_k2_vc` | `+$119.87` / `2.92` | `-$72.26` / `-1.61` | **`+$161.70` / `3.93`** | `66.6x` | `42` | `37.0%` | `8.51x / 4.06x` | FAIL (friction) |
| `w5_xv_top50_hyst_k3_vc` | `+$96.64` / `2.81` | `-$50.96` / `-1.28` | **`+$129.90` / `3.70`** | `61.4x` | `27` | `28.9%` | `6.91x / 2.41x` | FAIL (friction) |
| `w5_xv_top50_fast8h_k2_vc` | `+$35.90` / `0.75` | `-$204.98` / `-3.98` | `+$105.28` / `2.20` | `121.6x` | `34` | `41.2%` | `8.04x / 4.94x` | FAIL (friction) |
| `w5_xv_top30_always_in_k2` | `+$38.47` / `0.52` | `-$162.13` / `-1.97` | `+$78.90` / `1.04` | `79.9x` | `71` | `0.0%` | `5.33x / 2.88x` | FAIL (friction) |

**Diagnosis:** Genuine pure-funding edge confirmed (`w5_xv_top30_hyst_k2_vc`: `+$294.54` gross funding, `DSR = 100%`, **`+12.72` Sharpe spread** vs. inverted-direction placebo `-9.80` / `-$354.50`, `0` liquidations on both venues thanks to the `6-sigma` vol cap). It failed `2x` stress exclusively due to **`61–122x` turnover + `27–42` on-chain USDT transfer fees** (`~$379` friction at `2x` stress vs `$305` gross edge).

---

### 4.4 Priority 3 & Priority 4 — Single-Asset `BTCUSDT` Pepperstone MT5 Tier-1 Screens (`Train 2021-11-06 → 2023-12-31 UTC`)

Designed specifically as a strict 5-year Tier-1 kill-gate for an operational **`Binance -> FastAPI -> Pepperstone MT5 (BTCUSD)`** bot (`$1,000` equity, `1.0%` risk/trade, `0.01 BTC` lot step + `1.08x` overrun cap, **Spot-anchored `quote_reference="spot"`** fills at `$15` base / `$25` stress spread + `0.5 bps` slip + `-$24.17/lot` `22:00 UTC` rollover swap with Wednesday `3x` + `Sat/Sun UTC` blackout, strict `+15s` causal `5m` OI lag). Both `Validation (2024-01 → 2025-09)` and `Pre-Tick Holdout (2025-10 → 2026-10-29)` remain **100% LOCKED and UNTOUCHED** because **0 hypotheses passed Train**.

#### Priority 3 — `OI-Flush + Extreme Perp-Spot Basis Dislocation Reclaim` (`artifacts/p3_oiflush_train_scorecard.md`)
| Strategy ID | Trades (L/S) | Spot `$15` Net | Spot `$25` Net | Spot `$25` PF / Sharpe (`t_cons`) | MaxDD | Long / Short Exp | Gross PnL | Train Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `p3_oiflush_15m_fast` | `43 (22/21)` | `-$53.50` | `-$54.52` | `0.78` / `-0.49` (`-0.66`) | `7.45%` | `-$2.64 / +$0.17` | `-$10.21` | **FAIL (4/7)** |
| `p3_oiflush_60m_core` | `25 (13/12)` | `+$24.41` | `+$25.88` | `1.21` / `+0.30` (`+0.43`) | `4.78%` | `-$0.71 / +$2.93` | `+$49.76` | **FAIL (3/7)** |
| `p3_oiflush_dual_15m60m` | `37 (17/20)` | `-$51.41` | `-$53.12` | `0.75` / `-0.49` (`-0.67`) | `9.68%` | `-$1.94 / -$1.01` | `-$15.05` | **FAIL (1/7)** |
| `p3_price_basis_no_oi_control` | `129 (64/65)` | `-$152.08` | `-$177.72` | `0.73` / `-1.08` (`-1.44`) | `19.48%` | `-$1.10 / -$1.65` | `-$53.19` | **FAIL (1/7)** |

- **Post-Mortem Finding:** Unconditional forward Spot returns on `Train` (`N = 170–382` events) prove that BTC OI flushes exhibit **continuation, not mean reversion** (`60m Crash + OI Flush -> Fade LONG`: `-11.2 bps` at `30m`, `-44.4 bps` at `24h`, `t = -1.86`). Adding coin-OI cut bad trades vs. the no-OI control (`129 -> 25`, `+$203.60`), but even `60m_core` lacked sample size (`25` trades, `t = +0.43`) and lost on LONG fades.

#### Priority 4 — `OI-Confirmed Momentum & Volatility-Breakout` (`artifacts/p4_oimom_train_scorecard.md`)
| Strategy ID | Trades (L/S) | Spot `$15` Net | Spot `$25` Net | Spot `$25` PF / Sharpe (`t_cons`) | MaxDD | Long / Short Exp | Gross / Friction (`$25`) | Train Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `p4_oi_breakout_core` | `267 (113/154)` | `-$99.93` | `-$133.20` | `0.88` / `-0.52` (`-0.76`) | `21.31%` | `+$0.49 / -$1.23` | `+$63.17 / -$196.37` | **FAIL (3/7)** |
| `p4_oi_impulse_cont` | `210 (77/133)` | `-$104.54` | `-$132.71` | `0.84` / `-0.70` (`-1.02`) | `19.58%` | `+$0.09 / -$1.05` | `+$19.49 / -$152.19` | **FAIL (3/7)** |
| `p4_oi_squeeze_vol_exp` | `185 (108/77)` | `-$186.93` | `-$247.26` | `0.71` / `-1.31` (`-1.92`) | `24.73%` | `-$1.24 / -$1.48` | `-$106.52 / -$140.74` | **FAIL (1/7)** |
| `p4_oi_breakout_trail` | `263 (112/151)` | **`+$124.95`** | `+$32.56` | `1.03` / `+0.18` (`+0.26`) | `17.59%` | `+$1.10 / -$0.60` | **`+$247.46` / `-$214.91`** | **FAIL (3/7)** |
| `p4_breakout_no_oi_control` | `555 (280/275)` | `-$376.26` | `-$424.40` | `0.78` / `-1.40` (`-2.06`) | `47.39%` | `-$0.53 / -$1.00` | `-$69.14 / -$355.26` | **FAIL (1/7)** |

- **Post-Mortem Finding:** Coin-OI conviction + causal ATR trailing stop generated genuine gross momentum alpha (`+$247.46` vs. `-$69.14` no-OI control = `+$316.60` lift; LONG leg `+$1.10`/trade even at `$25` spread), **but Pepperstone CFD friction (`-$162.46` spread+slippage + `-$52.45` overnight swaps = `-$214.91`) consumed `86.8%` of gross profit**, and all intraday SHORT breakdowns had negative expectancy (`-$0.60` to `-$1.48`/trade).

### 4.5 Disclosed Temporal Vault Audit Log (`artifacts/vault_access_audit.jsonl`)
1. `OOS_VAULT_UNLOCKED_WITH_HUMAN_OVERRIDE` — `w3_idio_mom_14d_168h` (`2025–2026`, `code_sha256=1a933423e215...`).
2. `VALIDATION_VAULT_UNLOCKED` — `w4_sp_majors_btc_eth_k2` (`2024-01 → 2025-06`, passed certified Train gates, `code_sha256=9ad519d172ef...`).
3. `HOLDOUT_VAULT_UNLOCKED` — `w4_sp_majors_btc_eth_k2` (`2025-07 → 2026-12`, passed certified Train + Validation gates, `code_sha256=9ad519d172ef...`).

> **Strict Anti-Overfitting Rule:** Do **not** re-tune `w3_idio_mom_14d_168h` or `w4_sp_majors_btc_eth_k2` against `2025–2026`. Both Validation and Holdout remain locked for all future strategies (Wave 5 has **not** touched Validation or Holdout).

---

## 5. Falsified Dead Ends (Do NOT Re-Test)

1. **`24h` Cross-Sectional Mean Reversal:** `-2.55` Sharpe (negative even gross of fees).
2. **High-Turnover `24h–72h` Unbuffered Rebalancing on Retail Taker Fees:** `104x–469x` turnover destroys carry and blend alpha.
3. **Rank Hysteresis (`B = 14`) & Static `14%` Vol-Capping on Crypto Momentum:** Destroyed `-51%` of `2024` breakout alpha.
4. **Static `1.5x` Leverage Scaling on Cross-Sectional Perps:** Scales drawdown (`29%–47%`) with zero Sharpe improvement.
5. **Standalone Weekly Cross-Sectional Carry / Unclamped Basis / Taker Flow Surge:** `~0.40` base Sharpe ceiling (`0.10–0.20` `2x` stress).
6. **Standalone Weekly `14d` BTC-Residual Momentum (`w3_idio_mom_14d_168h`):** Decayed in `2026` (`+$21` over 2y with live lot filters, `22.4%` DD).
7. **Always-Invested Spot-Perp / Cross-Venue Carry (No Cash-Parking Gate):** Bleeds `-$26` (`2022` Wave-4) to `-$162` (`2x` Wave-5) in bear/compressed regimes.
8. **Uncapped Altcoin Spot-Perp Carry at `L_perp = 2.5x`:** Short-squeeze margin buffer fell to `1.13x` (`< 2.0x` floor) without a `6-sigma` vol cap.
9. **Backfilling `2018–2020` for USDT-M Perps:** Breadth `< 15` coins until `2021-01`.
10. **Single-Asset `BTCUSDT` `15m`/`60m` OI-Flush + Basis Mean-Reversion on Pepperstone MT5 (Priority 3):** OI flushes exhibit forward continuation (`-44.4 bps` 24h drift on `60m` crashes), not snapback; `0/4` hypotheses passed Train `$25`-spread Spot-anchored gates (`PF <= 1.21`, `t <= 0.43`).
11. **Single-Asset Intraday `1h–12h` `BTCUSDT` OI-Breakout Momentum on Pepperstone MT5 (Priority 4):** Real gross alpha (`+$247.46` with ATR trailing stop vs. `-$69.14` no-OI control), but Pepperstone `$25` CFD spread + `-$24.17/lot` rollover swaps eat `86.8%` of gross profit (`PF 1.03`, `t = +0.26`), and intraday breakdown shorts bleed across all 4 variants.

---

## 6. Recommended Next Research & `2027` Deployment Steps

1. **Primary Deployable Sleeve (`2027` Live Paper Test — `w4_sp_majors_btc_eth_k2` + Liquid USDT Yield):**
   - Advance frozen **`w4_sp_majors_btc_eth_k2`** to a mandatory **4-week live paper / minimal-size forward test directly on Binance Spot + USDT-M in `2027`** with **zero parameter changes** (not on MT5 CFDs, where negative overnight swaps destroy cash-and-carry).
   - Because it sits `~60%` of the time (`100%` in bear winters) idle in USDT, park idle cash in flexible liquid yield (`~3.5%–5%` APR) while keeping the `15%` APR carry trigger active for bull-market funding surges (`+25%` in `2021`, `+7.3%` in `2024`, `+3.1%` in `2023`, `1.08%` max DD).
2. **Track A — Wave-4b (Vol-Capped Altcoin Spot-Perp) & Wave-5b (Low-Turnover Cross-Venue) *(Train `2021–2023` Only)*:**
   - Apply Wave-5's proven `6-sigma` vol cap to Wave-4 `top15`/`top20` altcoins (which beat majors on `2x` net PnL `+$264` vs `+$212` and stayed `$0.00` in `2022`, failing only `buf = 1.13x`).
   - Test stricter Wave-5 hysteresis (`entry >= 35–40%` APR, `rotation >= +40%`, `exit <= 0%`, `transfer_imbalance_threshold >= 0.40`) to slash `66x` turnover and `42` transfers down into full `2x` taker profitability.
3. **Track B — Venue Swap Evaluation (Hyperliquid):** Benchmark **Hyperliquid** (`$10` uniform min notional, `0.00001 BTC` step, `1.5 bps` maker / `4.5 bps` taker, `1h` unclamped funding) during `2027` live paper trading to eliminate Binance's `0.001 BTC` sizing cliff.

---

## 7. Security by Design

This repository is engineered to be **public-safe by default** and enforces strict defense-in-depth before any live capital or API keys are ever introduced:

1. **Never Commit Secrets, Credentials, or Local Resources to GitHub:**
   - **Never** commit `.env`, `.env.*`, API keys/secrets, passphrases, exchange HMAC keys, wallet private keys, seed phrases, SSH/TLS keys (`*.pem`, `*.key`, `*.p12`, `*.pfx`), credential JSONs (`*credentials*.json`), secret configs (`*secret*.toml`/`json`/`yaml`/`yml`), or local database/data dumps (`/data/`, `artifacts/*.parquet`, `artifacts/series/`).
   - Keep [`.gitignore`](.gitignore) strict and **audit `git status` and `git diff --cached` before every commit** (never run blind `git add -A` on machines with local keys or env files).
   - If a secret is ever accidentally staged or committed, **rotate/revoke it immediately on the exchange** — deleting it in a later commit does **not** remove it from Git history.
2. **Zero-Credential Research Plane:**
   - All data ingestion (`data.binance.vision`, Binance Spot/FAPI public endpoints, Bybit V5 public REST), backtesting, and reporting operate with **`0` API keys and `$0` external LLM/paid data spend**. No credentials are required anywhere in this research codebase.
3. **Least-Privilege Rules for Future Live / Paper Execution (`2027+`):**
   - Load credentials exclusively from runtime environment variables or an OS keyring / secret manager — **never** hardcode keys in source files, TOML configs, notebooks, or logs.
   - Exchange API keys must use **strict least privilege**: **Read + Spot/Futures Trade ONLY**, **Withdrawals DISABLED**, **IP Allowlist ENABLED**, and scoped to a dedicated sub-account capped at target retail capital (`$800`).
   - Redact headers, signatures, account IDs, and tokens from all stdout logs, exception tracebacks, and saved artifacts.
4. **Research Integrity & Auditability Controls:**
   - Hard `VaultLockError` firewall + SHA-256 codebase hashing + append-only `artifacts/vault_access_audit.jsonl` prevent silent leakage or unlogged peeking into locked Validation/Holdout windows.
   - All dependencies are pinned in `pyproject.toml` / `uv.lock`; all tests run offline against deterministic synthetic fixtures (`pytest`), with no network calls during CI/unit tests.
