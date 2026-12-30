# Crypto Cross-Sectional Perpetuals Quantitative Research Engine (`crypto-cs`)

> **LLM / Agent Context Notice — Read This File First:**
> This `README.md` is the canonical institutional memory for this repository. Before proposing new strategies, editing configs, or running backtests, read **Sections 3–6** below so you do **not** repeat already-falsified hypotheses, violate the `2025–2026` Vault disclosure, or hit known Binance data quirks.

---

## 1. Mission, Capital & Baseline Venue Physics

Standalone, 100% deterministic, zero-LLM-cost (`$0`) Python quantitative research and backtesting engine built for **small retail capital (`$800 USD`)** on **Binance USDT-M Perpetual Futures** (parameterized via frozen `VenueConfig` in `configs/venues/binance_usdtm.toml` so alternative venues like Hyperliquid, Bybit, or OKX can be swapped in without changing engine logic).

- **Target Capital:** `$800 USD` (compounded mark-to-market equity).
- **Baseline Portfolio Structure:** `1.0x` market-neutral gross (`$400` Long Top-10 + `$400` Short Bottom-10 across dynamic Top-30 liquid USDT-M perps, `~$40`/leg avg).
- **Leg Weighting:** Inverse-volatility (`|w_i| ∝ 1 / vol_14d` over `84` completed `4h` log returns), iteratively water-fill capped at `15%` of each side (`$60` max single leg on `$800`, preserving exact `Long == Short` neutrality).
- **Small-Wallet Execution Rules:**
  - `$10` minimum new-entry order notional and `$10` active-leg rebalance deadband (`|target - current| < $10` skipped -> zero fee/slippage).
  - Full exits (`target == 0`) always execute via Binance's `reduceOnly=True` `MIN_NOTIONAL` exemption (preventing sub-`$10` zombie dust).
  - Companion live Binance `/fapi/v1/exchangeInfo` lot-filter audit (`BTCUSDT` `stepSize = 0.001 BTC` [`~$65–$95`], `ETHUSDT` `minNotional = $20`, alts `$5`).
- **Friction Profiles:**
  - **Baseline (`Regular Tier Taker`):** `5.0 bps` taker fee + `3.0 bps` slippage = **`8.0 bps`/side** (`16 bps` RT). *(Maker `2.0 bps` tracked in config, not assumed for IS pass/fail).*
  - **Mandatory `2x` Friction Stress:** `10.0 bps` taker fee + `6.0 bps` slippage = **`16.0 bps`/side** (`32 bps` RT).
- **Exact Perpetuals Accounting (`4h` Master Clock):**
  - Signals computed strictly on completed bar `t` (`decision_ts <= T`); orders execute at bar `t+1` `open` ± slippage **after** `T` funding settles on prior positions.
  - Exact 4-term accounting identity asserted at `1e-10` USD every bar: `net_pnl == price_pnl + funding_pnl - fee_cost - slippage_cost`.
  - Dynamic `8h` / `4h` / `1h` Binance funding rates valued on `mark_close` inside half-open `(open_ts, decision_ts]`; mandatory `0`-funding counterfactual ablation isolates pure price alpha from carry.
  - Conservative simultaneous intra-bar cross-margin liquidation check (`mark_low` on Longs + `mark_high` on Shorts vs. `5%` maintenance margin floor).

---

## 2. Runtime Environment, Architecture & Commands

- **Runtime:** WSL2 Ubuntu Python `3.12` (`.venv/bin/python`, managed with `uv`).
- **Verification Status:** `43/43` `pytest` unit & invariant tests passing (`ruff check src tests` clean, `0` warnings), including Vault Lock firewall tests, bitwise truncation invariance under `100x` future spikes, funding boundary causality, `LUNAUSDT`-style forced delisting settlement, and exact PnL telescoping identities.

