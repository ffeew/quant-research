"""News-dispersion data-health report: COUNTS ONLY (v1.1 s6 'allowed interim output').

Per pull root/day: coverage present/missing, call and item counts, capped windows.
Per sector-week: qualifying-name counts (>= 2 kept entries), kept-entry counts,
buffer-dropped item counts (addendum A2.2/A2.5), late-dropped counts, week validity under
fail-closed coverage, sector-weeks meeting the 8-name floor.
Structurally unable to compute the statistic: it imports only the common module (which has no
numeric/statistics imports) and the standard library; it never imports the scoring module, numpy,
scipy, pandas or statistics, never reads D3 bars, and never touches sentiment score values.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from quant_research.strategies.news_dispersion_sector_vol import common as C


def health(
    d1_root: Path,
    d2_parent: Path,
    calendar: Path,
    calendar_sha: str,
    delistings: Path | None = None,
    delistings_sha: str | None = None,
) -> dict[Any, Any]:
    # the calendar pin is REQUIRED (same check as scoring). --delistings stays optional here (daily monitoring
    # may run before the sealed file exists) but, if given, its sha is REQUIRED; scoring requires both.
    C.verify_calendar_pin(calendar, calendar_sha)
    if delistings is not None:
        C.verify_delistings_pin(delistings, delistings_sha)
    elif delistings_sha is not None:
        raise C.StudyStop("STOP_DELISTINGS_SHA", "--delistings-sha given without --delistings")
    uni = C.load_d1(d1_root, delistings)
    sessions = set(C.load_calendar(calendar))
    calls, roots = C.load_all_d2(d2_parent)
    items, ictr = C.build_items(calls, uni)
    ent, actr = C.attribute(items)
    week_ok, day_rec = C.week_coverage(calls, sessions)

    pull_roots = []
    for info in roots:
        rc = [c for c in calls if c.root == info["root"]]
        pull_roots.append(
            {
                **info,
                "n_calls": len(rc),
                "n_ok_calls": sum(c.ok for c in rc),
                "n_capped_calls": sum(c.cap_hit for c in rc),
                "n_items": sum(c.item_count for c in rc),
            }
        )
    days = []
    for key, rec in sorted(
        ((k, v) for k, v in day_rec.items() if k[1] != "covered"), key=lambda kv: (kv[0][0], kv[0][1])
    ):
        days.append({"week": key[0].isoformat(), "date_et": key[1].isoformat(), **rec})
    weeks = []
    for m in C.signal_mondays():
        sw = {}
        n_floor = 0
        for sec in C.SECTORS:
            by_co = ent.get((sec, m), {})
            nq = len(C.qualifying(by_co))
            n_floor += int(nq >= C.MIN_NAMES_PER_SECTOR_WEEK)
            sw[sec] = {
                "qualifying_names": nq,
                "names_with_entries": len(by_co),
                "kept_entries": sum(len(v) for v in by_co.values()),
            }
        weeks.append(
            {
                "monday": m.isoformat(),
                "coverage_complete": bool(day_rec[(m, "covered")]),
                "week_valid_coverage": bool(week_ok[m]),
                "buffer_dropped_items": actr["buffer_dropped"].get(m, 0),
                "late_dropped_items": actr["late_dropped"].get(m, 0),
                "sector_weeks_meeting_8_name_floor": n_floor,
                "sectors": sw,
            }
        )
    n_unmapped = sum(i.n_unmapped for i in items.values())
    return {
        "report": "news-dispersion data health (counts only; no D, M, RV or statistic)",
        "calendar_sha256": calendar_sha,
        "delistings_sha256": delistings_sha,
        "pull_roots": pull_roots,
        "days": days,
        "weeks": weeks,
        "items": {
            **ictr,
            "n_unique_items": len(items),
            "ticker_mapping_failures": n_unmapped,
            "ticker_mapping_near_misses": sum(i.n_near_miss for i in items.values()),
            "low_relevance_entries": sum(i.n_low_rel for i in items.values()),
            "out_of_window_items": actr["out_of_window"],
            "buffer_dropped_total": sum(actr["buffer_dropped"].values()),
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="News-dispersion health counts only")
    ap.add_argument("--d1-root", required=True)
    ap.add_argument("--d2-parent", required=True)
    ap.add_argument("--calendar", required=True)
    ap.add_argument("--calendar-sha", required=True, help="full 64-hex sha256 of --calendar; STOP unless equal")
    ap.add_argument("--delistings", default=None)
    ap.add_argument("--delistings-sha", default=None, help="REQUIRED whenever --delistings is given")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        rep = health(
            Path(a.d1_root),
            Path(a.d2_parent),
            Path(a.calendar),
            a.calendar_sha,
            Path(a.delistings) if a.delistings else None,
            a.delistings_sha,
        )
    except C.StudyStop as exc:
        sys.stderr.write(f"REFUSED {exc}\n")
        return 2
    with open(a.out, "x", encoding="utf-8") as fh:
        json.dump(rep, fh, indent=2, sort_keys=True, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
