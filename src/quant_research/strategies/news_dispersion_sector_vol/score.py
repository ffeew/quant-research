"""News-dispersion primary scoring (NEWS-DISP-SECVOL v1.1 + erratum + addendum A2). Runs ONCE on/after 2027-12-03 ET.

Implements v1.1 s4-s7 exactly, with addendum A2.1-A2.3 (UTC reading, [Fri 11:00, Fri 21:00) ET buffer,
first window from 2026-12-04 21:00 ET). Model (v1.1 s5):
  ln RV(s,w+1) = a_s + beta_D z(D(s,w)) + b1 ln RV(s,w) + b2 ln RVbar4(s,w) + b3 M(s,w) + e
RVbar4 = arithmetic mean of RV(s,w-3), RV(s,w-2), RV(s,w-1) (levels), then ln.
Driscoll-Kraay (numpy): V = B S B, B = (X'X)^-1, h_t = sum_i x_it e_it over sector-weeks of week t,
  S = sum_t h_t h_t' + sum_{l=1..3} (1 - l/4) sum_t (h_t h_{t-l}' + h_{t-l} h_t'),
  lags counted in CALENDAR weeks (h_t = 0 for a week not in the regression); Bartlett kernel; L = 3 fixed;
  no finite-sample scaling. t-test, df = T-1, T = valid weeks; one-sided p = P(t_{T-1} > t).
Verdict: INCONCLUSIVE if any minimum-count gate fails (regression is then NOT computed) or DK fails;
  PASS if beta_D > 0 and p < 0.05; else FAIL.
Calendar: --calendar and --calendar-sha (full 64-hex) are REQUIRED; STOP_CALENDAR_SHA / _SPAN / _CONTENT otherwise
  (sessions through 2027-11-26, 11-25 holiday absent, 11-26 early-close session present). D3 is read from parquet via pyarrow.
r3: --delistings/--delistings-sha and --verified-moves/--verified-moves-sha are REQUIRED pairs (STOP_DELISTINGS_SHA /
  STOP_VERIFIED_SHA; a sealed empty file is accepted: header-only TSV / JSON []); --addendum-sha (governing addendum) is REQUIRED;
  STOP_ENV unless python/numpy/scipy/pandas/pyarrow equal the pin; there is NO --synthetic flag on the command line;
  r3 stale rule (v1.1 s7; design decision): stale_days() marks STALE ETF-days on the full series
  (clauses i/ii/iii, below); any stale ETF-day in a week makes that ETF-week RV invalid. Every stale ETF-day is logged.
Secondary (report-only): weekly Spearman IC of D(s,w) vs RV(s,w+1) across valid sectors (>= 6).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow
import pyarrow.parquet as pq
from scipy import stats

from quant_research.strategies.news_dispersion_sector_vol import common as C

DK_LAG = 3
ALPHA = 0.05
MIN_VALID_WEEKS = 40
MIN_VALID_SECTOR_WEEKS = 350
MIN_SECTOR_WEEKS_PER_SECTOR = 20
MIN_SECTORS_WITH_20 = 8
MIN_SECTOR_WEEKS_PER_WEEK = 6
RV_MIN_SESSIONS = 3
ABS_RET_FLAG = 0.25
LAST_TARGET_FRIDAY = date(2027, 11, 26)
DISPERSION_DDOF = 1  # v1.1 s4 explicit: "sample standard deviation (ddof = 1)"
ZSCORE_DDOF = 1  # v1.1 s5 says "pooled mean and SD" without ddof -> ddof=1 (FLAGGED)


# =====================================================================================================
# r3 STALE-BAR RULE (v1.1 s7 "missing or stale bar"; design decision).
# Unit = the ETF-day. An ETF-day (session d of the pinned calendar, d <= 2027-11-26) is STALE if ANY of:
#   (i)   adjusted_close(d) == adjusted_close(prior session) AND volume(d) is 0 or missing (null);
#   (ii)  the bar is missing on a pinned-calendar session;
#   (iii) adjusted_close is unchanged for >= STALE_RUN_MIN consecutive sessions, whatever the volume; every day
#         in such a run is stale. DECLARED INTERPRETATION: a run of >= 3 consecutive sessions, EACH with adjusted_close
#         exactly equal (float ==) to its prior session's, detected on the full series across week boundaries
#         (the session that sets the repeated level is not itself in the run). A missing bar ends a run.
# Any stale ETF-day in a week makes that ETF-week RV invalid (rv_week), so every row using it (ln RV(w), RVbar4,
# target) is invalid and counts against the gates per v1.1; no fill-forward.
# =====================================================================================================
STALE_RUN_MIN = 3


def stale_days(
    px: dict[Any, Any], vol: dict[Any, Any], cal: list[Any], last: date = LAST_TARGET_FRIDAY
) -> dict[Any, Any]:
    """{session: tuple of clauses ('i', 'ii', 'iii')} for every STALE ETF-day of one ETF on pinned-calendar sessions <= last.
    px: {date: adjusted_close}; vol: {date: int volume or None (null = missing)}."""
    sess = [d for d in cal if d <= last]
    out: dict[Any, Any] = {}
    run: list[Any] = []

    def flush() -> None:
        if len(run) >= STALE_RUN_MIN:
            for d in run:
                out.setdefault(d, []).append("iii")
        run.clear()

    for i, d in enumerate(sess):
        a = px.get(d)
        if a is None:
            out.setdefault(d, []).append("ii")
            flush()
            continue
        b = px.get(sess[i - 1]) if i > 0 else None
        if b is not None and a == b:
            v = vol.get(d)
            if v is None or v == 0:
                out.setdefault(d, []).append("i")
            run.append(d)
        else:
            flush()
    flush()
    return {d: tuple(sorted(c, key=("i", "ii", "iii").index)) for d, c in sorted(out.items())}


# ---------- D3 ----------
D3_COLUMNS = ("date", "adjusted_close", "volume")  # the only D3 columns used (av_sector_etf_bars.py FIELD_MAP:
# "5. adjusted close" -> adjusted_close float64 (split+dividend adjusted); "6. volume" -> volume, written as int -> int64)


def _read_d3_parquet(path: Path, etf: str) -> tuple[list[Any], list[Any], list[Any]]:
    try:
        names = pq.read_schema(path).names
        if any(c not in names for c in D3_COLUMNS):
            raise C.StudyStop("STOP_D3_SCHEMA", etf)
        tbl = pq.read_table(path, columns=list(D3_COLUMNS))
        return (
            tbl.column("date").to_pylist(),
            tbl.column("adjusted_close").to_pylist(),
            tbl.column("volume").to_pylist(),
        )
    except (pyarrow.ArrowException, OSError) as exc:
        raise C.StudyStop("STOP_D3_UNREADABLE", f"{etf}: {type(exc).__name__}") from None


def _read_d3_csv(path: Path, etf: str) -> tuple[list[Any], list[Any], list[Any]]:
    """Synthetic fixtures only (same columns as the D3 parquet). Never used for a real run."""
    with open(path, newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        if rd.fieldnames is None or any(c not in rd.fieldnames for c in D3_COLUMNS):
            raise C.StudyStop("STOP_D3_SCHEMA", etf)
        rows = list(rd)
    return (
        [r["date"] for r in rows],
        [r["adjusted_close"] for r in rows],
        [None if r["volume"] in (None, "") else r["volume"] for r in rows],
    )


def _volume(v: Any, etf: str) -> int | None:
    """Null volume = MISSING (None); the null STOP never fires on volume. Else a non-negative integer (STOP otherwise)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise C.StudyStop("STOP_D3_SCHEMA", f"{etf}: unparseable volume") from None
    if math.isnan(f):
        return None
    if not (f >= 0) or f != int(f):
        raise C.StudyStop("STOP_D3_SCHEMA", f"{etf}: volume must be a non-negative integer")
    return int(f)