```bash
# Environment & tests (run inside WSL2 Ubuntu)
uv sync --python /usr/bin/python3.12
.venv/bin/pytest -v
.venv/bin/ruff check src tests

# Data ingestion (100% free Binance Public Data, zero API keys)
.venv/bin/crypto-cs download --min-symbols 70 --max-symbols 85 --concurrency 32
.venv/bin/crypto-cs download-premium --concurrency 32
.venv/bin/crypto-cs audit-data

# Strictly IS-only evaluation (OOS vault hard-blocked by MarketDataPortal)
.venv/bin/crypto-cs run-is --wave-config configs/preregistered_wave1.toml
.venv/bin/crypto-cs run-is --wave-config configs/preregistered_wave2.toml
.venv/bin/crypto-cs run-is --wave-config configs/preregistered_wave3.toml
```

### Repository Map
- `configs/venues/binance_usdtm.toml` — Frozen `$800` Binance USDT-M venue physics.
- `configs/preregistered_wave{1,2,3}.toml` — Frozen pre-registered hypothesis tables (`14` cumulative IS strategies).
- `src/crypto_cs/vault.py` — Hard IS/OOS Temporal Vault firewall (`VaultLockError`, `VaultToken`, SHA-256 codebase hash, append-only `artifacts/vault_access_audit.jsonl`).
- `src/crypto_cs/data/` — S3 anti-survivorship symbol discovery (`discovery.py`), hybrid `data.binance.vision` + FAPI downloader (`downloader.py`), strict PyArrow schemas (`schemas.py`), Vault-enforced `4h` `AlignedPanel` portal (`portal.py`), causal trailing-30d Top-30 selector (`universe.py`).
- `src/crypto_cs/engine/` — Inverse-vol water-filling + hysteresis + basket vol-scaling (`weights.py`), `$10` deadband + `reduceOnly` + exchange lot quantization (`rebalance.py`), perpetual accounting & margin checks (`accounting.py`), `4h` causal simulator (`simulator.py`).
- `src/crypto_cs/strategies/` — `funding_carry.py`, `vol_adj_momentum.py`, `short_term_reversal.py`, `carry_mom_blend.py`, `multi_horizon_momentum.py`, `idio_momentum.py`, `taker_flow.py`, `unclamped_basis.py`, `orthogonal_composite.py`, `placebos.py`.
- `src/crypto_cs/evaluation/` — Metrics + Newey-West HAC `t_stat` + Bailey–López de Prado Deflated Sharpe Ratio (`metrics.py`), Hard IS Gate evaluator (`gates.py`), Markdown/JSON reporters (`reporting.py`).
- `artifacts/` — Saved reports: `data_audit_report.md`, `wave1_is_scorecard.md`, `wave1_is_scorecard_lev1.5x.md`, `wave2_is_scorecard.md`, `wave3_is_scorecard.md`, `oos_vault_report_w3_idio_mom_14d_168h.md`, `vault_access_audit.jsonl`.

---

## 3. Local Parquet Data Lake & Verified Exchange Quirks

Local gitignored Parquet lake (`data/curated/`, `data/metadata/`) spans **`2021-12-01 → 2026-12-30 UTC`** (`74` historical + active crypto USDT-M perpetuals; `65` entered Top-30 during `2022–2024` IS):
- `klines_4h.parquet` (`650,633` rows — includes `taker_buy_quote_usdt`, **`0` missing `4h` bars across all `65` IS coins**),
- `klines_1d.parquet` (`108,456` rows),
- `mark_klines_4h.parquet` (`649,932` rows — Mark Price for funding & intra-bar liquidation checks),
- `premium_klines_4h.parquet` (`636,410` rows — signed unclamped continuous `4h` perpetual-vs-spot basis),
- `funding_rates.parquet` (`383,719` rows — exact `8h`/`4h`/`1h` settlements snapped within `±30s`),
- `universe_coverage.parquet` & `exchange_filters.parquet`.

