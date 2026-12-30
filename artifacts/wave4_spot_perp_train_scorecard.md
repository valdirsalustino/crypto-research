# Wave-4 Spot-vs-Perp Cash-and-Carry — Train Scorecard (`2021-01-01 → 2023-12-31 UTC`)

- **Generated (UTC):** `2026-12-30T14:43:08.076406+00:00`
- **Venue Model:** `binance_spot_perp` (`$800` segregated Spot + Futures wallets, `L_perp=2.5x`, live exchange lot filters **ON**)
- **Multiple-Testing Trials:** `M_family = 4`, `M_global = 18`
- **Frozen Codebase SHA-256:** `9ad519d172efb759b24bb0c2cf34c0d7115ee9a180f4f8aeed3af04a740168e8`
- **Temporal Vault Status:** `Validation (2024-01 → 2025-06)` & `Final Holdout (2025-07 → 2026-12)` **HARD LOCKED**

## 1. Headline Results — Baseline (`42 bps` RT) vs `2x` Stress (`84 bps` RT) vs Blended (`35 bps` RT)

| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t | DSR(4/18) | BTC Corr | Ann Turn | Cash % | 2021 | 2022 | 2023 | Gate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `w4_sp_majors_btc_eth_k2` | Baseline (42bp RT) | $226.40 | 28.30% | 7.48 | 19.47 | 1.29% | 6.01 | 100% / 100% | +0.038 | 4.8x | 54.16% | $201.43 | $0.39 | $24.58 |  |
| `w4_sp_majors_btc_eth_k2` | 2x Stress (84bp RT) | $212.43 | 26.55% | 6.86 | 10.60 | 1.08% | 5.64 | 100% / 100% | +0.031 | 4.8x | 54.16% | $193.31 | -$1.14 | $20.25 | **PASS** |
| `w4_sp_majors_btc_eth_k2` | Blended BNB (35bp) | $228.43 | 28.55% | 7.55 | 21.75 | 1.29% | 6.04 | 100% / 100% | +0.039 | 4.9x | 54.16% | $202.80 | $0.65 | $24.98 |  |
| `w4_sp_top15_hyst_k2` | Baseline (42bp RT) | $331.29 | 41.41% | 6.17 | 5.85 | 1.84% | 5.41 | 100% / 100% | +0.040 | 28.7x | 54.70% | $288.52 | $0.00 | $42.77 |  |
| `w4_sp_top15_hyst_k2` | 2x Stress (84bp RT) | $229.44 | 28.68% | 4.34 | 2.96 | 2.29% | 4.26 | 100% / 100% | +0.038 | 29.2x | 54.70% | $211.99 | $0.00 | $17.45 | FAIL |
| `w4_sp_top15_hyst_k2` | Blended BNB (35bp) | $346.55 | 43.32% | 6.40 | 6.62 | 1.81% | 5.55 | 100% / 100% | +0.040 | 28.7x | 54.70% | $299.89 | $0.00 | $46.66 |  |
| `w4_sp_top20_hyst_k3` | Baseline (42bp RT) | $349.56 | 43.70% | 6.39 | 7.26 | 1.62% | 5.50 | 100% / 100% | +0.045 | 23.6x | 51.87% | $307.56 | $0.00 | $42.00 |  |
| `w4_sp_top20_hyst_k3` | 2x Stress (84bp RT) | $263.98 | 33.00% | 4.94 | 3.78 | 1.85% | 4.58 | 100% / 100% | +0.052 | 23.7x | 51.87% | $243.24 | $0.00 | $20.74 | FAIL |
| `w4_sp_top20_hyst_k3` | Blended BNB (35bp) | $363.40 | 45.43% | 6.58 | 8.08 | 1.58% | 5.62 | 100% / 100% | +0.044 | 23.6x | 51.87% | $317.97 | $0.00 | $45.43 |  |
| `w4_sp_top15_always_in_k2` | Baseline (42bp RT) | $364.86 | 45.61% | 6.85 | 4.52 | 1.83% | 5.93 | 100% / 100% | +0.029 | 31.4x | 0.00% | $298.66 | -$6.41 | $72.61 |  |
| `w4_sp_top15_always_in_k2` | 2x Stress (84bp RT) | $248.99 | 31.12% | 4.73 | 2.60 | 2.97% | 4.57 | 100% / 100% | +0.021 | 32.0x | 0.00% | $225.15 | -$25.81 | $49.65 | FAIL |
| `w4_sp_top15_always_in_k2` | Blended BNB (35bp) | $381.54 | 47.69% | 7.10 | 4.92 | 1.81% | 6.09 | 100% / 100% | +0.030 | 31.3x | 0.00% | $309.21 | -$3.54 | $75.88 |  |
| `BTC B&H (w/ Perp Funding)` | Benchmark | -$159.36 | -19.92% | 0.60 | 0.99 | 100.00% | 1.04 | — | +0.951 | 0.5x | 0.00% | $52.32 | -$855.45 | $643.77 | BENCH |
| `BTC B&H (0-Fund Spot Eq)` | Benchmark | $368.73 | 46.09% | 0.52 | 1.03 | 77.11% | 0.90 | — | +0.951 | 0.3x | 0.00% | $476.42 | -$820.03 | $712.35 | BENCH |

