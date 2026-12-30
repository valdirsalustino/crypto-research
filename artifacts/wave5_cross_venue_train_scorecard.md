# Wave-5 Cross-Venue Perp Funding Arbitrage — Train Scorecard (`2021-01-01 → 2023-12-31 UTC`)

- **Generated (UTC):** `2026-12-30T14:42:42.296488+00:00`
- **Venue Model:** `binance_bybit_perps` (`$400` Binance + `$400` Bybit + escrow, `L_venue=1.5x`, live dual-venue lot filters **ON**)
- **Multiple-Testing Trials:** `M_family = 4`, `M_global = 22`
- **Frozen Codebase SHA-256:** `9ad519d172efb759b24bb0c2cf34c0d7115ee9a180f4f8aeed3af04a740168e8`
- **Temporal Vault Status:** `Validation (2024-01 → 2025-06)` & `Final Holdout (2025-07 → 2026-12)` **HARD LOCKED**

## 1. Headline Results — Baseline (`33 bps` RT) vs `2x` Stress (`66 bps` RT) vs Blended (`24.5 bps` RT)

| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t | DSR(4/22) | BTC Corr | Ann Turn | Cash % | 2021 | 2022 | 2023 | Gate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `w5_xv_top30_hyst_k2_vc` | Baseline (33bp RT) | $119.87 | 14.98% | 2.92 | 1.70 | 5.08% | 3.22 | 100% / 100% | +0.035 | 66.6x | 36.99% | $123.99 | -$22.23 | $18.11 |  |
| `w5_xv_top30_hyst_k2_vc` | 2x Stress (66bp RT) | -$72.26 | -9.03% | -1.61 | 0.76 | 17.06% | -1.92 | 0% / 0% | +0.056 | 68.0x | 36.99% | $36.09 | -$83.12 | -$25.23 | FAIL |
| `w5_xv_top30_hyst_k2_vc` | Blended 50% (24.5bp) | $161.70 | 20.21% | 3.93 | 2.14 | 2.80% | 4.30 | 100% / 100% | +0.030 | 66.8x | 36.99% | $140.86 | -$8.26 | $29.10 |  |
| `w5_xv_top50_hyst_k3_vc` | Baseline (33bp RT) | $96.64 | 12.08% | 2.81 | 1.65 | 3.75% | 3.19 | 100% / 100% | -0.003 | 61.4x | 28.86% | $107.95 | -$13.84 | $2.53 |  |
| `w5_xv_top50_hyst_k3_vc` | 2x Stress (66bp RT) | -$50.96 | -6.37% | -1.28 | 0.80 | 13.84% | -1.57 | 0% / 0% | +0.021 | 60.0x | 28.86% | $48.64 | -$65.56 | -$34.04 | FAIL |
| `w5_xv_top50_hyst_k3_vc` | Blended 50% (24.5bp) | $129.90 | 16.24% | 3.70 | 1.99 | 1.70% | 4.26 | 100% / 100% | -0.002 | 61.2x | 28.86% | $121.82 | -$1.44 | $9.51 |  |
| `w5_xv_top50_fast8h_k2_vc` | Baseline (33bp RT) | $35.90 | 4.49% | 0.75 | 1.14 | 11.12% | 0.99 | 60% / 26% | +0.030 | 121.6x | 41.22% | $80.51 | -$60.06 | $15.45 |  |
| `w5_xv_top50_fast8h_k2_vc` | 2x Stress (66bp RT) | -$204.98 | -25.62% | -3.98 | 0.49 | 29.53% | -5.50 | 0% / 0% | +0.071 | 120.9x | 41.22% | -$33.33 | -$138.47 | -$33.18 | FAIL |
| `w5_xv_top50_fast8h_k2_vc` | Blended 50% (24.5bp) | $105.28 | 13.16% | 2.20 | 1.50 | 6.65% | 2.85 | 100% / 97% | +0.033 | 121.5x | 41.22% | $107.76 | -$34.29 | $31.81 |  |
| `w5_xv_top30_always_in_k2` | Baseline (33bp RT) | $38.47 | 4.81% | 0.52 | 1.11 | 11.62% | 0.74 | 45% / 18% | +0.020 | 79.9x | 0.00% | $111.15 | -$25.48 | -$47.19 |  |
| `w5_xv_top30_always_in_k2` | 2x Stress (66bp RT) | -$162.13 | -20.27% | -1.97 | 0.66 | 28.14% | -2.87 | 0% / 0% | +0.023 | 77.7x | 0.00% | $36.72 | -$111.29 | -$87.55 | FAIL |
| `w5_xv_top30_always_in_k2` | Blended 50% (24.5bp) | $78.90 | 9.86% | 1.04 | 1.24 | 9.13% | 1.49 | 72% / 46% | +0.018 | 79.6x | 0.00% | $124.68 | -$10.98 | -$34.79 |  |
| `BTC B&H (w/ Perp Funding)` | Benchmark | -$159.36 | -19.92% | 0.60 | 0.99 | 100.00% | 1.04 | — | +0.951 | 0.5x | 0.00% | $52.32 | -$855.45 | $643.77 | BENCH |
| `BTC B&H (0-Fund Spot Eq)` | Benchmark | $368.73 | 46.09% | 0.52 | 1.03 | 77.11% | 0.90 | — | +0.951 | 0.3x | 0.00% | $476.42 | -$820.03 | $712.35 | BENCH |

