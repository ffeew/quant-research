# News-sentiment dispersion and next-week sector volatility (forward-only study)

**Status:** in_progress  
**Verdict:** none. The study is prospective and is scored once, on 2027-12-03. No statistic that
joins the signal and the target has been computed. Code and its tests are in the repo; data
collection is under way.

## Hypothesis (one-sided)
Higher cross-sectional dispersion of news sentiment across the constituents of a GICS sector in
week w predicts higher realized volatility of that sector's SPDR ETF in week w+1, beyond the
sector's own lagged realized volatility and its mean sentiment. H0: the dispersion coefficient
is <= 0. A negative coefficient is a FAIL, not a reverse finding.

## Why forward-only
Every historical news window available to the desk had already been used or sealed. The study
therefore uses no historical news: only items with `time_published` on or after 2026-12-04 16:00 ET
enter the statistic. Items from 2026-12-01 to that cutoff exercise the pipeline only (data health).

## Design (summary of the registered v1.1 design, its erratum and its pre-start addendum)
- **Universe.** S&P 500 constituents and GICS sectors frozen as of the 2026-11-30 close (one
  Wikipedia revision; `quant_research.data.pipelines.sp500_gics_freeze`). No additions. A name
  leaves at its last session. Share classes of one issuer are pooled into one name.
- **Signal.** Alpha Vantage NEWS_SENTIMENT, pulled forward by one-hour windows with the 1000-item
  cap split recursively. Week window is Friday 16:00 ET to Friday 16:00 ET; `time_published` is read
  as UTC and converted to ET. Keep ticker tags with relevance >= 0.5. Name-week sentiment is the
  relevance-weighted mean score; a name qualifies with >= 2 kept entries. Sector dispersion D is the
  sample SD (ddof 1) of name-week sentiment across qualifying names; M is their mean. A sector-week
  needs >= 8 qualifying names. Items inside 5 h either side of the cutoff are excluded (addendum
  A2.2), and the first cutoff is 2026-12-04 16:00 ET (A2.3).
- **Target.** Annualized weekly realized volatility from daily adjusted closes of the 11 sector
  SPDRs: RV = sqrt(252/n * sum r^2), weeks with n >= 3 sessions; log RV is the single primary scale.
- **Test (N = 1).** Pooled panel with sector fixed effects:
  `ln RV(s,w+1) = a_s + beta_D z(D) + b1 ln RV(s,w) + b2 ln RVbar4(s,w) + b3 M(s,w) + e`.
  Driscoll-Kraay standard errors, Bartlett kernel, lag fixed at 3, t with T - 1 degrees of
  freedom, alpha 0.05 one-sided. There is no fallback estimator: a failed DK fit is INCONCLUSIVE.
- **Schedule and minimum counts.** 50 signal weeks from 2026-12-07; the last target week ends
  2027-11-26; scored once on 2027-12-03. INCONCLUSIVE unless >= 40 valid weeks, >= 350 valid
  sector-weeks and >= 8 of 11 sectors with >= 20 valid weeks. A valid week has >= 6 valid sectors.
- **Fail-closed coverage.** If any calendar day in a week's news window has no successful pull
  before the cutoff + 24 h, the whole week is invalid. Items first retrieved after the cutoff + 24 h
  are excluded permanently. The first-retrieved version of an item is the one used.
- **Interim looks are forbidden.** `health.py` reports counts only and computes no dispersion,
  mean sentiment, volatility, regression or correlation.
- **Declared limitations.** Share-class pooling is not tested; the ETF's composition changes at its
  rebalances while the signal uses the frozen name list.

## Code
- `quant_research.strategies.news_dispersion_sector_vol.common`: calendar, universe and alias
  pooling, pull-root loading, dedup, buffer, relevance filter, coverage rule (no statistics).
- `...health`: weekly data-health counts.
- `...score`: the one-shot scoring statistic (DK regression, secondary weekly Spearman IC, minimum
  count rules, verdicts).
- `quant_research.data.pipelines.sp500_gics_freeze`: the universe freeze (contact address from
  `QR_CONTACT_EMAIL`).
- Tests use synthetic fixtures only (`tests/strategies/news_dispersion_sector_vol`).

## Status of the data
- D1 (frozen universe) and the forward D2 news pulls are the inputs. The registered vendor for D2
  and D3 is Alpha Vantage. A pre-start addendum for a possible change of the daily-bar vendor was
  still pending when this was written.
- The price-bar and news pull scripts are not in this change: they are desk-specific wrappers
  around the existing Alpha Vantage fetchers in `quant_research.data.alphavantage`.

## Sources
Design values are taken from the registered v1.1 design, its erratum and its pre-start addendum.
The text is not republished here because the repo treats `PREREG*` files as byte-immutable.