### Verified Data Quirks (Already Handled — Do Not Re-Discover)
1. **Anti-Survivorship Delisted Contracts Included (`10`):** `LUNAUSDT` (halted `2022-05-12`), `FTTUSDT` (`2022-11-14`), `WAVESUSDT` (`2024-06-11`), `RNDRUSDT` (`2024-07-16`), `MATICUSDT` (`2024-09-04`), `FTMUSDT` (`2025-01-06`), `STMXUSDT` (`2025-02-21`), `EOSUSDT` (`2025-05-21`), `MKRUSDT` (`2025-09-08`), `PNUTUSDT` (`2026-12-01`). Never stitched across ticker migrations; open positions trigger `FORCED_DELIST_SETTLEMENT`.
2. **Binance Post-Delisting Zombie Candles:** `data.binance.vision` continues emitting flat zero-trade candles (`trade_count == 0`, constant `close`) for delisted contracts (`WAVESUSDT`, `FTMUSDT`) through `2026-11`. `AlignedPanel.is_tradable_bar()` strictly requires `trade_count > 0`.
3. **`2022-02` & `2022-04` Monthly Archive Bug:** `data.binance.vision` monthly CSVs omit `2022-02-26..28` (`18` bars) and `2022-04-01..02` (`12` bars) on ~18 coins (`SOL`, `XRP`, `LUNA`, `FTM`, etc.). `downloader.py` auto-patches interior gaps from `daily/` ZIPs.
4. **TradFi Perps Excluded:** Binance listed equity/commodity USDT-M perps in `2025–2026` (`XAU`, `XAG`, `PAXG`, `QQQ`, `NVDA`, `MU`, `SOXL`, `SOXS`, `SNDK`, `SKHYNIX`, `SPCX`, `CL`, `KORU`); excluded via `EXCLUDED_SYMBOLS` in `discovery.py`.
5. **Earliest Viable USDT-M History (`2021-01`, NOT `2018–2020`):** Verified on `data.binance.vision`: Binance USDT-M had `0` monthly archives in `2018–2019-09`, only `8` major contracts in `2020-01`, `14` in `2020-07`, and reached `23–26+` major contracts (`~30+` exchange-wide) starting **`2021-01`**.
6. **Open Interest `metrics` Archive Format:** `futures/um/monthly/metrics` returns `404` on `data.binance.vision` — OI/positioning metrics exist only as `daily/metrics` (`~135k` daily ZIPs across 74 symbols over 5 years).
7. **Funding-Rate Deadzone Clamp:** Binance clamps settled `fundingRate` to `+0.01%` (`0.0001`) whenever perp-spot premium lies inside `[-0.04%, +0.06%]`, flattening ~65% of `2022–2023` funding observations into ties (`premium_klines_4h.parquet` provides the unclamped continuous basis).

---

## 4. Complete Experimental Record (Waves 1–3 IS + One-Shot OOS Vault Audit)

### Hard IS Pass/Fail Gates (`2022-01-01 → 2024-12-31 UTC`, `$800` Capital, `1.0x` Gross)
All 6 conditions required simultaneously: (1) positive net PnL in **all 3 IS calendar years** (`2022` bear, `2023` chop, `2024` bull), (2) under **`2x` friction stress (`16 bps`/side)**: Sharpe `>= 1.00`, Daily PF `>= 1.20`, `4h` MaxDD `<= 15.0%`, conservative `min(t_IID, t_NW_HAC) >= 2.00` *(note: over 3.00 years, `t >= 2.00` mathematically requires `2x`-stress Sharpe `>= 1.16`)*, (3) `|corr(daily_pnl, BTC_ret)| < 0.25`, (4) zero liquidations, (5) beats inverted-sign and 5-seed random cross-sectional rank placebos.

### 4.1 All 14 Pre-Registered In-Sample Strategies (`2022–2024`, `1.0x` Max Gross)

