# Priority 3 (OI-Flush + Basis Dislocation Reclaim) — Tier-1 Train Scorecard

- **Evaluation Window:** `2021-11-06 → 2024-01-01 UTC`
- **Codebase SHA-256:** `c0256f3ae11d7e05`
- **Primary Truth Gate:** Spot-anchored (`quote_reference="spot"`) Pepperstone CFD fills at **`$25` stress spread + `0.5 bps` slip + `-$24.17/lot` rollover swap + Sat/Sun UTC blackout**
- **Diagnostic Audit:** Perp-anchored (`quote_reference="perp"`) column exposes any phantom Perp-only wick snapback.

## Summary Table — Spot-Anchored Pepperstone (`$15` Base vs. `$25` Stress) & Perp-Wick Audit

| Strategy | Trades (L/S) | Arms | Spot `$15` Net | Spot `$25` Net | Spot `$25` PF | Spot `$25` Sharpe | Spot `$25` t_cons | Spot `$25` MaxDD | Long Exp | Short Exp | Perp `$25` Net *(Phantom Check)* | Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `p3_oiflush_15m_fast` | 43 (22/21) | 56 | $-53.50 | $-54.52 | 0.78 | -0.49 | -0.66 | 7.45% | $-2.64 | $+0.17 | $-76.37 | FAIL (4/7) |
| `p3_oiflush_60m_core` | 25 (13/12) | 32 | $+24.41 | $+25.88 | 1.21 | 0.30 | 0.43 | 4.78% | $-0.71 | $+2.93 | $-2.49 | FAIL (3/7) |
| `p3_oiflush_dual_15m60m` | 37 (17/20) | 49 | $-51.41 | $-53.12 | 0.75 | -0.49 | -0.67 | 9.68% | $-1.94 | $-1.01 | $-101.38 | FAIL (1/7) |
| `p3_price_basis_no_oi_control` | 129 (64/65) | 172 | $-152.08 | $-177.72 | 0.73 | -1.08 | -1.44 | 19.48% | $-1.10 | $-1.65 | $-199.28 | FAIL (1/7) |

## Cost Decomposition, Sizing & Yearly Breakdown (Spot `$25` Stress)

| Strategy | WinRate | Avg R | Avg Hold (m) | Gross PnL | Spread+Slip | Rollover Swap | Lot-Floor Skips | Yearly Net PnL | Failed Checks |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |
| `p3_oiflush_15m_fast` | 32.6% | -0.124R | 64.9m | $-10.21 | -$37.78 | $-6.53 | 0 | 2021: $-17.17, 2022: $-5.12, 2023: $-32.23 | min_pf_stress25, min_t_stat_stress25, long_positive_expectancy |
| `p3_oiflush_60m_core` | 44.0% | +0.109R | 91.9m | $+49.76 | -$19.29 | $-4.59 | 0 | 2021: $-8.24, 2022: $+18.21, 2023: $+15.91 | min_trades, min_pf_stress25, min_t_stat_stress25, long_positive_expectancy |
| `p3_oiflush_dual_15m60m` | 32.4% | -0.141R | 71.9m | $-15.05 | -$32.52 | $-5.56 | 0 | 2021: $-17.17, 2022: $-34.74, 2023: $-1.21 | min_trades, min_pf_stress25, min_t_stat_stress25, max_dd_stress25, long_positive_expectancy, short_positive_expectancy |
| `p3_price_basis_no_oi_control` | 32.6% | -0.146R | 88.3m | $-53.19 | -$112.94 | $-11.60 | 0 | 2021: $-15.81, 2022: $-88.60, 2023: $-73.31 | min_pf_stress25, min_t_stat_stress25, max_dd_stress25, long_positive_expectancy, short_positive_expectancy, beats_no_oi_control |
