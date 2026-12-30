# Wave-1 In-Sample Scorecard (`2022-01-01 → 2024-12-31 UTC`, OOS Vault LOCKED)

- **Generated (UTC):** `2026-12-30T00:22:44.263719+00:00`
- **Venue Model:** `binance_usdtm` (`$800` capital, `1.0x` market-neutral gross, `$10` min order / deadband)
- **Frozen Codebase SHA-256:** `be1a86ee48b640889a69bdd37560b29d353ff7e3f2405953974641c9b7c5dde4`
- **OOS Vault (`2025-01-01 → 2026-12-31`):** `LOCKED` (untouched)

## 1. Headline IS Results — Baseline (`5 bps` Taker + `3 bps` Slip) vs `2x` Friction Stress (`10 bps` + `6 bps`)

| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t-stat | BTC PnL Corr | Ann Turn | 2022 | 2023 | 2024 | IS Gate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `cs_funding_carry_3d_24h` | Baseline | -$163.25 | -20.41% | -0.16 | 0.95 | 47.21% | -0.28 | -0.005 | 207.0x | -$141.15 | -$90.92 | $68.82 |  |
| `cs_funding_carry_3d_24h` | 2x Stress | -$397.84 | -49.73% | -0.75 | 0.87 | 64.19% | -1.30 | +0.005 | 202.9x | -$232.60 | -$138.51 | -$26.73 | FAIL |
| `cs_funding_carry_7d_72h` | Baseline | $108.19 | 13.52% | 0.29 | 1.03 | 32.49% | 0.51 | +0.006 | 91.2x | -$141.78 | $11.83 | $238.15 |  |
| `cs_funding_carry_7d_72h` | 2x Stress | -$21.28 | -2.66% | 0.10 | 0.99 | 38.62% | 0.17 | +0.017 | 90.3x | -$172.81 | -$32.18 | $183.70 | FAIL |
| `cs_vol_adj_mom_7d_72h` | Baseline | $274.80 | 34.35% | 0.48 | 1.05 | 43.43% | 0.84 | -0.024 | 171.4x | $167.00 | $103.34 | $4.46 |  |
| `cs_vol_adj_mom_7d_72h` | 2x Stress | -$71.01 | -8.88% | 0.04 | 0.99 | 47.46% | 0.06 | -0.021 | 170.0x | $57.48 | -$15.17 | -$113.32 | FAIL |
| `cs_vol_adj_mom_14d_168h` | Baseline | $853.66 | 106.71% | 1.00 | 1.15 | 29.10% | 1.73 | +0.016 | 81.2x | $148.19 | $160.50 | $544.97 |  |
| `cs_vol_adj_mom_14d_168h` | 2x Stress | $548.32 | 68.54% | 0.76 | 1.11 | 31.45% | 1.31 | +0.014 | 81.0x | $81.95 | $86.90 | $379.47 | FAIL |
| `cs_short_term_rev_24h` | Baseline | -$699.69 | -87.46% | -2.86 | 0.63 | 88.21% | -4.95 | +0.044 | 686.9x | -$508.21 | -$141.31 | -$50.17 |  |
| `cs_short_term_rev_24h` | 2x Stress | -$712.92 | -89.12% | -3.79 | 0.49 | 89.34% | -6.40 | +0.039 | 581.1x | -$637.81 | -$69.07 | -$6.05 | FAIL |
| `cs_carry_mom_blend_72h` | Baseline | $579.90 | 72.49% | 0.84 | 1.11 | 31.30% | 1.43 | -0.035 | 158.6x | $222.58 | -$71.50 | $428.82 |  |
| `cs_carry_mom_blend_72h` | 2x Stress | $173.31 | 21.66% | 0.38 | 1.04 | 38.32% | 0.65 | -0.022 | 157.2x | $110.18 | -$162.69 | $225.83 | FAIL |
| `BTC B&H (w/ Perp Funding)` | Benchmark | $612.30 | 76.54% | 0.62 | 1.08 | 69.61% | 1.05 | +0.897 | 0.4x | -$536.53 | $403.28 | $745.54 | BENCH |
| `BTC B&H (0-Funding Spot Eq)` | Benchmark | $818.88 | 102.36% | 0.70 | 1.11 | 67.26% | 1.19 | +0.897 | 0.4x | -$514.34 | $446.24 | $886.98 | BENCH |