| Wave | Strategy ID | Base Net / Sharpe | `2x` Stress Net / Sharpe (`t`) | `2x` PF / 4h MaxDD | `0`-Fund Sharpe | Inv / Rand-Max Sharpe | 2022 / 2023 / 2024 (Base) | BTC Corr | IS Gate |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **W1** | `cs_vol_adj_mom_14d_168h` | `+$546.77` / `1.03` | `+$413.75` / `0.84` (`1.45`) | `1.13` / `21.1%` | `0.97` | `-1.38` / `+0.11` | `+$100 / +$120 / +$327` | `+0.035` | FAIL |
| **W1** | `cs_carry_mom_blend_72h` | `+$427.28` / `0.92` | `+$163.31` / `0.45` (`0.77`) | `1.05` / `27.4%` | `0.50` | `-2.10` / `-0.58` | `+$183 / -$35 / +$279` | `-0.011` | FAIL |
| **W1** | `cs_vol_adj_mom_7d_72h` | `+$229.84` / `0.54` | `-$5.82` / `0.08` (`0.14`) | `1.00` / `35.7%` | `0.47` | `-1.38` / `-0.58` | `+$147 / +$93 / -$11` | `+0.003` | FAIL |
| **W1** | `cs_funding_carry_7d_72h` | `+$154.59` / `0.42` | `+$47.10` / `0.20` (`0.34`) | `1.02` / `23.6%` | `-0.03` | `-1.24` / `-0.58` | `-$83 / +$23 / +$214` | `+0.000` | FAIL |
| **W1** | `cs_funding_carry_3d_24h` | `-$56.76` / `-0.05` | `-$270.28` / `-0.69` (`-1.20`) | `0.89` / `48.9%` | `-0.72` | `-1.56` / `-1.98` | `-$69 / -$50 / +$62` | `-0.023` | FAIL |
| **W1** | `cs_short_term_rev_24h` | `-$602.17` / `-2.55` | `-$666.82` / `-4.36` (`-7.55`) | `0.48` / `83.4%` | `-2.68` | `-1.61` / `-1.98` | `-$384 / -$135 / -$83` | `+0.032` | FAIL |
| **W2** | `w2_blend_7c_14m_168h_buf14` | `+$398.79` / `0.88` | `+$305.24` / `0.72` (`1.24`) | `1.10` / `16.9%` | `0.43` | `-1.60` / `+0.51` | `-$16 / +$109 / +$305` | `+0.023` | FAIL |
| **W2** | `w2_mhmom_14_28d_168h_buf14_vt14` | `+$326.30` / `0.83` | `+$250.13` / `0.68` (`1.17`) | `1.10` / `17.6%` | `0.74` | `-0.82` / `+0.44` | `+$38 / +$88 / +$200` | `+0.033` | FAIL |
| **W2** | `w2_blend_7c_14m_168h_buf14_vt14` | `+$307.80` / `0.82` | `+$236.22` / `0.67` (`1.15`) | `1.09` / `14.7%` | `0.39` | `-1.48` / `+0.44` | `-$7 / +$107 / +$208` | `-0.004` | FAIL |
| **W2** | `w2_mom_14d_168h_buf14_vt14` | `+$269.56` / `0.72` | `+$186.82` / `0.54` (`0.93`) | `1.07` / `21.0%` | `0.61` | `-1.09` / `+0.44` | `+$129 / +$31 / +$109` | `+0.013` | FAIL |
| **W3** | **`w3_idio_mom_14d_168h`** | **`+$702.86` / `1.22`** | **`+$510.74` / `0.98` (`1.69`)** | `1.15` / `25.5%` | **`1.14`** | **`-1.59` / `+0.11`** | **`+$127 / +$203 / +$373`** | `+0.025` | FAIL |
| **W3** | `w3_orth_triad_168h` | `+$570.80` / `1.10` | `+$400.48` / `0.85` (`1.48`) | `1.13` / `24.2%` | `0.78` | `-1.48` / `+0.11` | `+$103 / +$110 / +$358` | `+0.064` | FAIL |
| **W3** | `w3_idio_mom_basis_168h` | `+$460.91` / `0.95` | `+$285.73` / `0.67` (`1.16`) | `1.09` / `20.1%` | `0.56` | `-1.21` / `+0.11` | `+$89 / +$142 / +$230` | `+0.093` | FAIL |
| **W3** | `w3_taker_flow_7d30d_168h` | `+$140.04` / `0.40` | `+$7.80` / `0.10` (`0.18`) | `1.00` / `32.1%` | `0.33` | `-1.08` / `+0.11` | `+$163 / -$110 / +$87` | `+0.022` | FAIL |
| **Bench** | `BTC B&H (w/ Perp Funding)` | `+$612.30` / `0.62` | — | `1.08` / `69.6%` | `0.70` | — | `-$537 / +$403 / +$746` | `+0.897` | BENCH |

*(Every strategy had `0` liquidations across `2022–2024`; Wave-1 `1.5x` gross audit in `artifacts/wave1_is_scorecard_lev1.5x.md` scaled PnL without improving Sharpe while pushing MaxDD to `29%–47%`.)*

