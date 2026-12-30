# Stage-2 Final Holdout Vault — `w4_sp_majors_btc_eth_k2` (`2025-07-01 → 2026-12-30 UTC`)

- **Generated (UTC):** `2026-12-30T14:57:53.025538+00:00`
- **Venue Model:** `binance_spot_perp` (`$800` segregated Spot + Futures wallets, `L_perp=2.5x`, live exchange lot filters **ON**)
- **Multiple-Testing Trials:** `M_family = 4`, `M_global = 18`
- **Frozen Codebase SHA-256:** `9ad519d172efb759b24bb0c2cf34c0d7115ee9a180f4f8aeed3af04a740168e8`
- **Temporal Vault Status:** One-shot Final Holdout completed; next step is 4-week live paper forward test in `2027`

## 1. Headline Results — Baseline (`42 bps` RT) vs `2x` Stress (`84 bps` RT) vs Blended (`35 bps` RT)

| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t | DSR(4/18) | BTC Corr | Ann Turn | Cash % | 2025 | 2026 | Gate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `w4_sp_majors_btc_eth_k2` | Baseline (42bp RT) | $0.00 | 0.00% | 0.00 | 0.00 | 0.00% | 0.00 | 0% / 0% | +0.000 | 0.0x | 100.00% | $0.00 | $0.00 |  |
| `w4_sp_majors_btc_eth_k2` | 2x Stress (84bp RT) | $0.00 | 0.00% | 0.00 | 0.00 | 0.00% | 0.00 | 0% / 0% | +0.000 | 0.0x | 100.00% | $0.00 | $0.00 | FAIL |
| `w4_sp_majors_btc_eth_k2` | Blended BNB (35bp) | $0.00 | 0.00% | 0.00 | 0.00 | 0.00% | 0.00 | 0% / 0% | +0.000 | 0.0x | 100.00% | $0.00 | $0.00 |  |
| `BTC B&H (w/ Perp Funding)` | Benchmark | -$479.81 | -59.98% | -1.01 | 0.84 | 70.27% | -1.24 | — | +0.966 | 0.9x | 0.00% | -$170.30 | -$309.51 | BENCH |
| `BTC B&H (0-Fund Spot Eq)` | Benchmark | -$437.16 | -54.64% | -0.93 | 0.85 | 66.35% | -1.13 | — | +0.966 | 0.9x | 0.00% | -$146.16 | -$291.00 | BENCH |

## 2. Mandatory PnL Decomposition, `0`-Funding Ablation & `+4h` Lag Audit (Baseline)

| Strategy | Basis Price PnL | Funding PnL | Spot Fee | Perp Fee | Total Slip | Net PnL | 0-Fund Net / Sharpe | +4h Lag Net / Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| `w4_sp_majors_btc_eth_k2` | $0.00 | $0.00 | -$0.00 | -$0.00 | -$0.00 | $0.00 | $0.00 / 0.00 | $0.00 / 0.00 |

## 3. Placebo Verification (Worst-Carry Selection & 5-Seed 30d Random Pairs, Baseline)

| Strategy | Strategy Sharpe / Net | Worst-Carry Sharpe / Net | Random 5-Seed Median / Max Sharpe | Random Max Net | Beats Placebos |
| :--- | :---: | :---: | :---: | ---: | :---: |
| `w4_sp_majors_btc_eth_k2` | 0.00 / $0.00 | -4.68 / -$283.20 | -2.95 / -2.36 | -$26.50 | PASS |

## 4. `$800` Segregated Two-Wallet Execution, Margin Defense & Safety Audit (`2x` Stress)

| Strategy | Orders | Deadband Skips | Min-Not Skips | Int. Xfers | Margin Trims | Delists | Fut Liqs | Min Fut Buf | Max |Unit Delta| |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `w4_sp_majors_btc_eth_k2` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | inf | 0.00% |

## 5. Gate-by-Gate Audit Matrix

- **`w4_sp_majors_btc_eth_k2`:** FAILED (positive_full_cycle_net_pnl, min_active_positive_years, stress_2x_sharpe_ge_1_0, stress_2x_pf_ge_1_20, stress_2x_t_stat_ge_2_0)
