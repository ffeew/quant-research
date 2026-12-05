# Next-candidate screen (sector ETFs, signals only) and the DSR bar

**Status:** research  
**Verdict:** none of the screened candidates passes all three screens; the recommendation was not to
pre-register the best one (C1, sector relative strength). No return, PnL or Sharpe was computed.

## Method
A frozen spec was written before any count. Three screens, on signals and costs only: (1) the cost
drag against a published edge, (2) G7 and G6 counts, (3) the DSR bar against a haircut published
Sharpe (0.40 x the in-sample figure). Data: 10 sector SPDRs (XLRE from 2016-11), SPY and BIL, daily
adjusted bars up to 2022-02-28. First signal 2001-01-31, monthly, fills at the next open, T = 253
months, $10M notional.

## Candidates
- **C1** sector relative strength, long-only: top N of the 10 SPDRs by trailing L-month return,
  equal weight (Faber 2010). Primary L = 12, N = 3.
- **C2** sector breadth trend: 1/10 per sector above its 10-month mean, else BIL. Overlaps the H5b
  sector variants (only the weighting differs), so it could be read as a re-run.
- **C3** cross-asset time-series momentum (Moskowitz, Ooi, Pedersen 2012): not screenable, as it
  needs EFA, EEM, TLT, IEF, GLD, DBC/GSG and VNQ, which were not in the data.
- **C4** the twin-share-class idea: parked, not screened.

## Results
| config | role | one-way turnover / yr | cost drag at 1x / 2x / 3x (%/yr) | cost screen | trade legs (months with a trade) | trades above 1% ADV |
|---|---|---|---|---|---|---|
| C1 L12 N3 | primary | 2.83 | 0.24 / 0.48 / 0.72 | pass all | 930 (252) | 248 |
| C1 L6 N3 | neighbour | 3.58 | 0.31 / 0.62 / 0.92 | pass all | 978 (252) | 286 |
| C1 combined N3 | neighbour | 4.23 | 0.36 / 0.72 / 1.08 | rejected at 3x | 1020 (252) | 340 |
| C1 grid (8: L 10 or 14, N 2 or 4) | grid | 1.88 to 3.53 | 0.16 to 0.30 at 1x | pass all | 617 to 1185 | 188 to 252 |
| C2 equal weight, 10 months | overlap | 1.39 | 0.13 / 0.25 / 0.38 | no published edge | 1967 (241) | 204 |

- G7 passes for C1: 253 monthly rebalance periods (cross-sectional rule: >= 30) and 930 leg trades.
- G6 fails at $10M for every C1 configuration and for C2: full one-third sector swaps are too large
  for early sector-SPDR volume. For the C1 primary the above-1% trades by leg are XLB 43, XLE 8, XLF 21,
  XLI 18, XLK 26, XLP 29, XLRE 5, XLU 30, XLV 33, XLY 35. Alpha Vantage volume is unverified.
- DSR bar: C1 adds 11 trials (1 primary, 2 neighbours, 8 grid), so the cumulative N becomes 250
  (from 239) at T = 253. With the variance and deflation terms at their lowest possible floors,
  the bar is 0.2844 per month, which is 0.985 annualized. The haircut published Sharpe is
  0.40 x 0.54 = 0.22 (the 0.54 is a secondary source), a gap of about 0.77 annualized. C3 for
  reference: a published Sharpe above 1 gross on 58 futures is about 0.40 after the haircut, also
  short of the bar, and an ETF subset has less breadth.

## Conclusion
The binding problem is the DSR bar at a cumulative N of about 250, not costs. Candidates need a
much larger edge or a much smaller trial count to clear it. Recommendation: do not pre-register C1.

## Sources
Numbers above are copied from the frozen screen output and the next-pick memo.
