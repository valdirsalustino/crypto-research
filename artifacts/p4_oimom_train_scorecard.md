# Priority 4 (OI-Confirmed Momentum & Volatility-Breakout) — Tier-1 Train Scorecard

- **Evaluation Window:** `2021-11-06 → 2024-01-01 UTC`
- **Codebase SHA-256:** `425a22e51d8508dd`
- **Primary Truth Gate:** Spot-anchored (`quote_reference="spot"`) Pepperstone CFD fills at **`$25` stress spread + `0.5 bps` slip + `-$24.17/lot` rollover swap + Sat/Sun UTC blackout**

## Summary Table — Spot-Anchored Pepperstone (`$15` Base vs. `$25` Stress) & Perp Audit

| Strategy | Trades (L/S) | Spot `$15` Net | Spot `$25` Net | Spot `$25` PF | Spot `$25` Sharpe | `t_cons` | DSR | MaxDD | Long Exp | Short Exp | Perp `$25` Net | Gate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `p4_oi_breakout_core` | 267 (113/154) | $-99.93 | $-133.20 | 0.88 | -0.52 | -0.76 | 3.8% | 21.31% | $+0.49 | $-1.23 | $-136.67 | FAIL (3/7) |
| `p4_oi_impulse_cont` | 210 (77/133) | $-104.54 | $-132.71 | 0.84 | -0.70 | -1.02 | 2.2% | 19.58% | $+0.09 | $-1.05 | $-140.92 | FAIL (3/7) |
| `p4_oi_squeeze_vol_exp` | 185 (108/77) | $-186.93 | $-247.26 | 0.71 | -1.31 | -1.92 | 0.3% | 24.73% | $-1.24 | $-1.48 | $-274.14 | FAIL (1/7) |
| `p4_oi_breakout_trail` | 263 (112/151) | $+124.95 | $+32.56 | 1.03 | 0.18 | 0.26 | 21.1% | 17.59% | $+1.10 | $-0.60 | $+36.12 | FAIL (3/7) |
| `p4_breakout_no_oi_control` | 555 (280/275) | $-376.26 | $-424.40 | 0.78 | -1.40 | -2.06 | 0.2% | 47.39% | $-0.53 | $-1.00 | $-443.85 | FAIL (1/7) |

## Cost Decomposition, Sizing & Yearly Breakdown (Spot `$25` Stress)

| Strategy | WinRate | Avg R | Avg Hold (m) | Gross PnL | Spread+Slip | Rollover Swap | Lot-Floor Skips | Yearly Net PnL | Failed Checks |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :--- |
| `p4_oi_breakout_core` | 36.7% | -0.048R | 379.2m | $+63.17 | -$148.03 | $-48.34 | 4 | 2021: $-42.82, 2022: $-67.78, 2023: $-22.60 | min_pf_stress25, min_t_stat_stress25, max_dd_stress25, short_positive_expectancy |
| `p4_oi_impulse_cont` | 38.1% | -0.064R | 335.6m | $+19.49 | -$118.35 | $-33.84 | 0 | 2021: $-11.92, 2022: $-67.97, 2023: $-52.82 | min_pf_stress25, min_t_stat_stress25, max_dd_stress25, short_positive_expectancy |
| `p4_oi_squeeze_vol_exp` | 31.9% | -0.148R | 302.6m | $-106.52 | -$126.48 | $-14.26 | 0 | 2021: $-44.20, 2022: $-34.44, 2023: $-168.63 | min_pf_stress25, min_t_stat_stress25, max_dd_stress25, long_positive_expectancy, short_positive_expectancy, beats_no_oi_control |
| `p4_oi_breakout_trail` | 37.6% | +0.018R | 425.4m | $+247.46 | -$162.46 | $-52.45 | 6 | 2021: $-14.37, 2022: $-3.21, 2023: $+50.14 | min_pf_stress25, min_t_stat_stress25, max_dd_stress25, short_positive_expectancy |
| `p4_breakout_no_oi_control` | 33.9% | -0.095R | 371.4m | $-69.14 | -$265.35 | $-89.91 | 11 | 2021: $-123.22, 2022: $-205.10, 2023: $-96.07 | min_pf_stress25, min_t_stat_stress25, max_dd_stress25, long_positive_expectancy, short_positive_expectancy, beats_no_oi_control |
