# Wave-1 In-Sample Scorecard (`2022-01-01 → 2024-12-31 UTC`, OOS Vault LOCKED)

- **Generated (UTC):** `2026-12-30T00:21:39.134207+00:00`
- **Venue Model:** `binance_usdtm` (`$800` capital, `1.0x` market-neutral gross, `$10` min order / deadband)
- **Frozen Codebase SHA-256:** `be1a86ee48b640889a69bdd37560b29d353ff7e3f2405953974641c9b7c5dde4`
- **OOS Vault (`2025-01-01 → 2026-12-31`):** `LOCKED` (untouched)

## 1. Headline IS Results — Baseline (`5 bps` Taker + `3 bps` Slip) vs `2x` Friction Stress (`10 bps` + `6 bps`)

| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t-stat | BTC PnL Corr | Ann Turn | 2022 | 2023 | 2024 | IS Gate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `cs_funding_carry_3d_24h` | Baseline | -$56.76 | -7.10% | -0.05 | 0.98 | 31.40% | -0.09 | -0.023 | 136.2x | -$68.73 | -$50.04 | $62.01 |  |
| `cs_funding_carry_3d_24h` | 2x Stress | -$270.28 | -33.78% | -0.69 | 0.89 | 48.92% | -1.20 | -0.007 | 134.1x | -$131.06 | -$120.03 | -$19.19 | FAIL |
| `cs_funding_carry_7d_72h` | Baseline | $154.59 | 19.32% | 0.42 | 1.06 | 21.92% | 0.73 | +0.000 | 59.3x | -$82.74 | $22.91 | $214.42 |  |
| `cs_funding_carry_7d_72h` | 2x Stress | $47.10 | 5.89% | 0.20 | 1.02 | 23.58% | 0.34 | +0.005 | 59.1x | -$123.52 | $3.63 | $166.98 | FAIL |
| `cs_vol_adj_mom_7d_72h` | Baseline | $229.84 | 28.73% | 0.54 | 1.06 | 31.99% | 0.93 | +0.003 | 112.3x | $147.36 | $93.39 | -$10.91 |  |
| `cs_vol_adj_mom_7d_72h` | 2x Stress | -$5.82 | -0.73% | 0.08 | 1.00 | 35.73% | 0.14 | +0.011 | 111.3x | $63.71 | $3.79 | -$73.32 | FAIL |
| `cs_vol_adj_mom_14d_168h` | Baseline | $546.77 | 68.35% | 1.03 | 1.16 | 20.33% | 1.78 | +0.035 | 53.1x | $99.66 | $120.39 | $326.73 |  |
| `cs_vol_adj_mom_14d_168h` | 2x Stress | $413.75 | 51.72% | 0.84 | 1.13 | 21.12% | 1.45 | +0.039 | 53.0x | $71.00 | $79.59 | $263.16 | FAIL |
| `cs_short_term_rev_24h` | Baseline | -$602.17 | -75.27% | -2.55 | 0.66 | 76.71% | -4.42 | +0.032 | 469.2x | -$384.06 | -$134.87 | -$83.24 |  |
| `cs_short_term_rev_24h` | 2x Stress | -$666.82 | -83.35% | -4.36 | 0.48 | 83.41% | -7.55 | +0.036 | 394.8x | -$525.42 | -$107.29 | -$34.12 | FAIL |
| `cs_carry_mom_blend_72h` | Baseline | $427.28 | 53.41% | 0.92 | 1.13 | 21.42% | 1.58 | -0.011 | 103.7x | $183.26 | -$34.73 | $278.76 |  |
| `cs_carry_mom_blend_72h` | 2x Stress | $163.31 | 20.41% | 0.45 | 1.05 | 27.35% | 0.77 | +0.011 | 102.9x | $111.24 | -$108.21 | $160.28 | FAIL |
| `BTC B&H (w/ Perp Funding)` | Benchmark | $612.30 | 76.54% | 0.62 | 1.08 | 69.61% | 1.05 | +0.897 | 0.4x | -$536.53 | $403.28 | $745.54 | BENCH |
| `BTC B&H (0-Funding Spot Eq)` | Benchmark | $818.88 | 102.36% | 0.70 | 1.11 | 67.26% | 1.19 | +0.897 | 0.4x | -$514.34 | $446.24 | $886.98 | BENCH |

