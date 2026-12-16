# Research summary

One row per trial. Details, data windows and source documents are in each trial's `FINDINGS.md`.

| Trial | Status | Verdict |
|---|---|---|
| [trend_tsmom](research/trend_tsmom/FINDINGS.md) | failed | FAILED: v3 full net Sharpe 0.021, quasi-OOS -0.065 |
| [academic_replications](research/academic_replications/FINDINGS.md) | failed | FAILED: all three replications net Sharpe <= 0.06 |
| [statarb_v1](research/statarb_v1/FINDINGS.md) | failed | FAILED: all 48 configurations; best gross edge 5.5 bps < 10.6 bps cost |
| [pead_gap](research/pead_gap/FINDINGS.md) | failed | FAILED: PIT OOS Sharpe 0.49 / 0.44 / 0.35 across three runs |
| [news_sentiment](research/news_sentiment/FINDINGS.md) | failed | FAILED on seen data (2025-06..2026-10); 2016..2025-05 held out unused |
| [insider](research/insider/FINDINGS.md) | failed | FAILED / parked: no significant opportunistic-buy effect; needs small-cap data |
| [sentiment_returns](research/sentiment_returns/FINDINGS.md) | failed | H1b FAILED OOS economic gate (IC 0.0207 significant, net < 0); H2C/H3 in progress |
| [iv_gap](research/iv_gap/FINDINGS.md) | dev | DEV only: AV IV usable as a cross-check in 2011-2016 only; no PASS/FAIL defined |
| [portfolio_construction](research/portfolio_construction/FINDINGS.md) | research | Reference result: HRP vs MV-Ledoit-Wolf delta Sharpe CI [-0.29, 0.44] (no significant difference) |
| [carry](research/carry/FINDINGS.md) | parked | Draft pre-registration; parked, no returns |
| [macro_event_studies](research/macro_event_studies/FINDINGS.md) | failed | Oil-shock and curve-slope FAILED episode gates; VIX backwardation reclassified as risk overlay |
| [macro_exposure_diffusion](research/macro_exposure_diffusion/FINDINGS.md) | in_progress | Pre-registration draft; signal code only, no returns |
| [statarb_bellwether](research/statarb_bellwether/FINDINGS.md) | in_progress | v3 proposed; runner dry-pass only, no returns |
| [rank1_single_name](research/rank1_single_name/FINDINGS.md) | in_progress | Synthetic harness only (no real-data results) |
| [close_vwap_accumulation](research/close_vwap_accumulation/FINDINGS.md) | pre_registered | Pre-registration only; no returns |
| [trade_size_compression](research/trade_size_compression/FINDINGS.md) | parked | Parked; no returns |
| [treasury_bullet_barbell](research/treasury_bullet_barbell/FINDINGS.md) | pre_registered | Pre-registration only; no returns |
| [sentiment_sector_switch](research/sentiment_sector_switch/FINDINGS.md) | pre_registered | Pre-registration only; no returns |
| [vrp_iron_condor](research/vrp_iron_condor/FINDINGS.md) | pre_registered | Pre-registration only; no returns |
| [statarb_h1h2](research/statarb_h1h2/FINDINGS.md) | failed | H1 net Sharpe -1.800 and H2 -3.036 on DEV (bar 0.85); costs are 86-94% of the net loss; holdout unread |
| [sector_residual_momentum](research/sector_residual_momentum/FINDINGS.md) | failed | H4 FAILED on DEV: net Sharpe -0.010, DSR 0.0022; holdout unread |
| [etf_vol_target_trend](research/etf_vol_target_trend/FINDINGS.md) | failed | H5b CLOSED before DEV: 71 trade fills < 100 (G7); no returns computed |
| [etf_next_pick_screen](research/etf_next_pick_screen/FINDINGS.md) | research | No candidate passes all screens; DSR bar 0.985 annualized at cumulative N 250 |
| [news_dispersion_sector_vol](research/news_dispersion_sector_vol/FINDINGS.md) | in_progress | Forward-only study; scored once on 2027-12-03; no statistic computed |