def load_d3(root: Path, synthetic: bool) -> tuple[dict[str, dict[date, float]], dict[str, dict[date, int | None]]]:
    """Real D3 path: <ETF>.parquet read with pyarrow (no pandas); a CSV is accepted only when synthetic.
    Returns ({etf: {date: adjusted_close}}, {etf: {date: volume or None}})."""
    C.verify_sums(root)
    out: dict[str, dict[date, float]] = {}
    vols: dict[str, dict[date, int | None]] = {}
    for etf in C.SECTOR_ETF.values():
        pqf = root / f"{etf}.parquet"
        csf = root / f"{etf}.csv"
        if pqf.is_file():
            dates, pxs, vs = _read_d3_parquet(pqf, etf)
        elif synthetic and csf.is_file():
            dates, pxs, vs = _read_d3_csv(csf, etf)
        else:
            raise C.StudyStop("STOP_D3_MISSING", etf)
        series: dict[date, float] = {}
        vser: dict[date, int | None] = {}
        for d, px, v in zip(dates, pxs, vs):
            if d is None or px is None:
                raise C.StudyStop("STOP_D3_SCHEMA", f"{etf}: null date or adjusted_close")
            try:
                dd = date.fromisoformat(str(d)[:10])
                val = float(px)
            except ValueError:
                raise C.StudyStop("STOP_D3_SCHEMA", f"{etf}: unparseable date or adjusted_close") from None
            if dd in series:
                raise C.StudyStop("STOP_D3_DUP_DATE", etf)
            series[dd] = val
            vser[dd] = _volume(v, etf)
        out[etf] = series
        vols[etf] = vser
    return out, vols


