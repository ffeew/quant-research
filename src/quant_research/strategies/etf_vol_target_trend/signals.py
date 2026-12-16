"""H5b signals and position plan: SPY volatility-target x 10-month trend, long-only, with sector variants.

Closed before any return was computed: the signals-only pre-flight found 71 trade fills for the primary
configuration, below the pre-registered minimum of 100 (see research/etf_vol_target_trend/FINDINGS.md).
This module keeps the part that produced that count: the configuration grid, the monthly trend and
volatility state, target weights, the next-open fill plan, and the aggregate signal statistics (turnover,
trend switches, one-way cost drag, trade fills, ADV hits). It forms no return, PnL or Sharpe ratio and
never reads the holdout: dates from 2022-03-30 stop it, and dates after 2022-02-28 (embargo) stop it too.

The panel is built from rows of symbol, date, open, close, adjusted_close, volume and flags.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from typing import Any

# ---- windows ----
DATA_END = dt.date(2022, 2, 28)
HOLDOUT0 = dt.date(2022, 3, 30)
FIRST_SIGNAL = dt.date(2000, 10, 31)
LAST_SIGNAL = dt.date(2022, 1, 31)
T_DEV = 256
BIL_START = dt.date(2007, 5, 30)
XLRE_FIRST_ELIGIBLE = dt.date(2016, 8, 31)

# ---- configurations ----
SECT = ("XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY", "XLRE")
SPY, BIL = "SPY", "BIL"
SYMS = SECT + (SPY, BIL)
VOL_TARGETS = (0.12, 0.15, 0.18)
TREND_KS = (8, 10, 12)
PRIMARY_ID = "G_v15_t10"
SECTOR_CAP = 0.25

# ---- costs, capacity and minimum trade count ----
BPS = {
    "SPY": 3,
    "XLK": 4,
    "XLF": 4,
    "XLE": 4,
    "XLV": 4,
    "XLI": 4,
    "XLP": 4,
    "XLU": 4,
    "XLY": 5,
    "XLB": 5,
    "XLRE": 5,
    "BIL": 5,
}
AUM_USD = 10_000_000
ADV_CAP = 0.01
G7_MIN_FILLS = 100
ANN = 252


class Blocked(Exception):
    """A coded stop: the run must end without a result."""


def fin(x: Any) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def configs() -> list[dict[str, Any]]:
    out = []
    for v in VOL_TARGETS:
        for k in TREND_KS:
            cid = f"G_v{int(round(v * 100))}_t{k}"
            out.append(
                {
                    "id": cid,
                    "kind": "spy_vt",
                    "universe": (SPY,),
                    "L": 63,
                    "K": k,
                    "vt": v,
                    "cap": 1.0,
                    "role": "PRIMARY" if cid == PRIMARY_ID else "neighbourhood_pm20",
                }
            )
    out.append(
        {
            "id": "P",
            "kind": "sector_iv",
            "universe": SECT,
            "L": 63,
            "K": 10,
            "vt": None,
            "cap": SECTOR_CAP,
            "role": "neighbour_sector",
        }
    )
    out.append(
        {
            "id": "N1",
            "kind": "sector_iv",
            "universe": SECT,
            "L": 126,
            "K": 10,
            "vt": None,
            "cap": SECTOR_CAP,
            "role": "neighbour_sector",
        }
    )
    return out


def guard_dates(dates: list[dt.date]) -> None:
    bad = [d for d in dates if d >= HOLDOUT0]
    if bad:
        raise Blocked(f"HOLDOUT GUARD: {len(bad)} date(s) >= {HOLDOUT0}")
    late = [d for d in dates if d > DATA_END]
    if late:
        raise Blocked(f"EMBARGO GUARD: {len(late)} date(s) > {DATA_END}")


def build_panel(cols: dict[str, list[Any]]) -> dict[str, Any]:
    """Rows -> panel on SPY dates. adj_factor = adjusted_close/close; adj_open = open x adj_factor . Off-calendar row -> STOP."""
    guard_dates(cols["date"])
    dates = sorted({d for s, d in zip(cols["symbol"], cols["date"]) if s == SPY})
    ix = {d: i for i, d in enumerate(dates)}
    T, nan = len(dates), float("nan")
    P: dict[str, Any] = {k: {s: [nan] * T for s in SYMS} for k in ("AC", "AO", "CL", "VOL")}
    P["PRES"] = {s: [False] * T for s in SYMS}
    cnt = {"rows": 0, "off_calendar": 0, "duplicate": 0, "null_or_nonpos_price": 0, "flagged_rows": 0}
    for k in range(len(cols["symbol"])):
        s, d = cols["symbol"][k], cols["date"][k]
        if s not in P["PRES"]:
            continue
        cnt["rows"] += 1
        if d not in ix:
            cnt["off_calendar"] += 1
            continue
        i = ix[d]
        if P["PRES"][s][i]:
            cnt["duplicate"] += 1
            continue
        P["PRES"][s][i] = True
        o, c, a, v = cols["open"][k], cols["close"][k], cols["adjusted_close"][k], cols["volume"][k]
        if all(fin(x) and x > 0 for x in (o, c, a)):
            P["AC"][s][i], P["CL"][s][i], P["AO"][s][i] = float(a), float(c), float(o) * float(a) / float(c)
        else:
            cnt["null_or_nonpos_price"] += 1
        P["VOL"][s][i] = float(v) if v is not None else nan
        fl = cols.get("flags", [None] * len(cols["symbol"]))[k]
        if fl not in (None, ""):
            cnt["flagged_rows"] += 1
    if cnt["off_calendar"] or cnt["duplicate"]:
        raise Blocked(f"STOP: {cnt['off_calendar']} off-calendar / {cnt['duplicate']} duplicate rows")
    P["dates"], P["mo"], P["counts"] = dates, [d.year * 12 + d.month - 1 for d in dates], cnt
    P["first"] = {s: next((dates[i] for i in range(T) if P["PRES"][s][i]), None) for s in SYMS}
    return P


# ---------------- signals (no P&L) ----------------


def month_ends(P: dict[str, Any]) -> list[int]:
    mo = P["mo"]
    return [i for i in range(len(mo)) if i == len(mo) - 1 or mo[i + 1] != mo[i]]


def daily_ret(P: dict[str, Any], s: str, i: int) -> float:
    """Close-to-close adjusted return at session i (signal input / holding return); NaN if not computable."""
    if i < 1:
        return float("nan")
    a, b = P["AC"][s][i], P["AC"][s][i - 1]
    return a / b - 1.0 if fin(a) and fin(b) else float("nan")


def full_months(P: dict[str, Any]) -> dict[tuple[str, int], bool]:
    out: dict[tuple[str, int], bool] = {}
    for s in SYMS:
        for i, m in enumerate(P["mo"]):
            out[(s, m)] = out.get((s, m), True) and P["PRES"][s][i] and fin(P["AC"][s][i])
    return out


def state(
    P: dict[str, Any], FM: dict[tuple[str, int], bool], ends: list[int], s: str, ie: int, L: int, K: int
) -> tuple[bool, float] | None:
    """(in_trend, vol) at signal session ie using data <= close of ie only; None if ineligible."""
    k = ends.index(ie)
    me = ends[max(0, k - K + 1) : k + 1]
    if len(me) < K or not all(FM.get((s, P["mo"][e]), False) for e in me):
        return None
    rv = [daily_ret(P, s, i) for i in range(ie - L + 1, ie + 1)] if ie - L + 1 >= 1 else []
    if len(rv) < L or not all(fin(x) for x in rv):
        return None
    vals = [P["AC"][s][e] for e in me]
    return (P["AC"][s][ie] > sum(vals) / K, statistics.stdev(rv))


def signal_sessions(P: dict[str, Any]) -> tuple[list[int], list[int]]:
    ends = month_ends(P)
    sig = [i for i in ends if FIRST_SIGNAL <= P["dates"][i] <= LAST_SIGNAL]
    if (
        not sig
        or P["dates"][sig[0]] != FIRST_SIGNAL
        or P["dates"][sig[-1]] != LAST_SIGNAL
        or sig[-1] + 1 >= len(P["dates"])
    ):
        raise Blocked("signal calendar != prereg (first 2000-10-31, last 2022-01-31)")
    return ends, sig


def target_weights(
    P: dict[str, Any], FM: dict[tuple[str, int], bool], ends: list[int], cf: dict[str, Any], ie: int
) -> tuple[dict[str, float], dict[str, tuple[bool, float]]]:
    st = {s: state(P, FM, ends, s, ie, cf["L"], cf["K"]) for s in cf["universe"]}
    el = {s: v for s, v in st.items() if v is not None}
    w = {}
    if cf["kind"] == "sector_iv":
        z = sum(1.0 / v[1] for v in el.values())
        for s, v in el.items():
            w[s] = min((1.0 / v[1]) / z, cf["cap"]) * (1.0 if v[0] else 0.0)
    else:
        for s, v in el.items():
            w[s] = min(1.0, cf["vt"] / (v[1] * math.sqrt(ANN))) * (1.0 if v[0] else 0.0)
    g = sum(w.values())
    if g > 1.0 + 1e-12:
        raise Blocked("gross > 1")
    f = ie + 1
    cash = BIL if (P["dates"][f] >= BIL_START and P["PRES"][BIL][f] and fin(P["AO"][BIL][f])) else "CASH"
    w[cash] = 1.0 - g
    return w, el


def adv20_prior(P: dict[str, Any], s: str, f: int) -> float:
    """Mean close x volume over the 20 sessions before f (f-20..f-1), >= 10 finite."""
    xs = [
        P["CL"][s][i] * P["VOL"][s][i] for i in range(max(0, f - 20), f) if fin(P["CL"][s][i]) and fin(P["VOL"][s][i])
    ]
    return math.fsum(xs) / len(xs) if len(xs) >= 10 else float("nan")


def plan_config(
    P: dict[str, Any],
    cf: dict[str, Any],
    FM: dict[tuple[str, int], bool] | None = None,
    ends_sig: tuple[list[int], list[int]] | None = None,
) -> dict[str, Any]:
    """SIGNALS/POSITIONS ONLY: targets per signal, fill session (next open), trades vs drifted weights, costs in bps x |dw|.
    Drift uses price relatives of held legs (position accounting; no return statistic is formed)."""
    FM = FM if FM is not None else full_months(P)
    ends, sig = ends_sig if ends_sig is not None else signal_sessions(P)
    fills: list[dict[str, Any]] = []
    prev_tr: dict[str, bool] = {}
    first_el: dict[str, dt.date] = {}
    switches = 0
    post: dict[str, float] | None = None
    pf = 0
    held_missing = 0
    for ie in sig:
        w, el = target_weights(P, FM, ends, cf, ie)
        for s, v in el.items():
            first_el.setdefault(s, P["dates"][ie])
            if s in prev_tr and prev_tr[s] != v[0]:
                switches += 1
            prev_tr[s] = v[0]
        f = ie + 1
        if post is None:
            pre = {"CASH": 1.0}
        else:
            vals = {}
            for k_, a in post.items():
                if k_ == "CASH" or a == 0.0:
                    vals[k_] = a
                    continue
                o1, o0 = P["AO"][k_][f], P["AO"][k_][pf]
                if not (fin(o1) and fin(o0)):
                    held_missing += 1
                    raise Blocked(f"STOP: held leg {k_} missing open at a fill ")
                vals[k_] = a * o1 / o0
            tot = sum(vals.values())
            pre = {k_: v / tot for k_, v in vals.items()}
        trades = []
        for k_ in sorted(set(w) | set(pre)):
            if k_ == "CASH":
                continue
            dw = w.get(k_, 0.0) - pre.get(k_, 0.0)
            if abs(dw) > 1e-12:
                trades.append((k_, dw))
        fills.append({"sig": ie, "fill": f, "target": w, "pre": pre, "trades": trades, "initial": post is None})
        post, pf = dict(w), f
    return {
        "id": cf["id"],
        "fills": fills,
        "switches": switches,
        "first_eligible": first_el,
        "held_missing": held_missing,
    }


def plan_aggregates(P: dict[str, Any], cf: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Aggregate-only signal statistics for the pre-flight (and dev reporting)."""
    sig0, sigL = plan["fills"][0]["sig"], plan["fills"][-1]["sig"]
    years = (P["mo"][sigL] - P["mo"][sig0]) / 12.0
    tr = tr_bil = cost1 = init = 0.0
    n_trade_fills = adv_hits = adv_nan = 0
    for fl in plan["fills"]:
        if fl["trades"]:
            n_trade_fills += 1
        for k_, dw in fl["trades"]:
            adv = adv20_prior(P, k_, fl["fill"])
            if not fin(adv):
                adv_nan += 1
            elif abs(dw) * AUM_USD > ADV_CAP * adv:
                adv_hits += 1
            if fl["initial"]:
                init += abs(dw)
                continue
            tr += abs(dw)
            if k_ == BIL:
                tr_bil += abs(dw)
            cost1 += abs(dw) * BPS[k_] / 1e4
    T_hold = (2022 * 12 + 1) - (P["mo"][sig0] + 1) + 1
    return {
        "first_signal": str(P["dates"][sig0]),
        "first_fill": str(P["dates"][plan["fills"][0]["fill"]]),
        "last_signal": str(P["dates"][sigL]),
        "last_fill": str(P["dates"][plan["fills"][-1]["fill"]]),
        "T_months": T_hold,
        "n_signals": len(plan["fills"]),
        "n_fills_with_trade": n_trade_fills,
        "years": round(years, 4),
        "one_way_turnover_per_yr": round(0.5 * tr / years, 4),
        "traded_bil_per_yr": round(tr_bil / years, 4),
        "initial_build_traded": round(init, 4),
        "trend_switches": plan["switches"],
        "drag_1x": round(100 * cost1 / years, 4),
        "adv_cap_hits": adv_hits,
        "adv_unavailable": adv_nan,
        "first_eligible": {k: str(v) for k, v in sorted(plan["first_eligible"].items())},
    }