### 4.2 One-Shot Out-of-Sample Vault Audit (`2025-01-01 → 2026-12-30 UTC`)

> **Vault Disclosure (`artifacts/vault_access_audit.jsonl`):** The `2025–2026` Vault was unlocked **once** under explicit user override (`--allow-vault-oos --human-override-reason`) to verify whether our best IS signal (`w3_idio_mom_14d_168h`, `DSR(14) = 65.0%` baseline / `48.0%` `2x` stress) persisted live. **Do NOT re-tune cross-sectional momentum against `2025–2026`!**

| Variant (`w3_idio_mom_14d_168h` Frozen) | OOS Net PnL | Total Ret / CAGR | Sharpe (`t`) | Daily PF | 4h MaxDD | BTC Corr | `2025` | `2026` |
| :--- | ---: | :---: | :---: | ---: | ---: | ---: | ---: | ---: |
| `1.0x` Baseline (`5+3 bps`) | `+$113.15` | `+14.1%` / `6.9%` | `0.46` (`0.65`) | `1.05` | `18.17%` | `-0.174` | `+$274.36` | `-$161.21` |
| `1.0x` `2x` Stress (`10+6 bps`) | `+$10.23` | `+1.3%` / `0.6%` | `0.13` (`0.18`) | `1.00` | `22.92%` | `-0.172` | `+$218.99` | `-$208.76` |
| `1.0x` `0`-Funding Ablation | `+$64.79` | `+8.1%` / `4.0%` | `0.31` (`0.43`) | `1.03` | `20.15%` | `-0.180` | `+$264.55` | `-$199.76` |
| `1.0x` Live Binance Lot Filters (`0.001 BTC`) | `+$21.12` | `+2.6%` / `1.3%` | `0.16` (`0.23`) | `1.01` | `22.37%` | `-0.216` | `+$230.45` | `-$209.33` |
| `1.0x` `+4h` Execution Lag | `-$5.89` | `-0.7%` / `-0.4%` | `0.07` (`0.10`) | `1.00` | `22.98%` | `-0.173` | `+$183.44` | `-$189.33` |
| `0.65x` Gross Baseline | `+$31.58` | `+4.0%` / `2.0%` | `0.22` (`0.31`) | `1.02` | `14.54%` | `-0.158` | `+$157.54` | `-$125.95` |
| Inverted-Sign Placebo (`-S`) | `-$159.08` | `-19.9%` / `-10.5%` | `-0.52` (`-0.73`) | `0.91` | `33.28%` | `+0.160` | `-$237.34` | `+$78.26` |
| `BTC B&H (w/ Perp Funding)` | `-$456.64` | `-57.1%` / `-34.6%` | `-0.61` (`-0.86`) | `0.90` | `71.50%` | `+0.972` | `-$97.24` | `-$359.40` |

**Verdict:** `w3_idio_mom_14d_168h` had genuine economic alpha across **4 straight years (`2022 +$127`, `2023 +$203`, `2024 +$373`, `2025 +$274`)** and beat BTC (`-$457`) and Inverted-Sign (`-$159`) OOS, **but decayed sharply in `2026` (`-$161` base / `-$209` `2x` stress)** as cross-sectional momentum flipped to mean-reversion (`Inverted +$78`). At `0.13` `2x`-stress Sharpe and `0.16` live Binance lot-filter Sharpe (`+$21` over 2 years, `22.4%` DD), it is **NOT deployable for live `$800` capital**.

---

## 5. Falsified Dead Ends (Do NOT Re-Test)