## 2. Mandatory PnL Decomposition, `0`-Funding Ablation & `+4h` Lag Audit (Baseline)

| Strategy | Basis Price PnL | Funding PnL | BN Fee | BY Fee | Xfer Fee | Total Slip | Net PnL | 0-Fund Net / Sharpe | +4h Lag Net / Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| `w5_xv_top30_hyst_k2_vc` | $10.75 | $294.54 | -$44.67 | -$49.14 | -$38.00 | -$53.61 | $119.87 | -$150.17 / -6.49 | $92.86 / 2.20 |
| `w5_xv_top50_hyst_k3_vc` | -$4.37 | $261.54 | -$40.76 | -$44.83 | -$26.00 | -$48.94 | $96.64 | -$147.02 / -5.58 | $77.61 / 2.17 |
| `w5_xv_top50_fast8h_k2_vc` | $25.46 | $298.50 | -$76.67 | -$84.34 | -$35.00 | -$92.04 | $35.90 | -$226.40 / -6.81 | -$1.50 / -0.02 |
| `w5_xv_top30_always_in_k2` | -$16.70 | $312.96 | -$52.65 | -$57.93 | -$84.00 | -$63.19 | $38.47 | -$228.73 / -5.06 | $30.79 / 0.39 |

## 3. Placebo Verification (Inverted Direction & 5-Seed 30d Random Pairs, Baseline)

| Strategy | Strategy Sharpe / Net | Inverted-Dir Sharpe / Net | Random 5-Seed Median / Max Sharpe | Random Max Net | Beats Placebos |
| :--- | :---: | :---: | :---: | ---: | :---: |
| `w5_xv_top30_hyst_k2_vc` | 2.92 / $119.87 | -9.80 / -$354.50 | -2.53 / -0.87 | -$38.43 | PASS |
| `w5_xv_top50_hyst_k3_vc` | 2.81 / $96.64 | -10.50 / -$308.06 | -2.19 / -1.18 | -$53.72 | PASS |
| `w5_xv_top50_fast8h_k2_vc` | 0.75 / $35.90 | -10.61 / -$415.72 | -2.05 / -0.48 | -$18.42 | PASS |
| `w5_xv_top30_always_in_k2` | 0.52 / $38.47 | -6.77 / -$391.25 | -2.53 / -0.87 | -$38.43 | PASS |

## 4. Split-Collateral Execution, Escrow Transfers & Dual-Venue Safety Audit (`2x` Stress)

| Strategy | Orders | DB Skips | Xfers | Trims | De-Peg Exits | Delists | BN / BY Liqs | Min BN Buf | Min BY Buf | Max |Unit Delta| |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: |
| `w5_xv_top30_hyst_k2_vc` | 1286 | 588 | 42 | 2 | 1 | 0 | 0 / 0 | 8.51x | 4.06x | 0.00% |
| `w5_xv_top50_hyst_k3_vc` | 1548 | 1072 | 27 | 0 | 1 | 1 | 0 / 0 | 6.91x | 2.41x | 0.00% |
| `w5_xv_top50_fast8h_k2_vc` | 2272 | 2124 | 34 | 1 | 1 | 1 | 0 / 0 | 8.04x | 4.94x | 0.00% |
| `w5_xv_top30_always_in_k2` | 2176 | 1228 | 71 | 2 | 4 | 0 | 0 / 0 | 5.33x | 2.88x | 0.00% |

## 5. Gate-by-Gate Audit Matrix

- **`w5_xv_top30_hyst_k2_vc`:** FAILED (positive_full_cycle_net_pnl, yearly_baseline_floor_ok, yearly_stress_2x_floor_ok, min_active_positive_years, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_6pct, stress_2x_t_stat_ge_2_0)
- **`w5_xv_top50_hyst_k3_vc`:** FAILED (positive_full_cycle_net_pnl, yearly_baseline_floor_ok, yearly_stress_2x_floor_ok, min_active_positive_years, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_6pct, stress_2x_t_stat_ge_2_0)
- **`w5_xv_top50_fast8h_k2_vc`:** FAILED (positive_full_cycle_net_pnl, yearly_baseline_floor_ok, yearly_stress_2x_floor_ok, min_active_positive_years, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_6pct, stress_2x_t_stat_ge_2_0)
- **`w5_xv_top30_always_in_k2`:** FAILED (positive_full_cycle_net_pnl, yearly_baseline_floor_ok, yearly_stress_2x_floor_ok, min_active_positive_years, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_max_dd_le_6pct, stress_2x_t_stat_ge_2_0)
