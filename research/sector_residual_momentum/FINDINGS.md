# H4: monthly sector-SPDR residual momentum vs SPY

**Status:** failed  
**Verdict:** FAILED on DEV, final (one run, no variants, no rerun). Net Sharpe -0.010 on the primary
path. The holdout was never read.

## Hypothesis
Sector ETFs whose SPY-residual return was high over months t-12..t-2 keep outperforming SPY over
month t (industry momentum, residualized on the market to strip the rebound-crash component).

## Design (registered)
- Tradable: the 11 Select Sector SPDRs (XLRE and XLC enter when they have enough history). SPY is
  the regressor and benchmark only and is never traded.
- 12-month lookback, 1-month skip, 36-month beta window (minimum 24). Monthly, signal from the prior
  month-end close, fill at the first session's close. Equal weight, dollar-neutral: long the top K and
  short the bottom K at 1/(2K) each, gross 1.0. Primary K = 3, sensitivity K = 2.
- DEV evaluation 2018-01-02 to 2022-02-28 (50 monthly rebalances), a one-month embargo to
  2022-03-29, holdout 2022-03-30 onward (one read only; not opened).
- DSR with N = 228 trials and T = 50 months.

## Results (DEV, primary path N5: 2% borrow)
| item | value |
|---|---|
| net Sharpe | -0.010 |
| gross Sharpe | 0.160 |
| NW t of mean (net) | -0.022 |
| net Sharpe at 2x cost | -0.065 |
| net alpha vs SPY | 0.49%/yr (NW t 0.12) |
| gross alpha vs SPY | 1.98%/yr (NW t 0.50) |
| cost drag | 1.50%/yr (ratio to gross alpha 0.755; cap 1/3) |
| borrow | 1.01%/yr, the larger part of the drag |
| turnover | 6.10 per year |
| max drawdown (net) | -19.2% |
| DSR | 0.0022 (null term binds: 0.0204 vs cross-config 0.0046) |
| PBO (disclosure only) | 0.429 |

- Neighbourhood: median net Sharpe 0.077; K = 2 sensitivity 0.146. The nine paths N1 to N9
  give net Sharpe 0.376, 0.077, 0.152, 0.250, -0.010, -0.133, 0.215, -0.068, -0.271.
- Gates: G1, G3, G4, G5 and G6 fail; only G2 (alpha reported) passes.
- The DSR bar at this trial count implies an annualized Sharpe of about 2.3.

## Lesson
With H1, H2 and H4 all failing, the gross edge is small and costs or borrow consume most of it.

## Code
The sealed H4 runner is desk-pinned and is not republished. Result values are from its run summary.

## Sources
Numbers above are copied from the H4 DEV run summary and the H4 close note.