## 2. Mandatory PnL Decomposition, `0`-Funding Ablation & `+4h` Lag Audit (Baseline)

| Strategy | Basis Price PnL | Funding PnL | Spot Fee | Perp Fee | Total Slip | Net PnL | 0-Fund Net / Sharpe | +4h Lag Net / Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| `w4_sp_majors_btc_eth_k2` | -$0.14 | $241.49 | -$7.12 | -$3.56 | -$4.27 | $226.40 | -$11.64 / -1.30 | $229.41 / 7.47 |
| `w4_sp_top15_hyst_k2` | $4.93 | $422.78 | -$45.90 | -$22.97 | -$27.55 | $331.29 | -$67.84 / -3.05 | $343.85 / 6.30 |
| `w4_sp_top20_hyst_k3` | $4.12 | $425.90 | -$38.30 | -$19.17 | -$22.99 | $349.56 | -$56.35 / -3.03 | $355.37 / 6.46 |
| `w4_sp_top15_always_in_k2` | -$1.70 | $472.59 | -$50.48 | -$25.25 | -$30.30 | $364.86 | -$77.80 / -3.86 | $365.02 / 6.90 |

## 3. Placebo Verification (Worst-Carry Selection & 5-Seed 30d Random Pairs, Baseline)

| Strategy | Strategy Sharpe / Net | Worst-Carry Sharpe / Net | Random 5-Seed Median / Max Sharpe | Random Max Net | Beats Placebos |
| :--- | :---: | :---: | :---: | ---: | :---: |
| `w4_sp_majors_btc_eth_k2` | 7.48 / $226.40 | -2.08 / -$492.07 | 1.02 / 3.82 | $191.04 | PASS |
| `w4_sp_top15_hyst_k2` | 6.17 / $331.29 | -2.08 / -$492.07 | 1.02 / 3.82 | $191.04 | PASS |
| `w4_sp_top20_hyst_k3` | 6.39 / $349.56 | -2.53 / -$439.16 | 3.96 / 4.45 | $208.76 | PASS |
| `w4_sp_top15_always_in_k2` | 6.85 / $364.86 | -2.08 / -$492.07 | 1.02 / 3.82 | $191.04 | PASS |

## 4. `$800` Segregated Two-Wallet Execution, Margin Defense & Safety Audit (`2x` Stress)

| Strategy | Orders | Deadband Skips | Min-Not Skips | Int. Xfers | Margin Trims | Delists | Fut Liqs | Min Fut Buf | Max |Unit Delta| |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `w4_sp_majors_btc_eth_k2` | 216 | 731 | 0 | 1027 | 3 | 0 | 0 | 3.87x | 0.00% |
| `w4_sp_top15_hyst_k2` | 1136 | 377 | 0 | 1125 | 14 | 0 | 0 | 1.13x | 0.00% |
| `w4_sp_top20_hyst_k3` | 1236 | 722 | 4 | 1273 | 6 | 0 | 0 | 1.13x | 0.00% |
| `w4_sp_top15_always_in_k2` | 1668 | 1410 | 4 | 1969 | 20 | 0 | 0 | 2.05x | 0.00% |

## 5. Gate-by-Gate Audit Matrix

- **`w4_sp_majors_btc_eth_k2`:** ALL GATES PASSED
- **`w4_sp_top15_hyst_k2`:** FAILED (futures_margin_buffer_ge_2x)
- **`w4_sp_top20_hyst_k3`:** FAILED (futures_margin_buffer_ge_2x)
- **`w4_sp_top15_always_in_k2`:** FAILED (yearly_baseline_floor_ok, yearly_stress_2x_floor_ok)