## 2. Mandatory PnL Decomposition & `0`-Funding Counterfactual Ablation (Baseline Friction)

| Strategy | Price PnL | Funding PnL | Fee Cost | Slippage Cost | Net PnL | 0-Fund Net PnL | 0-Fund Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `cs_funding_carry_3d_24h` | -$64.31 | $250.10 | -$151.59 | -$90.96 | -$56.76 | -$277.30 | -0.72 |
| `cs_funding_carry_7d_72h` | $23.03 | $243.90 | -$70.20 | -$42.13 | $154.59 | -$50.13 | -0.03 |
| `cs_vol_adj_mom_7d_72h` | $451.95 | $36.85 | -$161.84 | -$97.12 | $229.84 | $190.43 | 0.47 |
| `cs_vol_adj_mom_14d_168h` | $629.94 | $40.23 | -$77.12 | -$46.27 | $546.77 | $507.95 | 0.97 |
| `cs_short_term_rev_24h` | -$172.49 | $11.36 | -$275.64 | -$165.39 | -$602.17 | -$608.40 | -2.68 |
| `cs_carry_mom_blend_72h` | $453.99 | $224.75 | -$157.15 | -$94.31 | $427.28 | $187.68 | 0.50 |

## 3. Placebo Verification (Inverted-Sign & 5-Seed Random Cross-Sectional Rank, Baseline Friction)

| Strategy | Strategy Sharpe | Inverted Sharpe | Inverted Net PnL | Random 5-Seed Median Sharpe | Random 5-Seed Max Sharpe | Beats Placebos |
| :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| `cs_funding_carry_3d_24h` | -0.05 | -1.56 | -$466.26 | -2.51 | -1.98 | PASS |
| `cs_funding_carry_7d_72h` | 0.42 | -1.24 | -$403.25 | -1.17 | -0.58 | PASS |
| `cs_vol_adj_mom_7d_72h` | 0.54 | -1.38 | -$451.85 | -1.17 | -0.58 | PASS |
| `cs_vol_adj_mom_14d_168h` | 1.03 | -1.38 | -$448.09 | 0.00 | 0.11 | PASS |
| `cs_short_term_rev_24h` | -2.55 | -1.61 | -$494.41 | -2.51 | -1.98 | FAIL |
| `cs_carry_mom_blend_72h` | 0.92 | -2.10 | -$525.17 | -1.17 | -0.58 | PASS |

## 4. `$800` Sizing, Rebalance Deadband, Exchange Lot-Filter & Margin Audit

| Strategy | Orders | Deadband Skips | Min-Notional Skips | reduceOnly Exits | Delist Closes | Liquidations | Min Margin Buf | Max |Net Exp| | Exchange-Lot Net PnL | Exchange-Lot Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `cs_funding_carry_3d_24h` | 8483 | 17009 | 28 | 10 | 2 | 0 | 17.0x | 12.59% | -$93.85 | -0.14 |
| `cs_funding_carry_7d_72h` | 3927 | 4873 | 6 | 1 | 2 | 0 | 16.1x | 9.29% | $135.92 | 0.38 |
| `cs_vol_adj_mom_7d_72h` | 6353 | 3188 | 3 | 0 | 2 | 0 | 15.6x | 11.42% | $260.62 | 0.59 |
| `cs_vol_adj_mom_14d_168h` | 3045 | 1119 | 1 | 2 | 0 | 0 | 14.6x | 12.89% | $452.16 | 0.91 |
| `cs_short_term_rev_24h` | 19124 | 5833 | 3319 | 166 | 2 | 0 | 16.6x | 28.29% | -$590.95 | -2.50 |
| `cs_carry_mom_blend_72h` | 6083 | 3399 | 3 | 1 | 1 | 0 | 15.9x | 11.38% | $373.40 | 0.84 |

## 5. Gate-by-Gate Audit Matrix

- **`cs_funding_carry_3d_24h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`cs_funding_carry_7d_72h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`cs_vol_adj_mom_7d_72h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`cs_vol_adj_mom_14d_168h`:** FAILED (stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
- **`cs_short_term_rev_24h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0, beats_inverted_sign_placebo, beats_5seed_random_placebo)
- **`cs_carry_mom_blend_72h`:** FAILED (positive_all_3_is_years_baseline, positive_all_3_is_years_stress_2x, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_15pct, stress_2x_t_stat_ge_2_0)
