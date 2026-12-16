# H5b: SPY volatility target x 10-month trend, long-only (with sector variants)

**Status:** closed (not run)  
**Verdict:** CLOSED before any DEV return was computed. The signals-only pre-flight found 71 trade
fills for the primary configuration, below the registered minimum of 100 (G7). The DEV run was
never spent. No return, PnL or Sharpe ratio was computed; the holdout (2022-03-30 onward) was not read.

## Hypothesis
A long-only SPY position sized to a target volatility and switched to cash (BIL) when SPY is below
its 10-month mean earns a net Sharpe above 0.85 after costs on DEV 2001-2022-02.

## Design (registered)
- Signal at the month-end close, fill at the next session's open; 256 monthly signals from
  2000-10-31 to 2022-01-31. DEV data end 2022-02-28; later dates stop the code (embargo and holdout).
- Grid on SPY: vol target 12 / 15 / 18% x trend window 8 / 10 / 12 months; weight =
  min(1, target / (63-day vol x sqrt 252)) x trend. Primary `G_v15_t10`.
- Sector variants `P` and `N1`: the 10 sector SPDRs (XLRE from 2016-08-31), inverse 63 / 126-day
  vol, per-name cap 0.25.
- Costs per side: SPY 3 bps; XLK, XLF, XLE, XLV, XLI, XLP, XLU 4; XLY, XLB, XLRE 5; BIL 5.
- Gates included G6 (every trade <= 1% of 20-day ADV at $10M) and G7 (>= 100 trade fills).

## Results (signals only)
- Primary `G_v15_t10`: 71 trade fills (< 100, G7 fail) and 42 trades above 1% of 20-day ADV (G6 fail).
- The pre-flight matched the earlier pre-screen counts for all 11 configurations.
- G7 was not relaxed after the count was seen. Treating BIL as cash would not have rescued G6.
- Trial count N unchanged at 239.

## Lesson
Compute the G6 and G7 signal counts (trades and ADV-cap hits) in the pre-screen, before writing
the pre-registration.

## Code
- `quant_research.strategies.etf_vol_target_trend.signals`: the configuration grid, date guards,
  monthly state, target weights, next-open fill plan and aggregate signal statistics. It forms no
  returns. The sealed runner's DEV evaluation, process pins and audit wrapper are not part of this
  change, because the runner never executed past the pre-flight.
- Tests: `tests/strategies/etf_vol_target_trend` (synthetic panel).
- Config: `configs/etf_vol_target_trend.toml`

## Sources
Numbers above are from the H5b close note and the signals-only pre-flight.
