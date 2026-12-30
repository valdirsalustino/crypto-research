# Stage-1 Validation Vault — `w4_sp_majors_btc_eth_k2` (`2024-01-01 → 2025-06-30 UTC`)

- **Generated (UTC):** `2026-12-30T14:55:41.504262+00:00`
- **Venue Model:** `binance_spot_perp` (`$800` segregated Spot + Futures wallets, `L_perp=2.5x`, live exchange lot filters **ON**)
- **Multiple-Testing Trials:** `M_family = 4`, `M_global = 18`
- **Frozen Codebase SHA-256:** `9ad519d172efb759b24bb0c2cf34c0d7115ee9a180f4f8aeed3af04a740168e8`
- **Temporal Vault Status:** `Validation` unlocked once; `Final Holdout (2025-07 → 2026-12)` remains **DOUBLE-LOCKED**

## 1. Headline Results — Baseline (`42 bps` RT) vs `2x` Stress (`84 bps` RT) vs Blended (`35 bps` RT)

| Strategy | Mode | Net PnL | Total Ret | Sharpe | Daily PF | 4h MaxDD | Cons. t | DSR(4/18) | BTC Corr | Ann Turn | Cash % | 2024 | 2025 | Gate |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `w4_sp_majors_btc_eth_k2` | Baseline (42bp RT) | $62.31 | 7.79% | 10.41 | 11.06 | 0.27% | 6.35 | 100% / 100% | -0.007 | 5.7x | 38.21% | $58.06 | $4.25 |  |
| `w4_sp_majors_btc_eth_k2` | 2x Stress (84bp RT) | $54.32 | 6.79% | 7.67 | 5.53 | 0.58% | 5.36 | 100% / 100% | -0.006 | 5.8x | 38.21% | $51.74 | $2.58 | **PASS** |
| `w4_sp_majors_btc_eth_k2` | Blended BNB (35bp) | $63.29 | 7.91% | 10.77 | 12.84 | 0.23% | 6.47 | 100% / 100% | -0.007 | 5.8x | 38.21% | $58.95 | $4.35 |  |
| `BTC B&H (w/ Perp Funding)` | Benchmark | $1,029.35 | 128.67% | 1.27 | 1.15 | 35.14% | 1.56 | — | +0.973 | 0.4x | 0.00% | $813.56 | $215.79 | BENCH |
| `BTC B&H (0-Fund Spot Eq)` | Benchmark | $1,223.98 | 153.00% | 1.47 | 1.18 | 30.70% | 1.79 | — | +0.973 | 0.4x | 0.00% | $968.02 | $255.96 | BENCH |

## 2. Mandatory PnL Decomposition, `0`-Funding Ablation & `+4h` Lag Audit (Baseline)

| Strategy | Basis Price PnL | Funding PnL | Spot Fee | Perp Fee | Total Slip | Net PnL | 0-Fund Net / Sharpe | +4h Lag Net / Sharpe |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |
| `w4_sp_majors_btc_eth_k2` | $1.09 | $68.87 | -$3.64 | -$1.82 | -$2.18 | $62.31 | -$5.81 / -1.73 | $62.01 / 10.41 |

## 3. Placebo Verification (Worst-Carry Selection & 5-Seed 30d Random Pairs, Baseline)

| Strategy | Strategy Sharpe / Net | Worst-Carry Sharpe / Net | Random 5-Seed Median / Max Sharpe | Random Max Net | Beats Placebos |
| :--- | :---: | :---: | :---: | ---: | :---: |
| `w4_sp_majors_btc_eth_k2` | 10.41 / $62.31 | -7.07 / -$100.74 | 1.23 / 2.61 | $33.46 | PASS |

## 4. `$800` Segregated Two-Wallet Execution, Margin Defense & Safety Audit (`2x` Stress)

| Strategy | Orders | Deadband Skips | Min-Not Skips | Int. Xfers | Margin Trims | Delists | Fut Liqs | Min Fut Buf | Max |Unit Delta| |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `w4_sp_majors_btc_eth_k2` | 90 | 598 | 3 | 765 | 2 | 0 | 0 | 4.22x | 0.00% |

## 5. Gate-by-Gate Audit Matrix

- **`w4_sp_majors_btc_eth_k2`:** ALL GATES PASSED