def load_bars(root: Path, synthetic: bool) -> dict[str, dict[date, float]]:
    """Prices only (same reader as load_d3)."""
    return load_d3(root, synthetic)[0]


def rv_week(
    px: dict[date, float], cal: list[date], monday: date, verified: set[Any], etf: str, stale: Any
) -> float | None:
    """RV = sqrt(252/n * sum r^2) over NYSE sessions Mon..Fri; None if invalid (n<3, any STALE ETF-day of the week
    (`stale` = keys of stale_days() for this ETF), missing/non-positive bar, missing previous session,
    unverified |r| > 25%, or RV == 0)."""
    sess = [d for d in cal if monday <= d <= monday + timedelta(days=4)]
    if len(sess) < RV_MIN_SESSIONS:
        return None
    idx = cal.index(sess[0])
    if idx == 0:
        return None
    prev = cal[idx - 1]
    ss = 0.0
    if any(d in stale for d in sess):  # r3 stale rule: a stale ETF-day => this ETF-week RV invalid
        return None
    for d in sess:
        a, b = px.get(d), px.get(prev)
        if a is None or b is None or not (a > 0) or not (b > 0):
            return None
        r = math.log(a / b)
        if abs(r) > ABS_RET_FLAG and d not in verified:
            return None
        ss += r * r
        prev = d
    rv = math.sqrt(252.0 / len(sess) * ss)
    if not (rv > 0) or not math.isfinite(rv):
        return None
    return rv


# ---------- signal ----------
def name_score(entries: Any) -> float:
    w = sum(e.relevance for e in entries)
    return float(sum(e.relevance * e.score for e in entries) / w)


def sector_signal(by_company: dict[Any, Any]) -> tuple[float, float, int] | None:
    q = C.qualifying(by_company)
    if len(q) < C.MIN_NAMES_PER_SECTOR_WEEK:
        return None
    s = np.array([name_score(es) for es in q.values()], dtype=float)
    return float(np.std(s, ddof=DISPERSION_DDOF)), float(np.mean(s)), len(q)


# ---------- Driscoll-Kraay ----------
def dk_ols(y: np.ndarray, X: np.ndarray, t_index: np.ndarray, lag: int = DK_LAG) -> tuple[Any, Any, Any]:
    """OLS with Driscoll-Kraay covariance (Bartlett, fixed lag). Raises on failure."""
    XtX = X.T @ X
    if np.linalg.matrix_rank(XtX) < X.shape[1]:
        raise np.linalg.LinAlgError("singular X'X")
    B = np.linalg.inv(XtX)
    beta = B @ (X.T @ y)
    e = y - X @ beta
    weeks = np.unique(t_index)
    k = X.shape[1]
    H = {int(t): (X[t_index == t] * e[t_index == t, None]).sum(axis=0) for t in weeks}
    S = np.zeros((k, k))
    for h in H.values():
        S += np.outer(h, h)
    for l in range(1, lag + 1):
        w = 1.0 - l / (lag + 1.0)
        G = np.zeros((k, k))
        for t, h in H.items():
            hp = H.get(t - l)
            if hp is not None:
                G += np.outer(h, hp)
        S += w * (G + G.T)
    V = B @ S @ B
    return beta, V, e


