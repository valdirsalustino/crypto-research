# Wave-3 In-Sample Scorecard (`2022-01-01 → 2024-12-31 UTC`, OOS Vault LOCKED)

- **Generated (UTC):** `2026-12-30T12:41:31.967170+00:00`
- **Venue Model:** `binance_usdtm` (`$800` capital, `1.0x` max gross, `$10` min order / deadband)
- **Cumulative IS Trials (DSR Adjustment):** `M = 14`
- **Frozen Codebase SHA-256:** `1a933423e2154483e75147d698efe7f9409ab1c549b2c4fbfb7022642b68acc2`
- **OOS Vault (`2025-01-01 → 2026-12-31`):** `LOCKED` (untouched)

## 1. Headline IS Results — Baseline (`5 bps` Taker + `3 bps` Slip) vs `2x` Friction Stress (`10 bps` + `6 bps`)

| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t-stat | DSR(M) | BTC PnL Corr | Ann Turn | Mean Gross | 2022 | 2023 | 2024 | IS Gate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `w3_idio_mom_14d_168h` | Baseline | $702.86 | 87.86% | 1.22 | 1.19 | 23.44% | 2.12 | 64.95% | +0.025 | 53.4x | 1.00x | $126.90 | $202.78 | $373.17 |  |
| `w3_idio_mom_14d_168h` | 2x Stress | $510.74 | 63.84% | 0.98 | 1.15 | 25.46% | 1.69 | 48.01% | +0.030 | 53.3x | 1.00x | $86.65 | $149.23 | $274.86 | FAIL |
| `w3_taker_flow_7d30d_168h` | Baseline | $140.04 | 17.50% | 0.40 | 1.05 | 25.11% | 0.70 | 14.88% | +0.022 | 65.6x | 0.99x | $162.50 | -$109.55 | $87.09 |  |
| `w3_taker_flow_7d30d_168h` | 2x Stress | $7.80 | 0.97% | 0.10 | 1.00 | 32.14% | 0.18 | 5.92% | +0.034 | 65.5x | 0.99x | $122.53 | -$142.99 | $28.26 | FAIL |
| `w3_idio_mom_basis_168h` | Baseline | $460.91 | 57.61% | 0.95 | 1.14 | 19.50% | 1.64 | 46.18% | +0.093 | 50.1x | 0.99x | $89.10 | $141.96 | $229.85 |  |
| `w3_idio_mom_basis_168h` | 2x Stress | $285.73 | 35.72% | 0.67 | 1.09 | 20.05% | 1.16 | 27.99% | +0.098 | 49.9x | 0.99x | $48.10 | $91.57 | $146.06 | FAIL |
| `w3_orth_triad_168h` | Baseline | $570.80 | 71.35% | 1.10 | 1.17 | 23.25% | 1.91 | 56.86% | +0.064 | 56.8x | 0.99x | $103.37 | $109.81 | $357.62 |  |
| `w3_orth_triad_168h` | 2x Stress | $400.48 | 50.06% | 0.85 | 1.13 | 24.16% | 1.48 | 39.53% | +0.072 | 56.6x | 0.99x | $65.30 | $67.77 | $267.40 | FAIL |
| `BTC B&H (w/ Perp Funding)` | Benchmark | $612.30 | 76.54% | 0.62 | 1.08 | 69.61% | 1.05 | — | +0.897 | 0.4x | 1.09x | -$536.53 | $403.28 | $745.54 | BENCH |
| `BTC B&H (0-Funding Spot Eq)` | Benchmark | $818.88 | 102.36% | 0.70 | 1.11 | 67.26% | 1.19 | — | +0.897 | 0.4x | 1.00x | -$514.34 | $446.24 | $886.98 | BENCH |

## 2. Mandatory PnL Decomposition & `0`-Funding Counterfactual Ablation (Baseline Friction)

| Strategy | Price PnL | Funding PnL | Fee Cost | Slippage Cost | Net PnL | 0-Fund Net PnL | 0-Fund Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `w3_idio_mom_14d_168h` | $784.38 | $52.03 | -$83.47 | -$50.08 | $702.86 | $634.49 | 1.14 |
| `w3_taker_flow_7d30d_168h` | $241.97 | $38.12 | -$87.53 | -$52.52 | $140.04 | $106.37 | 0.33 |
| `w3_idio_mom_basis_168h` | $406.49 | $172.04 | -$73.51 | -$44.11 | $460.91 | $224.89 | 0.56 |
| `w3_orth_triad_168h` | $548.94 | $156.49 | -$84.15 | -$50.49 | $570.80 | $355.00 | 0.78 |

## 3. Placebo Verification (Inverted-Sign & 5-Seed Random Cross-Sectional Rank, Baseline Friction)

| Strategy | Strategy Sharpe | Inverted Sharpe | Inverted Net PnL | Random 5-Seed Median Sharpe | Random 5-Seed Max Sharpe | Beats Placebos |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| `w3_idio_mom_14d_168h` | 1.22 | -1.59 | -$490.28 | 0.00 | 0.11 | PASS |
| `w3_taker_flow_7d30d_168h` | 0.40 | -1.08 | -$356.88 | 0.00 | 0.11 | PASS |
| `w3_idio_mom_basis_168h` | 0.95 | -1.21 | -$397.68 | 0.00 | 0.11 | PASS |
| `w3_orth_triad_168h` | 1.10 | -1.48 | -$455.83 | 0.00 | 0.11 | PASS |

## 4. `$800` Sizing, Rebalance Deadband, Exchange Lot-Filter & Margin Audit

| Strategy | Orders | Deadband Skips | Min-Notional Skips | reduceOnly Exits | Delist Closes | Liquidations | Min Margin Buf | Max |Net Exp| | Exchange-Lot Net PnL | Exchange-Lot Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `w3_idio_mom_14d_168h` | 3094 | 1074 | 0 | 0 | 1 | 0 | 14.5x | 15.03% | $580.63 | 1.07 |
| `w3_taker_flow_7d30d_168h` | 3423 | 782 | 3 | 0 | 1 | 0 | 15.6x | 9.18% | $183.60 | 0.49 |
| `w3_idio_mom_basis_168h` | 2968 | 1184 | 1 | 1 | 1 | 0 | 15.4x | 11.50% | $386.01 | 0.84 |
| `w3_orth_triad_168h` | 3247 | 956 | 0 | 1 | 1 | 0 | 15.2x | 16.92% | $629.45 | 1.17 |

## 5. Gate-by-Gate Audit Matrix

- **`w3_idio_mom_14d_168h`:** FAILED (stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`w3_taker_flow_7d30d_168h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`w3_idio_mom_basis_168h`:** FAILED (stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`w3_orth_triad_168h`:** FAILED (stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
