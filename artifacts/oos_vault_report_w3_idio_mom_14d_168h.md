# One-Shot Out-of-Sample Vault Verification — `w3_idio_mom_14d_168h` (`2025-01-01 → 2026-12-30 UTC`)

- **Generated (UTC):** `2026-12-30T13:19:56.166876+00:00`
- **Venue Model:** `binance_usdtm` (`$800` capital, `$10` min order / deadband)
- **Frozen Codebase SHA-256:** `1a933423e2154483e75147d698efe7f9409ab1c549b2c4fbfb7022642b68acc2`
- **Unlock Mode:** `HUMAN_OVERRIDE: User-authorized one-shot 2025-2026 OOS alpha persistence check on frozen w3_idio_mom_14d_168h`

## 1. Headline 2025–2026 OOS Results (Frozen Rules, Zero Re-Tuning)

| Variant | Net PnL | Total Ret | CAGR | Sharpe | Daily PF | 4h MaxDD | Cons. t-stat | BTC PnL Corr | Ann Turn | 2025 | 2026 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1.0x Baseline (`5+3 bps`) | $113.15 | 14.14% | 6.86% | 0.46 | 1.05 | 18.17% | 0.65 | -0.174 | 52.4x | $274.36 | -$161.21 |
| 1.0x `2x` Stress (`10+6 bps`) | $10.23 | 1.28% | 0.64% | 0.13 | 1.00 | 22.92% | 0.18 | -0.172 | 52.2x | $218.99 | -$208.76 |
| 1.0x `0`-Funding Ablation | $64.79 | 8.10% | 3.98% | 0.31 | 1.03 | 20.15% | 0.43 | -0.180 | 52.3x | $264.55 | -$199.76 |
| 1.0x Live Binance Lot Filters | $21.12 | 2.64% | 1.32% | 0.16 | 1.01 | 22.37% | 0.23 | -0.216 | 49.6x | $230.45 | -$209.33 |
| 1.0x `+4h` Execution Lag | -$5.89 | -0.74% | -0.37% | 0.07 | 1.00 | 22.98% | 0.10 | -0.173 | 52.1x | $183.44 | -$189.33 |
| 0.65x Gross Baseline | $31.58 | 3.95% | 1.96% | 0.22 | 1.02 | 14.54% | 0.31 | -0.158 | 33.1x | $157.54 | -$125.95 |
| 0.65x Gross `2x` Stress | -$21.20 | -2.65% | -1.34% | -0.05 | 0.98 | 18.21% | -0.07 | -0.153 | 33.1x | $133.57 | -$154.77 |
| Inverted-Sign Placebo (`-S`) | -$159.08 | -19.88% | -10.52% | -0.52 | 0.91 | 33.28% | -0.73 | +0.160 | 51.6x | -$237.34 | $78.26 |
| BTC B&H (w/ Perp Funding) | -$456.64 | -57.08% | -34.56% | -0.61 | 0.90 | 71.50% | -0.86 | +0.972 | 0.6x | -$97.24 | -$359.40 |
| BTC B&H (0-Funding Spot Eq) | -$389.71 | -48.71% | -28.45% | -0.50 | 0.91 | 66.34% | -0.71 | +0.972 | 0.5x | -$51.44 | -$338.27 |

## 2. OOS PnL Decomposition (`1.0x` Baseline vs `2x` Stress)

| Mode | Price PnL | Funding PnL | Fee Cost | Slippage Cost | Net PnL | Liquidations | Min Margin Buf | Delist Closes | Orders | Deadband Skips |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1.0x Baseline | $133.59 | $59.46 | -$49.93 | -$29.97 | $113.15 | 0 | 12.2x | 1 | 1964 | 771 |
| 1.0x 2x Stress | $123.92 | $35.43 | -$93.19 | -$55.94 | $10.23 | 0 | 12.2x | 1 | 1932 | 802 |
| 0.65x Baseline | $77.53 | $0.44 | -$28.98 | -$17.40 | $31.58 | 0 | 20.7x | 1 | 1778 | 930 |

## 3. OOS Placebo Comparison (`1.0x` Baseline)

- **Strategy OOS Sharpe / Net PnL:** `0.46` / `$113.15`
- **Inverted-Sign Placebo OOS Sharpe / Net PnL:** `-0.52` / `-$159.08` (Spread: `+0.97` Sharpe)
- **5-Seed Random Cross-Sectional Rank OOS Sharpe:** median `-0.46`, max `0.40`