# ---------- pipeline ----------
def build_panel(
    d1: Any,
    d2_parent: Any,
    d3: Any,
    cal_path: Any,
    cal_sha: Any,
    verified_path: Any,
    verified_sha: Any,
    delist_path: Any,
    delist_sha: Any,
    synthetic: bool,
) -> tuple[list[Any], set[Any], dict[Any, Any]]:
    # all three pins are REQUIRED and checked before any content is read.
    C.verify_calendar_pin(cal_path, cal_sha)
    C.verify_delistings_pin(delist_path, delist_sha)
    C.verify_verified_moves_pin(verified_path, verified_sha)
    verified = C.load_verified_moves(Path(verified_path), set(C.SECTOR_ETF.values()))
    uni = C.load_d1(Path(d1), Path(delist_path))
    cal = C.load_calendar(Path(cal_path))
    mondays = C.signal_mondays()
    need_first = mondays[0] - timedelta(days=21)
    if cal[0] >= need_first or cal[-1] < LAST_TARGET_FRIDAY:
        raise C.StudyStop(
            "STOP_CALENDAR_SPAN", f"calendar must start before {need_first} and reach {LAST_TARGET_FRIDAY}"
        )
    cset = set(cal)
    for sym, ls in sorted(uni.last_session.items()):
        if ls not in cset:  # v1.1 L39: "last session with a primary-listing close" must be an NYSE session
            raise C.StudyStop(
                "STOP_DELIST_SESSION", f"{sym}: last_session {ls} is not a session in the pinned calendar"
            )
    if C.CAL_LAST_REQUIRED not in cset or C.CAL_HOLIDAY_REQUIRED_ABSENT in cset:
        raise C.StudyStop(
            "STOP_CALENDAR_CONTENT",
            f"calendar must contain {C.CAL_LAST_REQUIRED} (early close) and not {C.CAL_HOLIDAY_REQUIRED_ABSENT} (holiday)",
        )
    bars, vols = load_d3(Path(d3), synthetic)
    stale = {etf: stale_days(bars[etf], vols[etf], cal) for etf in C.SECTOR_ETF.values()}
    calls, roots = C.load_all_d2(Path(d2_parent))
    items, ictr = C.build_items(calls, uni)
    ent, actr = C.attribute(items)
    week_ok, _ = C.week_coverage(calls, set(cal))
    rows: list[dict[str, Any]] = []
    for k, m in enumerate(mondays):
        for sec, etf in C.SECTOR_ETF.items():
            sig = sector_signal(ent.get((sec, m), {}))
            px = bars[etf]
            rv = {
                j: rv_week(px, cal, m + timedelta(days=7 * j), verified.get(etf, set()), etf, stale[etf])
                for j in (-3, -2, -1, 0, 1)
            }
            valid = week_ok[m] and sig is not None and all(v is not None for v in rv.values())
            rows.append(
                {
                    "k": k,
                    "monday": m,
                    "sector": sec,
                    "valid_sw": valid,
                    "D": sig[0] if sig else None,
                    "M": sig[1] if sig else None,
                    "rv": rv,
                }
            )
    # valid week: >= 6 valid sector-weeks
    per_week: dict[Any, int] = {}
    for r in rows:
        per_week[r["k"]] = per_week.get(r["k"], 0) + int(r["valid_sw"])
    valid_weeks = {k for k, n in per_week.items() if n >= MIN_SECTOR_WEEKS_PER_WEEK and week_ok[mondays[k]]}
    panel = [r for r in rows if r["valid_sw"] and r["k"] in valid_weeks]
    meta = {
        "n_roots": len(roots),
        "n_roots_unusable": sum(1 for r in roots if not r["usable"]),
        "item_counters": ictr,
        "n_weeks_coverage_invalid": sum(1 for v in week_ok.values() if not v),
        "buffer_dropped_total": sum(actr["buffer_dropped"].values()),
        "late_dropped_total": sum(actr["late_dropped"].values()),
        "ticker_mapping_failures": sum(i.n_unmapped for i in items.values()),
        "ticker_mapping_near_misses": sum(i.n_near_miss for i in items.values()),
    }
    log = [[etf, d.isoformat(), "+".join(cl)] for etf in sorted(stale) for d, cl in stale[etf].items()]
    meta["stale_bars"] = {
        "n_stale_etf_days": len(log),
        "n_by_clause": {c: sum(1 for e in log if c in e[2].split("+")) for c in ("i", "ii", "iii")},
        "stale_etf_days": log,
    }
    return panel, valid_weeks, meta