## 2. Mandatory PnL Decomposition & `0`-Funding Counterfactual Ablation (Baseline Friction)

| Strategy | Price PnL | Funding PnL | Fee Cost | Slippage Cost | Net PnL | 0-Fund Net PnL | 0-Fund Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `cs_funding_carry_3d_24h` | -$178.18 | $343.13 | -$205.12 | -$123.08 | -$163.25 | -$395.65 | -0.75 |
| `cs_funding_carry_7d_72h` | -$81.99 | $353.41 | -$102.01 | -$61.22 | $108.19 | -$172.47 | -0.18 |
| `cs_vol_adj_mom_7d_72h` | $622.42 | $56.42 | -$252.51 | -$151.53 | $274.80 | $222.58 | 0.43 |
| `cs_vol_adj_mom_14d_168h` | $994.77 | $61.73 | -$126.77 | -$76.07 | $853.66 | $771.16 | 0.94 |
| `cs_short_term_rev_24h` | -$246.39 | $14.92 | -$292.64 | -$175.58 | -$699.69 | -$686.09 | -2.65 |
| `cs_carry_mom_blend_72h` | $631.34 | $354.12 | -$253.46 | -$152.10 | $579.90 | $216.86 | 0.44 |

## 3. Placebo Verification (Inverted-Sign & 5-Seed Random Cross-Sectional Rank, Baseline Friction)

| Strategy | Strategy Sharpe | Inverted Sharpe | Inverted Net PnL | Random 5-Seed Median Sharpe | Random 5-Seed Max Sharpe | Beats Placebos |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| `cs_funding_carry_3d_24h` | -0.16 | -1.52 | -$583.72 | -2.43 | -2.07 | PASS |
| `cs_funding_carry_7d_72h` | 0.29 | -1.16 | -$512.85 | -1.18 | -0.58 | PASS |
| `cs_vol_adj_mom_7d_72h` | 0.48 | -1.40 | -$585.48 | -1.18 | -0.58 | PASS |
| `cs_vol_adj_mom_14d_168h` | 1.00 | -1.42 | -$591.11 | -0.17 | 0.18 | PASS |
| `cs_short_term_rev_24h` | -2.86 | -1.63 | -$624.75 | -2.43 | -2.07 | FAIL |
| `cs_carry_mom_blend_72h` | 0.84 | -1.99 | -$634.38 | -1.18 | -0.58 | PASS |

## 4. `$800` Sizing, Rebalance Deadband, Exchange Lot-Filter & Margin Audit

| Strategy | Orders | Deadband Skips | Min-Notional Skips | reduceOnly Exits | Delist Closes | Liquidations | Min Margin Buf | Max |Net Exp| | Exchange-Lot Net PnL | Exchange-Lot Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `cs_funding_carry_3d_24h` | 9247 | 16259 | 13 | 1 | 3 | 0 | 10.2x | 15.44% | -$161.56 | -0.16 |
| `cs_funding_carry_7d_72h` | 4458 | 4348 | 0 | 0 | 3 | 0 | 10.2x | 11.05% | $122.43 | 0.31 |
| `cs_vol_adj_mom_7d_72h` | 6986 | 2558 | 0 | 0 | 3 | 0 | 9.5x | 15.72% | $344.87 | 0.56 |
| `cs_vol_adj_mom_14d_168h` | 3362 | 803 | 0 | 0 | 1 | 0 | 9.0x | 18.00% | $686.47 | 0.88 |
| `cs_short_term_rev_24h` | 16802 | 4960 | 5714 | 110 | 1 | 0 | 10.7x | 50.83% | -$663.27 | -2.24 |
| `cs_carry_mom_blend_72h` | 6779 | 2705 | 0 | 0 | 1 | 0 | 10.2x | 14.02% | $632.01 | 0.89 |

## 5. Gate-by-Gate Audit Matrix

- **`cs_funding_carry_3d_24h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`cs_funding_carry_7d_72h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`cs_vol_adj_mom_7d_72h`:** FAILED (positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`cs_vol_adj_mom_14d_168h`:** FAILED (stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`cs_short_term_rev_24h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0, beats_inverted_sign_placebo, beats_5seed_random_placebo)
- **`cs_carry_mom_blend_72h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