1. **`24h` Cross-Sectional Mean Reversal:** Falsified decisively (`-2.55` Sharpe, negative `-$172` even gross of fees; buying 24h losers catches falling knives).
2. **High-Turnover `24h–72h` Unbuffered Rebalancing on Retail Taker Fees:** `104x–469x` turnover destroys carry and blend alpha under `8–16 bps`/side friction.
3. **Rank Hysteresis (`B = 14`) & Static `14%` Basket Vol-Capping on Crypto Momentum:** Saved `$41` in fees while destroying `$322` (`-51%`) of `2024` breakout alpha; in crypto, high cross-sectional dispersion is where breakout winners generate upside skew.
4. **Static `1.5x` Leverage Scaling:** Scales drawdown proportionally (`29%–47%`) with zero Sharpe improvement.
5. **Standalone Weekly Cross-Sectional Carry / Unclamped Basis / Taker Flow Surge:** Real positive spreads vs. inverted placebos, but standalone baseline Sharpe ceilings at `~0.40–0.42` (`0.10–0.20` at `2x` stress), and diluting `IdioMom` with them lowered net Sharpe.
6. **Standalone Weekly `14d` BTC-Residual Momentum (`w3_idio_mom_14d_168h`):** Strongest cross-sectional predictor (`1.22` IS Sharpe, broad `38/64` winning coins), but `2026` crowding/regime decay cut OOS Sharpe by `62%` (`0.46` base / `0.13` `2x` stress / `0.16` live Binance lot filters).
7. **Backfilling `2018–2020` for Cross-Sectional USDT-M Perps:** Physically impossible (USDT-M breadth `< 15` coins until `2021-01`) and methodologically counterproductive (older retail-era data worsens `2026` non-stationarity).

---

## 6. Recommended Next Research Directions (For New Conversations)

Any new strategy family should **move away from unhedged 10-altcoin-vs-10-different-altcoin weekly return prediction** and target structural/mechanical edges with lower variance and cleaner `$800` retail execution:

1. **Same-Asset Delta-Neutral Spot-vs-Perp Cash-and-Carry (`Long Spot X + Short Perp X`):**
   - **Why:** Eliminates cross-coin basis/squeeze risk (targeting `< 3–5%` MaxDD instead of `20–25%`), harvests positive perp funding carry during bull/risk-on regimes, and parks safely in USDT cash/earn when funding compresses or turns negative (`2022` / `2026`).
   - **Data Needed:** Download free Binance **Spot** `4h` klines (`data.binance.vision/data/spot/monthly/klines/`) matching our existing `futures/um` `klines_4h` + `funding_rates` to model exact spot-perp basis entry/exit costs (`10 bps` spot taker or `0–2 bps` maker / `FDUSD` / VIP / alternative venues).
2. **Cross-Exchange Perpetual Funding Arbitrage (e.g., Binance vs. Bybit / Hyperliquid):**
   - **Why:** Captures persistent venue-level funding dislocations on the exact same underlying asset (`Long Perp Venue A + Short Perp Venue B`), eliminating cross-coin variance while keeping `2x` capital efficiency on `$800`.
3. **Intraday / Structural Event & Liquidation-Cascade Microstructure (Sub-`4h`, Maker-Focused):**
   - **Why:** Funding-settlement boundary micro-reversals (`00:00`/`08:00`/`16:00 UTC`), listing/delisting mechanics, or extreme perp-spot basis dislocations (`|premium| > 30 bps`) backed by `1m`/`5m` data and passive maker fills (`1.5–2 bps`) rather than `7d` directional price forecasting.
4. **Alternative Execution Venues for `$800` Wallets (`VenueConfig` Swap):**
   - Live Binance `BTCUSDT` (`0.001 BTC ≈ $90`) and `ETHUSDT` (`$20`) floors materially degraded `$800` OOS returns (`+$113` -> `+$21`). Evaluate **Hyperliquid** (`$10` uniform min notional, `0.00001 BTC` step, `1.5 bps` maker / `4.5 bps` taker, hourly funding) or **Bybit** once a structurally positive new edge is found.
5. **Recommended Temporal Protocol Going Forward (`2021-01 → 2026-12` + `2027` Live Paper):**
   - Because `2025–2026` has 1 disclosed OOS peek, adopt a strict **3-Stage Split**:
     - **Train (Visible):** `2021-01-01 → 2023-12-31` (`3.0y`: `2021` bull + May crash, `2022` bear, `2023` chop — requires extending downloader back 11 months to `2021-01`).
     - **Validation (One-Shot Kill Filter — Never Tune Against):** `2024-01-01 → 2025-06-30` (`1.5y`).
     - **Final Holdout (`2025-07-01 → 2026-12-30`) + Mandatory 4-Week Live Paper Forward Test in `2027`** before risking real capital.