def gates(panel: Any, valid_weeks: Any) -> dict[Any, Any]:
    per_sector: dict[str, int] = dict.fromkeys(C.SECTORS, 0)
    for r in panel:
        per_sector[r["sector"]] += 1
    n_sec20 = sum(1 for v in per_sector.values() if v >= MIN_SECTOR_WEEKS_PER_SECTOR)
    g: dict[str, Any] = {
        "valid_weeks": len(valid_weeks),
        "valid_sector_weeks": len(panel),
        "sectors_with_ge20": n_sec20,
        "per_sector_valid_weeks": per_sector,
    }
    g["gate_a"] = g["valid_weeks"] >= MIN_VALID_WEEKS
    g["gate_b"] = g["valid_sector_weeks"] >= MIN_VALID_SECTOR_WEEKS
    g["gate_c"] = n_sec20 >= MIN_SECTORS_WITH_20
    g["all_met"] = g["gate_a"] and g["gate_b"] and g["gate_c"]
    return g


def design(panel: Any) -> tuple[Any, Any, Any, Any]:
    secs = [s for s in C.SECTORS if any(r["sector"] == s for r in panel)]
    D = np.array([r["D"] for r in panel])
    sd = float(np.std(D, ddof=ZSCORE_DDOF))
    if not (sd > 0):
        raise np.linalg.LinAlgError("SD of D is zero")
    z = (D - D.mean()) / sd
    X = np.zeros((len(panel), len(secs) + 4))
    y = np.zeros(len(panel))
    for i, r in enumerate(panel):
        X[i, secs.index(r["sector"])] = 1.0
        rv = r["rv"]
        X[i, len(secs) + 0] = z[i]
        X[i, len(secs) + 1] = math.log(rv[0])
        X[i, len(secs) + 2] = math.log((rv[-3] + rv[-2] + rv[-1]) / 3.0)
        X[i, len(secs) + 3] = r["M"]
        y[i] = math.log(rv[1])
    t_idx = np.array([r["k"] for r in panel])
    return y, X, t_idx, len(secs)


def verdict_from_panel(panel: Any, valid_weeks: Any) -> dict[Any, Any]:
    g = gates(panel, valid_weeks)
    res: dict[Any, Any] = {
        "gates": g,
        "dk_ok": None,
        "beta_D": None,
        "se_D": None,
        "t_D": None,
        "p_one_sided": None,
        "df": None,
    }
    if not g["all_met"]:
        res["verdict"] = "INCONCLUSIVE"
        res["reason"] = "minimum-count gate(s) not met; regression not computed"
        return res
    try:
        y, X, t_idx, j = design(panel)
        beta, V, _ = dk_ols(y, X, t_idx)
        var = float(V[j, j])
        if not math.isfinite(var) or var <= 0 or not np.all(np.isfinite(beta)):
            raise ValueError("non-finite or non-positive DK variance")
    except (np.linalg.LinAlgError, ValueError, FloatingPointError) as exc:
        res["dk_ok"] = False
        res["verdict"] = "INCONCLUSIVE"
        res["reason"] = f"Driscoll-Kraay failed: {exc}"
        return res
    T = len(valid_weeks)
    se = math.sqrt(var)
    t = float(beta[j]) / se
    p = float(stats.t.sf(t, T - 1))
    res.update(
        {
            "dk_ok": True,
            "beta_D": float(beta[j]),
            "se_D": se,
            "t_D": t,
            "p_one_sided": p,
            "df": T - 1,
            "coef_lnRV_w": float(beta[j + 1]),
            "coef_lnRVbar4": float(beta[j + 2]),
            "coef_M": float(beta[j + 3]),
        }
    )
    res["verdict"] = "PASS" if (beta[j] > 0 and p < ALPHA) else "FAIL"
    res["reason"] = "counts met, DK ok"
    return res


def secondary_ic(panel: Any) -> dict[Any, Any]:
    by_k: dict[int, list[Any]] = {}
    for r in panel:
        by_k.setdefault(r["k"], []).append(r)
    ics = []
    for _k, rs in sorted(by_k.items()):
        if len(rs) < MIN_SECTOR_WEEKS_PER_WEEK:
            continue
        rho = stats.spearmanr([r["D"] for r in rs], [r["rv"][1] for r in rs]).statistic
        if math.isfinite(rho):
            ics.append(float(rho))
    return {
        "report_only": True,
        "n_weeks": len(ics),
        "mean_ic": float(np.mean(ics)) if ics else None,
        "sd_ic": float(np.std(ics, ddof=1)) if len(ics) > 1 else None,
    }


