# Wave-2 In-Sample Scorecard (`2022-01-01 → 2024-12-31 UTC`, OOS Vault LOCKED)

- **Generated (UTC):** `2026-12-30T12:25:13.803502+00:00`
- **Venue Model:** `binance_usdtm` (`$800` capital, `1.0x` max gross, `$10` min order / deadband)
- **Cumulative IS Trials (DSR Adjustment):** `M = 10`
- **Frozen Codebase SHA-256:** `6e50d9f71fc42352e98829237f3ab9649f917a290928dbf4b887e149905d569e`
- **OOS Vault (`2025-01-01 → 2026-12-31`):** `LOCKED` (untouched)

## 1. Headline IS Results — Baseline (`5 bps` Taker + `3 bps` Slip) vs `2x` Friction Stress (`10 bps` + `6 bps`)

| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t-stat | DSR(M) | BTC PnL Corr | Ann Turn | Mean Gross | 2022 | 2023 | 2024 | IS Gate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `w2_mom_14d_168h_buf14_vt14` | Baseline | $269.56 | 33.69% | 0.72 | 1.10 | 20.28% | 1.24 | 37.09% | +0.013 | 36.8x | 0.84x | $129.05 | $31.18 | $109.33 |  |
| `w2_mom_14d_168h_buf14_vt14` | 2x Stress | $186.82 | 23.35% | 0.54 | 1.07 | 20.97% | 0.93 | 25.98% | +0.012 | 36.8x | 0.84x | $105.38 | $8.87 | $72.57 | FAIL |
| `w2_mhmom_14_28d_168h_buf14_vt14` | Baseline | $326.30 | 40.79% | 0.83 | 1.12 | 16.80% | 1.44 | 44.79% | +0.033 | 29.7x | 0.85x | $38.39 | $87.51 | $200.40 |  |
| `w2_mhmom_14_28d_168h_buf14_vt14` | 2x Stress | $250.13 | 31.27% | 0.68 | 1.10 | 17.59% | 1.17 | 34.54% | +0.036 | 29.6x | 0.85x | $14.12 | $68.46 | $167.55 | FAIL |
| `w2_blend_7c_14m_168h_buf14` | Baseline | $398.79 | 49.85% | 0.88 | 1.13 | 15.89% | 1.52 | 47.73% | +0.023 | 36.1x | 0.99x | -$15.63 | $109.44 | $304.98 |  |
| `w2_blend_7c_14m_168h_buf14` | 2x Stress | $305.24 | 38.16% | 0.72 | 1.10 | 16.85% | 1.24 | 37.08% | +0.029 | 35.9x | 0.99x | -$32.49 | $77.12 | $260.62 | FAIL |
| `w2_blend_7c_14m_168h_buf14_vt14` | Baseline | $307.80 | 38.48% | 0.82 | 1.12 | 13.42% | 1.43 | 44.09% | -0.004 | 33.0x | 0.89x | -$6.93 | $107.08 | $207.65 |  |
| `w2_blend_7c_14m_168h_buf14_vt14` | 2x Stress | $236.22 | 29.53% | 0.67 | 1.09 | 14.70% | 1.15 | 33.80% | +0.001 | 32.8x | 0.89x | -$27.12 | $83.88 | $179.47 | FAIL |
| `BTC B&H (w/ Perp Funding)` | Benchmark | $612.30 | 76.54% | 0.62 | 1.08 | 69.61% | 1.05 | — | +0.897 | 0.4x | 1.09x | -$536.53 | $403.28 | $745.54 | BENCH |
| `BTC B&H (0-Funding Spot Eq)` | Benchmark | $818.88 | 102.36% | 0.70 | 1.11 | 67.26% | 1.19 | — | +0.897 | 0.4x | 1.00x | -$514.34 | $446.24 | $886.98 | BENCH |

## 2. Mandatory PnL Decomposition & `0`-Funding Counterfactual Ablation (Baseline Friction)

| Strategy | Price PnL | Funding PnL | Fee Cost | Slippage Cost | Net PnL | 0-Fund Net PnL | 0-Fund Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `w2_mom_14d_168h_buf14_vt14` | $308.14 | $43.85 | -$51.51 | -$30.92 | $269.56 | $218.27 | 0.61 |
| `w2_mhmom_14_28d_168h_buf14_vt14` | $358.59 | $30.92 | -$39.51 | -$23.71 | $326.30 | $277.47 | 0.74 |
| `w2_blend_7c_14m_168h_buf14` | $264.95 | $211.55 | -$48.57 | -$29.14 | $398.79 | $155.48 | 0.43 |
| `w2_blend_7c_14m_168h_buf14_vt14` | $190.15 | $188.45 | -$44.25 | -$26.55 | $307.80 | $118.53 | 0.39 |

## 3. Placebo Verification (Inverted-Sign & 5-Seed Random Cross-Sectional Rank, Baseline Friction)

| Strategy | Strategy Sharpe | Inverted Sharpe | Inverted Net PnL | Random 5-Seed Median Sharpe | Random 5-Seed Max Sharpe | Beats Placebos |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| `w2_mom_14d_168h_buf14_vt14` | 0.72 | -1.09 | -$326.96 | -0.03 | 0.44 | PASS |
| `w2_mhmom_14_28d_168h_buf14_vt14` | 0.83 | -0.82 | -$266.17 | -0.03 | 0.44 | PASS |
| `w2_blend_7c_14m_168h_buf14` | 0.88 | -1.60 | -$462.82 | -0.09 | 0.51 | PASS |
| `w2_blend_7c_14m_168h_buf14_vt14` | 0.82 | -1.48 | -$393.49 | -0.03 | 0.44 | PASS |

## 4. `$800` Sizing, Rebalance Deadband, Exchange Lot-Filter & Margin Audit

| Strategy | Orders | Deadband Skips | Min-Notional Skips | reduceOnly Exits | Delist Closes | Liquidations | Min Margin Buf | Max |Net Exp| | Exchange-Lot Net PnL | Exchange-Lot Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `w2_mom_14d_168h_buf14_vt14` | 2555 | 1337 | 4 | 4 | 2 | 0 | 15.0x | 10.29% | $321.74 | 0.83 |
| `w2_mhmom_14_28d_168h_buf14_vt14` | 2277 | 1542 | 2 | 8 | 1 | 0 | 15.0x | 11.69% | $337.65 | 0.87 |
| `w2_blend_7c_14m_168h_buf14` | 2333 | 1533 | 0 | 1 | 1 | 0 | 15.1x | 9.73% | $424.45 | 0.92 |
| `w2_blend_7c_14m_168h_buf14_vt14` | 2387 | 1478 | 2 | 5 | 1 | 0 | 14.9x | 9.03% | $384.20 | 0.97 |

## 5. Gate-by-Gate Audit Matrix

- **`w2_mom_14d_168h_buf14_vt14`:** FAILED (stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`w2_mhmom_14_28d_168h_buf14_vt14`:** FAILED (stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`w2_blend_7c_14m_168h_buf14`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`w2_blend_7c_14m_168h_buf14_vt14`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_t_stat_ge_2_0)