def main(argv: list[str] | None = None, today_et: date | None = None, *, fixture_mode: bool = False) -> int:
    """Command line = `python -B score.py ...` calls main(argv) ONLY. there is NO --synthetic command-line flag.
    `fixture_mode` is a Python keyword for the unit tests (synthetic CSV D3 + marker-checked fixture paths); the command line
    can never set it, so the 2027-12-03 ET date gate cannot be bypassed from the CLI."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--d1-root", required=True)
    ap.add_argument("--d2-parent", required=True, help="dir whose subdirs are sealed daily pull roots")
    ap.add_argument("--d3-root", required=True)
    ap.add_argument("--calendar", required=True, help="XNYS session list covering w-3 of week 1 .. 2027-11-26")
    ap.add_argument(
        "--calendar-sha",
        required=True,
        help="full 64-hex sha256 of the --calendar file (the sealed pin); STOP unless equal",
    )
    ap.add_argument(
        "--delistings",
        required=True,
        help="sealed TSV: header primary_symbol<TAB>last_session, then rows; header-only = no delistings",
    )
    ap.add_argument("--delistings-sha", required=True, help="full 64-hex sha256 of --delistings; STOP unless equal")
    ap.add_argument(
        "--verified-moves",
        required=True,
        help="sealed JSON [[ETF, ISO date], ...] of documented |r|>25%% moves; the empty file is []",
    )
    ap.add_argument(
        "--verified-moves-sha", required=True, help="full 64-hex sha256 of --verified-moves; STOP unless equal"
    )
    ap.add_argument(
        "--addendum-sha",
        required=True,
        help="full 64-hex sha256 of the governing pre-start addendum; recorded in the result 'spec' field",
    )
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    today = today_et or datetime.now(C.ET).date()
    paths = [Path(p) for p in (a.d1_root, a.d2_parent, a.d3_root, a.calendar, a.verified_moves, a.delistings)]
    try:
        env = C.check_env()
        C.check_run_allowed(today, fixture_mode, paths + [Path(a.out).parent] if fixture_mode else paths)
        if not C._HEX64.match(a.addendum_sha):
            raise C.StudyStop("STOP_ADDENDUM_SHA", "addendum sha must be 64 lowercase hex characters")
        if Path(a.out).exists():
            raise C.StudyStop("STOP_OUT_EXISTS", a.out)
        panel, vw, meta = build_panel(
            a.d1_root,
            a.d2_parent,
            a.d3_root,
            a.calendar,
            a.calendar_sha,
            a.verified_moves,
            a.verified_moves_sha,
            a.delistings,
            a.delistings_sha,
            fixture_mode,
        )
    except C.StudyStop as exc:
        sys.stderr.write(f"REFUSED {exc}\n")
        return 2
    res = verdict_from_panel(panel, vw)
    res["secondary_ic"] = secondary_ic(panel) if res["verdict"] != "INCONCLUSIVE" or res["dk_ok"] is False else None
    res["health_meta"] = meta
    res["stale_bars"] = meta["stale_bars"]  # r3: every stale ETF-day (etf, session, clause) and the counts
    res["synthetic"] = bool(fixture_mode)
    res["calendar"] = {"path": str(a.calendar), "sha256": a.calendar_sha}
    res["delistings"] = {"path": str(a.delistings), "sha256": a.delistings_sha}
    res["verified_moves"] = {"path": str(a.verified_moves), "sha256": a.verified_moves_sha}
    res["runtime"] = env
    res["code_sha256"] = {n: C.sha256_file(Path(__file__).with_name(n)) for n in ("score.py", "common.py")}
    # the governing addendum sha is PASSED IN (the code is pinned by the addendum, so it cannot contain it).
    res["spec"] = {
        "prereg_v1_1_sha256": "88aa59f3e2b286a1bf1e4022eb893ce503d27e1ab7ee3f6af6a5fab2f8b0dbb2",
        "erratum_01_sha256": "0e76fab1bea35e274a91a4036838bba945077d5150ced47a2b07ecc1847c5dd1",
        "addendum_governing_sha256": a.addendum_sha,
    }
    with open(a.out, "x", encoding="utf-8") as fh:
        json.dump(res, fh, indent=2, sort_keys=True, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
