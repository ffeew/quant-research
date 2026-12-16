"""News-dispersion scoring and health tests. SYNTHETIC data only (generated in code by synth.py)."""

from __future__ import annotations

import ast
import contextlib
import functools
import io
import json
import math
import sys
import unittest
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import numpy as np

from quant_research.strategies.news_dispersion_sector_vol import common as C
from quant_research.strategies.news_dispersion_sector_vol import health as H
from quant_research.strategies.news_dispersion_sector_vol import score as S

from . import synth

PKG = Path(C.__file__).resolve().parent

# NO test-only stale shim. Every test runs the shipped stale rule (S.stale_days via rv_week's `stale` argument).


def _rv(px, cal, monday, verified, etf, vol=None):
    """rv_week with the REAL stale set (volume 1000 on every present bar unless `vol` is given)."""
    vol = dict.fromkeys(px, 1000) if vol is None else vol
    return S.rv_week(px, cal, monday, verified, etf, S.stale_days(px, vol, cal))


def _cal_sha(fx):
    p = Path(fx["cal"])
    return fx.get("cal_sha") or (C.sha256_file(p) if p.is_file() else "0" * 64)


def _sha_or_zero(path, key, fx):
    p = fx.get(path)
    return fx.get(key) or (C.sha256_file(Path(p)) if p and Path(p).is_file() else "0" * 64)


def run_score_err(fx, synthetic=True, today=None, extra=(), cal_sha=None, with_sha=True, drop=(), shas=None):
    """Run idea3_score.main. `drop` names CLI options to omit (e.g. '--delistings-sha'); `shas` overrides sha values.
    The unit tests use the Python keyword fixture_mode (there is no --synthetic flag on the command line)."""
    out = synth.new_root("out") / "verdict.json"
    shas = dict(shas or {})
    if cal_sha is not None:
        shas["--calendar-sha"] = cal_sha
    opts = {
        "--d1-root": str(fx["d1"]),
        "--d2-parent": str(fx["d2"]),
        "--d3-root": str(fx["d3"]),
        "--calendar": str(fx["cal"]),
        "--calendar-sha": shas.get("--calendar-sha", _cal_sha(fx)),
        "--delistings": str(fx.get("delist", "/nonexistent/DELISTINGS.tsv")),
        "--delistings-sha": shas.get("--delistings-sha", _sha_or_zero("delist", "delist_sha", fx)),
        "--verified-moves": str(fx.get("verified", "/nonexistent/VERIFIED_MOVES.json")),
        "--verified-moves-sha": shas.get("--verified-moves-sha", _sha_or_zero("verified", "verified_sha", fx)),
        "--addendum-sha": shas.get("--addendum-sha", fx.get("addendum_sha", synth.S8A_SHA)),
        "--out": str(out),
    }
    if not with_sha:
        drop = tuple(drop) + ("--calendar-sha",)
    argv = []
    for k, v in opts.items():
        if k not in drop:
            argv += [k, v]
    argv += list(extra)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = S.main(argv, today_et=today, fixture_mode=synthetic)
    return rc, (json.loads(out.read_text()) if rc == 0 else None), err.getvalue()


def run_score(fx, synthetic=True, today=None, extra=()):
    rc, v, _ = run_score_err(fx, synthetic=synthetic, today=today, extra=extra)
    return rc, v


class TestVerdicts(unittest.TestCase):
    """Planted positive -> PASS; null -> not PASS; negative -> FAIL (full pipeline)."""

    def test_positive_pass(self):
        rc, v = run_score(synth.build_full("pos", gamma=0.30, seed=11))
        self.assertEqual(rc, 0)
        self.assertEqual(v["verdict"], "PASS", v)
        self.assertGreater(v["beta_D"], 0)
        self.assertEqual(v["gates"]["valid_weeks"], 50)
        self.assertEqual(v["gates"]["valid_sector_weeks"], 550)
        self.assertEqual(v["df"], 49)
        self.assertTrue(v["secondary_ic"]["report_only"])
        self.assertGreater(v["secondary_ic"]["mean_ic"], 0)

    def test_null_not_pass(self):
        rc, v = run_score(synth.build_full("null", gamma=0.0, seed=12))
        self.assertEqual(rc, 0)
        self.assertNotEqual(v["verdict"], "PASS", v)

    def test_negative_fail(self):
        rc, v = run_score(synth.build_full("neg", gamma=-0.30, seed=13))
        self.assertEqual(rc, 0)
        self.assertEqual(v["verdict"], "FAIL", v)
        self.assertLess(v["beta_D"], 0)

    def test_null_rate_regression_level(self):
        """Size check: 300 null panels (50 weeks x 11 sectors, AR log-RV, weekly common shock)."""
        rng = np.random.default_rng(7)
        n_pass = 0
        reps = 300
        for _ in range(reps):
            panel = _sim_panel(rng, gamma=0.0)
            v = S.verdict_from_panel(panel, set(range(50)))
            n_pass += v["verdict"] == "PASS"
        self.assertLessEqual(n_pass / reps, 0.12, n_pass)


def _sim_panel(rng, gamma, weeks=50, sectors=C.SECTORS, constD=False):
    panel = []
    common = rng.normal(0, 0.2, weeks + 5)
    for _si, sec in enumerate(sectors):
        mu = math.log(0.2)
        ls = [mu]
        for k in range(weeks + 4):
            ls.append(mu + 0.5 * (ls[-1] - mu) + common[k] + 0.2 * rng.normal())
        for k in range(weeks):
            D = 0.2 if constD else float(abs(rng.normal(0.2, 0.05)))
            rvs = {j: math.exp(ls[k + 3 + j]) for j in (-3, -2, -1, 0)}
            rvs[1] = math.exp(ls[k + 4] + gamma * (D - 0.2) / 0.05)
            panel.append(
                {
                    "k": k,
                    "monday": None,
                    "sector": sec,
                    "valid_sw": True,
                    "D": D,
                    "M": float(rng.normal(0, 0.05)),
                    "rv": rvs,
                }
            )
    return panel


class TestGates(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(3)

    def test_gate_a_valid_weeks(self):
        p = [r for r in _sim_panel(self.rng, 0.5) if r["k"] < 39]
        v = S.verdict_from_panel(p, set(range(39)))
        self.assertEqual(v["verdict"], "INCONCLUSIVE")
        self.assertFalse(v["gates"]["gate_a"])
        self.assertIsNone(v["beta_D"])

    def test_gate_b_sector_weeks(self):
        p = [r for r in _sim_panel(self.rng, 0.5) if r["sector"] in C.SECTORS[:6]]  # 300 < 350
        v = S.verdict_from_panel(p, set(range(50)))
        self.assertTrue(v["gates"]["gate_a"])
        self.assertTrue(v["gates"]["gate_c"] is False or True)
        self.assertFalse(v["gates"]["gate_b"])
        self.assertEqual(v["verdict"], "INCONCLUSIVE")

    def test_gate_c_sectors_with_20(self):
        full = _sim_panel(self.rng, 0.5)
        # 7 sectors keep 50 weeks; 4 sectors keep 19 weeks -> 350+76=426 >= 350 but only 7 sectors >= 20
        p = [r for r in full if r["sector"] in C.SECTORS[:7] or r["k"] < 19]
        v = S.verdict_from_panel(p, set(range(50)))
        self.assertTrue(v["gates"]["gate_a"])
        self.assertTrue(v["gates"]["gate_b"])
        self.assertFalse(v["gates"]["gate_c"])
        self.assertEqual(v["verdict"], "INCONCLUSIVE")

    def test_gates_met_pass(self):
        v = S.verdict_from_panel(_sim_panel(self.rng, 0.3), set(range(50)))
        self.assertEqual(v["verdict"], "PASS")

    def test_dk_failure_inconclusive(self):
        v = S.verdict_from_panel(_sim_panel(self.rng, 0.0, constD=True), set(range(50)))
        self.assertTrue(v["gates"]["all_met"])
        self.assertFalse(v["dk_ok"])
        self.assertEqual(v["verdict"], "INCONCLUSIVE")

    def test_dk_failure_singular(self):
        p = _sim_panel(self.rng, 0.0)
        for r in p:
            r["M"] = 0.0  # M column all zero -> singular X'X
        v = S.verdict_from_panel(p, set(range(50)))
        self.assertFalse(v["dk_ok"])
        self.assertEqual(v["verdict"], "INCONCLUSIVE")

    def test_valid_week_needs_6_sector_weeks(self):
        # 6 sectors with 7 names -> only 5 sector-weeks pass the 8-name floor -> 0 valid weeks
        fx = synth.build_full(
            "few",
            gamma=0.3,
            seed=21,
            n_per_sector={s: (7 if i < 6 else 10) for i, s in enumerate(C.SECTORS)},
            buffer_items=False,
        )
        rc, v = run_score(fx)
        self.assertEqual(rc, 0)
        self.assertEqual(v["gates"]["valid_weeks"], 0)
        self.assertEqual(v["verdict"], "INCONCLUSIVE")


class TestBuffer(unittest.TestCase):
    def a(self, s):
        return C.assign_week(C.parse_time_published(s))

    def test_winter_edges(self):
        self.assertIsNone(self.a("20270108T160000"))  # Fri 11:00:00 EST dropped
        self.assertEqual(self.a("20270108T155959"), date(2027, 1, 4))  # 10:59:59 kept, week w
        self.assertEqual(self.a("20270109T020000"), date(2027, 1, 11))  # Fri 21:00 EST kept, week w+1
        self.assertIsNone(self.a("20270109T015959"))  # 20:59:59 dropped
        self.assertIsNone(self.a("20270108T210000"))  # 16:00 cutoff itself dropped

    def test_dst_spring_2027(self):
        # 2027-03-14 DST starts; Fri 2027-03-19 is EDT (UTC-4)
        self.assertIsNone(self.a("20270319T150000"))
        self.assertEqual(self.a("20270319T145959"), date(2027, 3, 15))
        self.assertEqual(self.a("20270320T010000"), date(2027, 3, 22))
        self.assertIsNone(self.a("20270320T005959"))
        # Fri 2027-03-12 still EST
        self.assertIsNone(self.a("20270312T160000"))
        self.assertEqual(self.a("20270312T155959"), date(2027, 3, 8))
        # Sunday 2027-03-14 02:30Z..: weekend items belong to next week
        self.assertEqual(self.a("20270314T120000"), date(2027, 3, 15))

    def test_dst_fall_2027(self):
        # 2027-11-07 DST ends; Fri 2027-11-05 EDT, Fri 2027-11-12 EST
        self.assertIsNone(self.a("20271105T150000"))
        self.assertEqual(self.a("20271105T145959"), date(2027, 11, 1))
        self.assertEqual(self.a("20271106T010000"), date(2027, 11, 8))
        self.assertIsNone(self.a("20271112T160000"))
        self.assertEqual(self.a("20271112T155959"), date(2027, 11, 8))
        self.assertEqual(self.a("20271113T020000"), date(2027, 11, 15))

    def test_start_a23_and_end(self):
        self.assertEqual(self.a("20261205T020000"), date(2026, 12, 7))  # 2026-12-04 21:00 ET first kept
        self.assertIsNone(self.a("20261205T015959"))  # band
        self.assertIsNone(self.a("20261204T155959"))  # 10:59:59 ET: pre-start, never scored
        self.assertIsNone(self.a("20261202T120000"))  # C-PRE window: never scored
        self.assertEqual(self.a("20271119T155959"), date(2027, 11, 15))  # last week, 10:59:59 EST
        self.assertIsNone(self.a("20271120T020000"))  # after last cutoff

    def test_et_input_equivalence(self):
        t = datetime(2027, 1, 8, 11, 0, tzinfo=C.ET)
        self.assertTrue(C.in_buffer_band(t))
        self.assertFalse(C.in_buffer_band(t - timedelta(seconds=1)))
        self.assertFalse(C.in_buffer_band(datetime(2027, 1, 8, 21, 0, tzinfo=C.ET)))

    def test_bad_time_published(self):
        with self.assertRaises(C.StudyStop):
            C.parse_time_published("2027-01-08T16:00:00Z")


def _uni():
    return C.Universe(
        {"AAA": "AAA", "GOOG": "GOOG", "GOOGL": "GOOG"}, {"AAA": "Energy", "GOOG": "Communication Services"}
    )


def _call(items, pull, tf=datetime(2027, 1, 4, tzinfo=UTC), hours=24, ok=True, cap=False):
    return C.Call(
        "r", tf.astimezone(C.ET), (tf + timedelta(hours=hours)).astimezone(C.ET), pull, ok, cap, len(items), items
    )


class TestDedupTiming(unittest.TestCase):
    def test_dedup_earliest_pull_frozen(self):
        it1 = synth.item("u1", datetime(2027, 1, 5, 14, tzinfo=UTC), [("AAA", 0.9, 0.5)])
        it2 = synth.item("u1", datetime(2027, 1, 5, 14, tzinfo=UTC), [("AAA", 0.9, -0.7)])  # vendor re-score
        it3 = synth.item("u1", datetime(2027, 1, 5, 15, tzinfo=UTC), [("AAA", 0.9, 0.1)])  # other time_published
        later = _call([it2], datetime(2027, 1, 6, 2, tzinfo=UTC))
        early = _call([it1, it3], datetime(2027, 1, 6, 1, tzinfo=UTC))
        items, ctr = C.build_items([later, early], _uni())
        self.assertEqual(len(items), 2)
        self.assertEqual(ctr["n_dup_items"], 1)
        self.assertEqual(items[("u1", "20270105T140000")].entries[0].score, 0.5)

    def test_late_pull_excluded(self):
        cutoff = C.cutoff_for_monday(date(2027, 1, 4))
        dl = (cutoff + timedelta(hours=24)).astimezone(UTC)
        ok = synth.item("u-ok", datetime(2027, 1, 5, 14, tzinfo=UTC), [("AAA", 0.9, 0.5)])
        late = synth.item("u-late", datetime(2027, 1, 5, 15, tzinfo=UTC), [("AAA", 0.9, 0.5)])
        items, _ = C.build_items([_call([ok], dl - timedelta(seconds=1)), _call([late], dl)], _uni())
        ent, cnt = C.attribute(items)
        self.assertEqual(len(ent[("Energy", date(2027, 1, 4))]["AAA"]), 1)
        self.assertEqual(cnt["late_dropped"][date(2027, 1, 4)], 1)

    def test_relevance_and_repeat_ticker(self):
        it = synth.item(
            "u", datetime(2027, 1, 5, 14, tzinfo=UTC), [("AAA", 0.5, 0.2), ("AAA", 0.9, 0.9), ("XXX", 0.9, 0.1)]
        )
        lo = synth.item("v", datetime(2027, 1, 5, 14, tzinfo=UTC), [("AAA", 0.4999, 0.2)])
        items, _ = C.build_items([_call([it, lo], datetime(2027, 1, 6, tzinfo=UTC))], _uni())
        e = items[("u", "20270105T140000")]
        self.assertEqual([(x.company, x.score) for x in e.entries], [("AAA", 0.2)])  # first kept, 0.5 passes
        self.assertEqual(e.n_unmapped, 1)
        self.assertEqual(items[("v", "20270105T140000")].entries, [])

    def test_share_class_pooling(self):
        a = synth.item("a", datetime(2027, 1, 5, 14, tzinfo=UTC), [("GOOGL", 0.9, 0.4), ("GOOG", 0.9, -0.4)])
        b = synth.item("b", datetime(2027, 1, 6, 14, tzinfo=UTC), [("GOOG", 0.8, 0.1)])
        items, _ = C.build_items([_call([a, b], datetime(2027, 1, 7, tzinfo=UTC), hours=72)], _uni())
        self.assertEqual(len(items[("a", "20270105T140000")].entries), 1)  # one per company per item
        ent, _ = C.attribute(items)
        q = C.qualifying(ent[("Communication Services", date(2027, 1, 4))])
        self.assertEqual(list(q), ["GOOG"])
        self.assertEqual(len(q["GOOG"]), 2)

    def test_d1_alias_loading_pools(self):
        root = synth.new_root("d1")
        d1, _ = synth.write_d1(root, 10)
        uni = C.load_d1(d1)
        self.assertEqual(uni.symbol_to_company["ZZBA"], "ZZB")
        self.assertEqual(uni.symbol_to_company["ZZB"], "ZZB")
        self.assertEqual(len(uni.company_sector), 110)


class TestCoverage(unittest.TestCase):
    MON = date(2027, 1, 11)

    def _calls(self, skip=frozenset(), cap_day=None, empty_day=None, pull_delay=timedelta(0)):
        cs = []
        d = date(2027, 1, 8)
        while d <= date(2027, 1, 16):
            if d not in skip:
                a = datetime.combine(d, time(0), tzinfo=UTC)
                n = 1000 if d == cap_day else (0 if d == empty_day else 5)
                cs.append(
                    C.Call(
                        "r",
                        a.astimezone(C.ET),
                        (a + timedelta(days=1)).astimezone(C.ET),
                        a + timedelta(days=1, hours=1) + pull_delay,
                        n < 1000,
                        n >= 1000,
                        n,
                        [{}] * n,
                    )
                )
            d += timedelta(days=1)
        return cs

    def test_complete_week_valid(self):
        ok, _ = C.week_coverage(self._calls(), set(synth.calendar_dates()))
        self.assertTrue(ok[self.MON])

    def test_missing_weekend_day_invalidates(self):
        ok, _ = C.week_coverage(self._calls(skip={date(2027, 1, 10)}), set(synth.calendar_dates()))
        self.assertFalse(ok[self.MON])

    def test_capped_window_invalidates(self):
        ok, rec = C.week_coverage(self._calls(cap_day=date(2027, 1, 12)), set(synth.calendar_dates()))
        self.assertFalse(ok[self.MON])
        self.assertEqual(rec[(self.MON, date(2027, 1, 12))]["capped_calls"], 1)

    def test_empty_market_day_invalidates(self):
        ok, _ = C.week_coverage(self._calls(empty_day=date(2027, 1, 13)), set(synth.calendar_dates()))
        self.assertFalse(ok[self.MON])

    def test_late_coverage_invalidates(self):
        ok, _ = C.week_coverage(self._calls(pull_delay=timedelta(days=3)), set(synth.calendar_dates()))
        self.assertFalse(ok[self.MON])

    def test_failed_root_gives_no_coverage(self):
        root = synth.new_root("d2f")
        r = synth.write_d2_root(
            root,
            "p",
            [
                {
                    "time_from": "20270108T0000",
                    "time_to": "20270109T0000",
                    "pull_ts": datetime(2027, 1, 9, 1, tzinfo=UTC),
                    "feed": [],
                }
            ],
            status="FAILED",
        )
        calls, info = C.load_d2_root(r)
        self.assertEqual(calls, [])
        self.assertFalse(info["usable"])

    def test_tampered_root_gives_no_coverage(self):
        root = synth.new_root("d2t")
        r = synth.write_d2_root(
            root,
            "p",
            [
                {
                    "time_from": "20270108T0000",
                    "time_to": "20270109T0000",
                    "pull_ts": datetime(2027, 1, 9, 1, tzinfo=UTC),
                    "feed": [],
                }
            ],
        )
        (r / "MANIFEST").write_text("changed\n")
        calls, _info = C.load_d2_root(r)
        self.assertEqual(calls, [])

    def test_vendor_error_call_not_ok(self):
        root = synth.new_root("d2e")
        r = synth.write_d2_root(
            root,
            "p",
            [
                {
                    "time_from": "20270108T0000",
                    "time_to": "20270109T0000",
                    "pull_ts": datetime(2027, 1, 9, 1, tzinfo=UTC),
                    "feed": [],
                    "payload": {"Note": "rate limit"},
                }
            ],
        )
        calls, _ = C.load_d2_root(r)
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0].ok)

    def test_missing_pull_day_full_pipeline(self):
        fx = synth.build_full("miss", gamma=0.3, seed=31, skip_days={date(2027, 2, 7)}, buffer_items=False)
        rc, v = run_score(fx)
        self.assertEqual(rc, 0)
        self.assertEqual(v["gates"]["valid_weeks"], 49)
        self.assertEqual(v["health_meta"]["n_weeks_coverage_invalid"], 1)


class TestRV(unittest.TestCase):
    def setUp(self):
        self.cal = synth.calendar_dates()

    def _px(self, f):
        return {d: f(i, d) for i, d in enumerate(self.cal)}

    def test_rv_formula_holiday_week(self):
        px = self._px(lambda i, d: 100 * math.exp(0.01 * (i % 2)))
        m = date(2027, 11, 22)  # 4 sessions (Thanksgiving 11-25)
        rv = _rv(px, self.cal, m, set(), "XLK")
        self.assertAlmostEqual(rv, math.sqrt(252 / 4 * 4 * 0.01**2), places=12)

    def test_rv_n_lt_3_invalid(self):
        cal = [d for d in self.cal if not (date(2027, 1, 11) <= d <= date(2027, 1, 13))]  # 2 sessions
        px = {d: 100 * (1 + 0.01 * (i % 3)) for i, d in enumerate(cal)}
        self.assertIsNone(_rv(px, cal, date(2027, 1, 11), set(), "XLK"))

    def test_rv_zero_invalid(self):
        self.assertIsNone(_rv(self._px(lambda i, d: 100.0), self.cal, date(2027, 1, 11), set(), "XLK"))

    def test_missing_bar_invalid(self):
        px = self._px(lambda i, d: 100 * (1 + 0.01 * (i % 3)))
        del px[date(2027, 1, 13)]
        self.assertIsNone(_rv(px, self.cal, date(2027, 1, 11), set(), "XLK"))
        del px[date(2027, 1, 8)]  # previous session (prior week) missing
        self.assertIsNone(_rv(px, self.cal, date(2027, 1, 4), set(), "XLK"))

    def test_big_move_needs_verification(self):
        px = self._px(lambda i, d: 100 * (1 + 0.01 * (i % 3)))
        px[date(2027, 1, 13)] = px[date(2027, 1, 12)] * 1.4
        self.assertIsNone(_rv(px, self.cal, date(2027, 1, 11), set(), "XLK"))
        self.assertIsNotNone(_rv(px, self.cal, date(2027, 1, 11), {date(2027, 1, 13), date(2027, 1, 14)}, "XLK"))

    def test_sector_signal_floor_and_ddof(self):
        E = C.Entry
        by = {f"N{i}": [E(f"N{i}", "Energy", 1.0, i / 10), E(f"N{i}", "Energy", 0.5, i / 10)] for i in range(8)}
        by["N9"] = [E("N9", "Energy", 1.0, 5.0)]  # 1 entry: not qualifying
        D, M, n = S.sector_signal(by)
        self.assertEqual(n, 8)
        self.assertAlmostEqual(D, float(np.std([i / 10 for i in range(8)], ddof=1)))
        self.assertAlmostEqual(M, 0.35)
        del by["N7"]
        self.assertIsNone(S.sector_signal(by))

    def test_name_score_relevance_weighted(self):
        E = C.Entry
        self.assertAlmostEqual(S.name_score([E("a", "x", 0.5, 1.0), E("a", "x", 1.0, -0.5)]), 0.0)


def _dk_slow(y, X, t, L):
    """Independent reference: explicit double sum over observation pairs."""
    n, k = X.shape
    B = np.linalg.inv(X.T @ X)
    b = np.linalg.solve(X.T @ X, X.T @ y)
    e = y - X @ b
    S_ = np.zeros((k, k))
    for i in range(n):
        for j in range(n):
            lag = abs(int(t[i]) - int(t[j]))
            if lag <= L:
                S_ += (1 - lag / (L + 1)) * e[i] * e[j] * np.outer(X[i], X[j])
    return b, B @ S_ @ B


class TestDK(unittest.TestCase):
    def test_dk_matches_slow_reference(self):
        rng = np.random.default_rng(5)
        n_t, n_s = 9, 3
        t = np.repeat(np.array([0, 1, 2, 4, 5, 6, 7, 8, 10]), n_s)  # gaps (weeks 3, 9 missing)
        X = np.column_stack([np.tile(np.eye(n_s), (n_t, 1)), rng.normal(size=(n_t * n_s, 2))])
        y = X @ np.array([0.1, 0.2, 0.3, 0.5, -0.2]) + rng.normal(size=n_t * n_s)
        b1, V1, _ = S.dk_ols(y, X, t, 3)
        b2, V2 = _dk_slow(y, X, t, 3)
        np.testing.assert_allclose(b1, b2, rtol=1e-10, atol=1e-12)
        np.testing.assert_allclose(V1, V2, rtol=1e-9, atol=1e-14)

    def test_dk_lag0_is_cluster_by_week(self):
        rng = np.random.default_rng(6)
        t = np.repeat(np.arange(6), 4)
        X = np.column_stack([np.ones(24), rng.normal(size=24)])
        y = rng.normal(size=24)
        _, V, e = S.dk_ols(y, X, t, 0)
        B = np.linalg.inv(X.T @ X)
        M = sum(np.outer(X[t == k].T @ e[t == k], X[t == k].T @ e[t == k]) for k in range(6))
        np.testing.assert_allclose(V, B @ M @ B, rtol=1e-10)


class TestRunGuards(unittest.TestCase):
    def test_refuses_before_scoring_date_without_synthetic(self):
        fx = {
            "d1": Path("/nonexistent/d1"),
            "d2": Path("/nonexistent/d2"),
            "d3": Path("/nonexistent/d3"),
            "cal": Path("/nonexistent/cal"),
        }
        rc, _ = run_score(fx, synthetic=False, today=date(2027, 12, 2))
        self.assertEqual(rc, 2)
        rc, _ = run_score(fx, synthetic=False)  # real clock (2026)
        self.assertEqual(rc, 2)
        with self.assertRaises(C.StudyStop) as cm:
            C.check_run_allowed(date(2027, 12, 2), False, [])
        self.assertEqual(cm.exception.code, "STOP_BEFORE_SCORING_DATE")
        C.check_run_allowed(date(2027, 12, 3), False, [])  # allowed on the scoring date

    def test_synthetic_flag_requires_fixture_paths(self):
        with self.assertRaises(C.StudyStop) as cm:
            C.check_run_allowed(date(2026, 12, 5), True, [Path("/srv/elsewhere/research")])
        self.assertEqual(cm.exception.code, "STOP_SYNTHETIC_PATH")
        bare = C.SYNTHETIC_ROOT / "no_marker_dir"
        bare.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(C.StudyStop):
            C.check_run_allowed(date(2026, 12, 5), True, [bare])

    def test_calendar_span_stop(self):
        root = synth.new_root("cal")
        p = synth.write_calendar(root, synth.calendar_dates(end=date(2027, 11, 23)))  # like the pinned span
        d1, _ = synth.write_d1(root)
        (root / "d2").mkdir()
        (root / "d3").mkdir()
        dl, vm = synth.write_delistings(root), synth.write_verified(root)
        rc, _, err = run_score_err(
            {"d1": d1, "d2": root / "d2", "d3": root / "d3", "cal": p, "delist": dl, "verified": vm}
        )
        self.assertEqual(rc, 2)
        self.assertIn("STOP_CALENDAR_SPAN", err)


class TestHealthIsolation(unittest.TestCase):
    FORBIDDEN = frozenset({"score", "numpy", "scipy", "pandas", "statistics", "math", "random"})

    def _imports(self, path):
        tree = ast.parse(Path(path).read_text())
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                mods.add((node.module or "").split(".")[0])
        return mods

    def test_health_and_common_cannot_import_scoring_or_numerics(self):
        pkg = PKG
        h = self._imports(pkg / "health.py")
        c = self._imports(pkg / "common.py")
        self.assertFalse(h & self.FORBIDDEN, h & self.FORBIDDEN)
        self.assertFalse(c & self.FORBIDDEN, c & self.FORBIDDEN)
        self.assertTrue(
            h <= {"__future__", "argparse", "json", "sys", "datetime", "pathlib", "typing", "quant_research"}, h
        )
        for name in ("sector_signal", "name_score", "dk_ols", "rv_week", "verdict_from_panel", "secondary_ic"):
            self.assertFalse(hasattr(H, name))
            self.assertFalse(hasattr(C, name))
        self.assertNotIn("import score", (pkg / "health.py").read_text())
        self.assertNotIn("import score", (pkg / "common.py").read_text())

    def test_health_counts_on_fixture(self):
        fx = synth.build_full("health", gamma=0.3, seed=41, skip_days={date(2027, 2, 7)})
        rep = H.health(fx["d1"], fx["d2"], fx["cal"], fx["cal_sha"])
        keys = set()

        def walk(o):
            if isinstance(o, dict):
                keys.update(o)
                [walk(v) for v in o.values()]
            elif isinstance(o, list):
                [walk(v) for v in o]

        walk(rep)
        self.assertFalse(
            keys
            & {
                "D",
                "M",
                "dispersion",
                "mean_sentiment",
                "beta_D",
                "rv",
                "RV",
                "score",
                "sentiment",
                "ic",
                "p_one_sided",
            },
            keys,
        )
        wk = {w["monday"]: w for w in rep["weeks"]}
        self.assertEqual(wk["2026-12-07"]["buffer_dropped_items"], 11)  # one per sector at Fri 12:30 ET
        self.assertEqual(rep["items"]["buffer_dropped_total"], 550)
        self.assertEqual(sum(not w["week_valid_coverage"] for w in rep["weeks"]), 1)
        self.assertFalse(wk["2027-02-08"]["week_valid_coverage"])
        self.assertEqual(wk["2026-12-07"]["sectors"]["Energy"]["qualifying_names"], 10)
        self.assertEqual(wk["2026-12-07"]["sector_weeks_meeting_8_name_floor"], 11)
        self.assertEqual(
            rep["items"]["ticker_mapping_failures"], 351
        )  # filler items 2026-12-04..2027-11-20 (352 days) minus skipped 2027-02-07
        self.assertGreater(rep["items"]["out_of_window_items"], 0)  # pre-start (C-PRE) filler never scored


class TestD3ParquetRealLoader(unittest.TestCase):
    """The REAL (non-synthetic) D3 read path, under pyarrow, on synthetic <ETF>.parquet files in the
    av_sector_etf_bars.py schema (bf8e9fb4...)."""

    ETFS = tuple(C.SECTOR_ETF.values())

    def _root(self, tag="pq", rows=None, skip=()):
        root = synth.new_root(tag)
        d3 = root / "d3"
        d3.mkdir()
        base = rows or [("2026-11-02", 100.0), ("2026-11-03", 101.5), ("2026-11-04", 100.25)]
        for etf in self.ETFS:
            if etf not in skip:
                synth.write_av_parquet(d3 / f"{etf}.parquet", etf, base)
        synth.seal(d3)
        return d3

    def test_schema_matches_writer_columns(self):
        d3 = self._root()
        import pyarrow.parquet as pq

        sch = pq.read_schema(d3 / "XLK.parquet")
        self.assertEqual(
            sch.names,
            [
                "date",
                "symbol",
                "open",
                "high",
                "low",
                "close",
                "adjusted_close",
                "volume",
                "dividend_amount",
                "split_coefficient",
            ],
        )
        self.assertEqual(str(sch.field("date").type), "date32[day]")

    def test_pandas_writer_path_reads_too(self):
        # mirrors write_symbol_table(): DataFrame -> date objects -> DataFrame.to_parquet(index=False)
        import pandas as pd

        d3 = self._root(skip=("XLE",))
        fr = pd.DataFrame(
            {
                "date": ["2026-11-02", "2026-11-03"],
                "symbol": ["XLE"] * 2,
                "adjusted_close": [50.0, 51.0],
                "volume": [10, 20],
            }
        )
        fr["date"] = pd.to_datetime(fr["date"]).dt.date
        fr.to_parquet(d3 / "XLE.parquet", index=False)
        synth.seal(d3)
        bars = S.load_bars(d3, synthetic=False)
        self.assertEqual(bars["XLE"], {date(2026, 11, 2): 50.0, date(2026, 11, 3): 51.0})

    def test_real_loader_reads_values_exactly(self):
        d3 = self._root()
        bars = S.load_bars(d3, synthetic=False)
        self.assertEqual(set(bars), set(self.ETFS))
        self.assertEqual(bars["XLK"], {date(2026, 11, 2): 100.0, date(2026, 11, 3): 101.5, date(2026, 11, 4): 100.25})

    def test_only_date_and_adjusted_close_are_used(self):
        # unadjusted close differs wildly from adjusted_close; only adjusted_close may be used
        import pyarrow as pa
        import pyarrow.parquet as pq

        d3 = self._root(skip=("XLU",))
        tbl = pa.table(
            {
                "date": [date(2026, 11, 2), date(2026, 11, 3)],
                "adjusted_close": [10.0, 11.0],
                "close": [999.0, 888.0],
                "volume": [1, 2],
            }
        )
        pq.write_table(tbl, d3 / "XLU.parquet")
        synth.seal(d3)
        self.assertEqual(S.load_bars(d3, synthetic=False)["XLU"], {date(2026, 11, 2): 10.0, date(2026, 11, 3): 11.0})

    def test_real_mode_refuses_csv_only_root(self):
        d3 = self._root(skip=("XLF",))
        with open(d3 / "XLF.csv", "w") as fh:
            fh.write("date,symbol,adjusted_close,volume\n2026-11-02,XLF,1.0,5\n")
        synth.seal(d3)
        with self.assertRaises(C.StudyStop) as cm:
            S.load_bars(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_D3_MISSING")
        self.assertEqual(S.load_bars(d3, synthetic=True)["XLF"], {date(2026, 11, 2): 1.0})  # synthetic-only fallback

    def test_missing_etf_stops(self):
        d3 = self._root(skip=("XLV",))
        with self.assertRaises(C.StudyStop) as cm:
            S.load_bars(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_D3_MISSING")

    def test_missing_adjusted_close_column_stops(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        d3 = self._root(skip=("XLB",))
        pq.write_table(pa.table({"date": [date(2026, 11, 2)], "close": [1.0]}), d3 / "XLB.parquet")
        synth.seal(d3)
        with self.assertRaises(C.StudyStop) as cm:
            S.load_bars(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_D3_SCHEMA")

    def test_duplicate_date_stops(self):
        d3 = self._root(skip=("XLI",), rows=None)
        synth.write_av_parquet(d3 / "XLI.parquet", "XLI", [("2026-11-02", 1.0), ("2026-11-02", 1.1)])
        synth.seal(d3)
        with self.assertRaises(C.StudyStop) as cm:
            S.load_bars(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_D3_DUP_DATE")

    def test_null_adjusted_close_stops(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        d3 = self._root(skip=("XLP",))
        pq.write_table(
            pa.table(
                {
                    "date": [date(2026, 11, 2)],
                    "adjusted_close": pa.array([None], pa.float64()),
                    "volume": pa.array([5], pa.int64()),
                }
            ),
            d3 / "XLP.parquet",
        )
        synth.seal(d3)
        with self.assertRaises(C.StudyStop) as cm:
            S.load_bars(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_D3_SCHEMA")

    def test_corrupt_parquet_stops(self):
        d3 = self._root(skip=("XLY",))
        (d3 / "XLY.parquet").write_bytes(b"not a parquet file")
        synth.seal(d3)
        with self.assertRaises(C.StudyStop) as cm:
            S.load_bars(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_D3_UNREADABLE")

    def test_tampered_after_seal_stops(self):
        d3 = self._root()
        synth.write_av_parquet(d3 / "XLK.parquet", "XLK", [("2026-11-02", 1.0)])
        with self.assertRaises(C.StudyStop) as cm:
            S.load_bars(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_SUMS_MISMATCH")

    def test_full_nonsynthetic_run_equals_csv_run(self):
        """Whole pipeline through the real loader (parquet, no --synthetic, clock injected to the scoring date)
        gives the same statistic as the synthetic CSV route on identically-seeded data."""
        a = synth.build_full("pq_real", gamma=0.30, seed=11, d3_format="parquet")
        b = synth.build_full("csv_ref", gamma=0.30, seed=11, d3_format="csv")
        rc_a, va = run_score(a, synthetic=False, today=date(2027, 12, 3))
        rc_b, vb = run_score(b)
        self.assertEqual((rc_a, rc_b), (0, 0))
        self.assertFalse(va["synthetic"])
        self.assertEqual(va["verdict"], "PASS")
        for k in ("beta_D", "se_D", "t_D", "p_one_sided", "df"):
            self.assertEqual(va[k], vb[k], k)
        self.assertIn("pyarrow", va["runtime"])

    def test_real_run_still_refused_before_2027_12_03_with_parquet(self):
        a = synth.build_full("pq_guard", gamma=0.0, seed=5, d3_format="parquet")
        rc, _, err = run_score_err(a, synthetic=False, today=date(2027, 12, 2))
        self.assertEqual(rc, 2)
        self.assertIn("STOP_BEFORE_SCORING_DATE", err)

    def test_fixture_override_is_test_only(self):
        pkg = PKG
        for n in ("common.py", "score.py", "health.py"):
            self.assertNotIn("NEWS_DISPERSION_TEST_FIXTURE_ROOT", (pkg / n).read_text())
            self.assertNotIn("os.environ", (pkg / n).read_text())


class TestCalendarPin(unittest.TestCase):
    def test_calendar_sha_is_required_argument(self):
        fx = synth.build_full("calreq", gamma=0.0, seed=21)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            run_score_err(fx, with_sha=False)
        self.assertEqual(cm.exception.code, 2)

    def test_wrong_sha_refuses(self):
        fx = synth.build_full("calwrong", gamma=0.0, seed=22)
        rc, _, err = run_score_err(fx, cal_sha="1" * 64)
        self.assertEqual(rc, 2)
        self.assertIn("STOP_CALENDAR_SHA", err)

    def test_malformed_sha_refuses(self):
        fx = synth.build_full("calbad", gamma=0.0, seed=23)
        good = C.sha256_file(fx["cal"])
        for bad in (good[:12], good.upper(), good + "0", "", " " + good):
            rc, _, err = run_score_err(fx, cal_sha=bad)
            self.assertEqual(rc, 2, bad)
            self.assertIn("STOP_CALENDAR_SHA", err)

    def test_calendar_edited_after_pin_refuses(self):
        fx = synth.build_full("caledit", gamma=0.0, seed=24)
        good = C.sha256_file(fx["cal"])
        with open(fx["cal"], "a") as fh:
            fh.write("2027-11-29\n")
        rc, _, err = run_score_err(fx, cal_sha=good)
        self.assertEqual(rc, 2)
        self.assertIn("STOP_CALENDAR_SHA", err)

    def test_calendar_ending_2027_11_23_refuses_even_with_correct_sha(self):
        fx = synth.build_full("cal1123", gamma=0.0, seed=25)
        short = synth.write_calendar(synth.new_root("shortcal"), synth.calendar_dates(end=date(2027, 11, 23)))
        fx = dict(fx, cal=short, cal_sha=C.sha256_file(short))
        rc, v, err = run_score_err(fx)
        self.assertEqual(rc, 2)
        self.assertIsNone(v)
        self.assertIn("STOP_CALENDAR_SPAN", err)

    def test_calendar_ending_2027_11_24_refuses(self):
        fx = synth.build_full("cal1124", gamma=0.0, seed=26)
        short = synth.write_calendar(synth.new_root("shortcal2"), synth.calendar_dates(end=date(2027, 11, 24)))
        rc, _, err = run_score_err(dict(fx, cal=short, cal_sha=C.sha256_file(short)))
        self.assertEqual(rc, 2)
        self.assertIn("STOP_CALENDAR_SPAN", err)

    def test_calendar_starting_too_late_refuses(self):
        fx = synth.build_full("calstart", gamma=0.0, seed=27)
        late = synth.write_calendar(synth.new_root("latecal"), synth.calendar_dates(start=date(2026, 12, 1)))
        rc, _, err = run_score_err(dict(fx, cal=late, cal_sha=C.sha256_file(late)))
        self.assertEqual(rc, 2)
        self.assertIn("STOP_CALENDAR_SPAN", err)

    def test_calendar_with_11_25_session_or_without_11_26_refuses(self):
        fx = synth.build_full("calcontent", gamma=0.0, seed=28)
        base = synth.calendar_dates(end=date(2027, 12, 1))
        no_1126 = [d for d in base if d != date(2027, 11, 26)]
        with_1125 = sorted(set(base) | {date(2027, 11, 25)})
        for tag, ds in (("no1126", no_1126), ("with1125", with_1125)):
            p = synth.write_calendar(synth.new_root("cc_" + tag), ds)
            rc, _, err = run_score_err(dict(fx, cal=p, cal_sha=C.sha256_file(p)))
            self.assertEqual(rc, 2, tag)
            self.assertIn("STOP_CALENDAR_CONTENT", err)

    def test_calendar_through_2027_11_26_with_matching_sha_runs(self):
        fx = synth.build_full("calok", gamma=0.30, seed=11)
        rc, v, _ = run_score_err(fx)
        self.assertEqual(rc, 0)
        self.assertEqual(v["calendar"]["sha256"], C.sha256_file(fx["cal"]))
        self.assertEqual(v["verdict"], "PASS")

    def test_longer_calendar_also_accepted(self):
        fx = synth.build_full("callong", gamma=0.30, seed=11)
        p = synth.write_calendar(synth.new_root("longcal"), synth.calendar_dates(end=date(2027, 12, 31)))
        rc, v, _ = run_score_err(dict(fx, cal=p, cal_sha=C.sha256_file(p)))
        self.assertEqual(rc, 0)
        self.assertEqual(v["verdict"], "PASS")

    def test_no_hardcoded_l1016_pin_in_package(self):
        pkg = PKG
        for n in ("common.py", "score.py", "health.py"):
            src = (pkg / n).read_text()
            self.assertNotIn("0a9271ff", src)
            self.assertNotIn("xnys_sessions_20261102_20271123", src)

    def test_date_guard_still_applies_with_correct_calendar_sha(self):
        fx = synth.build_full("calguard", gamma=0.0, seed=29)
        rc, _, err = run_score_err(fx, synthetic=False, today=date(2027, 12, 2))
        self.assertEqual(rc, 2)
        self.assertIn("STOP_BEFORE_SCORING_DATE", err)


# =====================================================================================================
# r3 tests
# =====================================================================================================
def _fx_with(tag, **kw):
    """Small fixture root with D1/D2/D3 dirs empty-ish plus delistings/verified files, for argument/pin tests that
    fail before the pipeline needs real content. Returns an fx dict compatible with run_score_err."""
    root = synth.new_root(tag)
    d1, _ = synth.write_d1(root)
    (root / "d2").mkdir()
    (root / "d3").mkdir()
    cal = synth.write_calendar(root)
    dl = synth.write_delistings(root, kw.get("delist_rows", ()))
    vm = synth.write_verified(root, kw.get("verified_rows", ()))
    return {"d1": d1, "d2": root / "d2", "d3": root / "d3", "cal": cal, "delist": dl, "verified": vm, "root": root}


class TestRequiredPins(unittest.TestCase):
    """--delistings(+sha) and --verified-moves(+sha) REQUIRED, same pattern as --calendar(+sha)."""

    OPTS = ("--delistings", "--delistings-sha", "--verified-moves", "--verified-moves-sha")

    def test_each_option_is_a_required_argument(self):
        fx = _fx_with("req")
        for opt in self.OPTS:
            with self.subTest(opt=opt), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    run_score_err(fx, drop=(opt,))
                self.assertEqual(cm.exception.code, 2)

    def test_wrong_and_malformed_delistings_sha(self):
        fx = _fx_with("dsha")
        good = C.sha256_file(fx["delist"])
        for bad in ("1" * 64, good[:12], good.upper(), good + "0", "", " " + good):
            with self.subTest(bad=bad[:14]):
                rc, _, err = run_score_err(fx, shas={"--delistings-sha": bad})
                self.assertEqual(rc, 2)
                self.assertIn("STOP_DELISTINGS_SHA", err)

    def test_wrong_and_malformed_verified_sha(self):
        fx = _fx_with("vsha")
        good = C.sha256_file(fx["verified"])
        for bad in ("1" * 64, good[:12], good.upper(), good + "0", "", " " + good):
            with self.subTest(bad=bad[:14]):
                rc, _, err = run_score_err(fx, shas={"--verified-moves-sha": bad})
                self.assertEqual(rc, 2)
                self.assertIn("STOP_VERIFIED_SHA", err)

    def test_files_edited_after_pin_refuse(self):
        for key, opt, code, extra in (
            ("delist", "--delistings-sha", "STOP_DELISTINGS_SHA", "x\t2027-01-04\n"),
            ("verified", "--verified-moves-sha", "STOP_VERIFIED_SHA", " "),
        ):
            fx = _fx_with("edit_" + key)
            good = C.sha256_file(fx[key])
            with open(fx[key], "a") as fh:
                fh.write(extra)
            rc, _, err = run_score_err(fx, shas={opt: good})
            self.assertEqual(rc, 2, key)
            self.assertIn(code, err)

    def test_missing_file_refuses_with_sha_code(self):
        fx = _fx_with("missing")
        fx2 = dict(fx, delist=fx["root"] / "nope.tsv", delist_sha="2" * 64)
        rc, _, err = run_score_err(fx2)
        self.assertEqual((rc, "STOP_DELISTINGS_SHA" in err), (2, True))
        fx3 = dict(fx, verified=fx["root"] / "nope.json", verified_sha="2" * 64)
        rc, _, err = run_score_err(fx3)
        self.assertEqual((rc, "STOP_VERIFIED_SHA" in err), (2, True))

    def test_sha_is_checked_before_content_is_parsed(self):
        fx = _fx_with("order")
        bad = fx["root"] / "BAD_DELIST.tsv"
        bad.write_text("garbage\n")
        _rc, _, err = run_score_err(dict(fx, delist=bad, delist_sha=None), shas={"--delistings-sha": "3" * 64})
        self.assertIn("STOP_DELISTINGS_SHA", err)
        self.assertNotIn("STOP_DELIST_SCHEMA", err)
        badv = fx["root"] / "BAD_V.json"
        badv.write_text("{")
        _rc, _, err = run_score_err(dict(fx, verified=badv, verified_sha=None), shas={"--verified-moves-sha": "3" * 64})
        self.assertIn("STOP_VERIFIED_SHA", err)
        self.assertNotIn("STOP_VERIFIED_SCHEMA", err)

    def test_sealed_empty_files_are_accepted_and_recorded(self):
        fx = synth.build_full("emptyok", gamma=0.30, seed=11)
        self.assertEqual(Path(fx["delist"]).read_text(), "primary_symbol\tlast_session\n")  # header-only
        self.assertEqual(Path(fx["verified"]).read_text(), "[]")
        rc, v, _ = run_score_err(fx)
        self.assertEqual(rc, 0)
        self.assertEqual(v["delistings"]["sha256"], C.sha256_file(fx["delist"]))
        self.assertEqual(v["verified_moves"]["sha256"], C.sha256_file(fx["verified"]))
        self.assertEqual(v["verdict"], "PASS")
        # a header-only file with CRLF or without the final newline is still "empty"
        for text in ("primary_symbol\tlast_session", "primary_symbol\tlast_session\r\n"):
            p = fx["root"] / "EMPTY2.tsv"
            p.write_text(text)
            self.assertEqual(C.load_delistings(p, {"A"}), {})
            p.unlink()
        for text in (" []", "[]\n", "[ ]"):
            p = fx["root"] / "EMPTY2.json"
            p.write_text(text)
            self.assertEqual(C.load_verified_moves(p, {"XLE"}), {})
            p.unlink()

    def _delist_stop(self, text, tag, code):
        fx = _fx_with("dl_" + tag)
        p = fx["root"] / f"D_{tag}.tsv"
        p.write_bytes(text)
        rc, _, err = run_score_err(dict(fx, delist=p, delist_sha=C.sha256_file(p)))
        self.assertEqual(rc, 2, tag)
        self.assertIn(code, err, tag)

    def test_delistings_schema_stops(self):
        H_ = "primary_symbol\tlast_session\n"
        self._delist_stop(b"", "zero_byte", "STOP_DELIST_SCHEMA")  # a 0-byte file is NOT an empty file
        self._delist_stop(b"symbol\tlast_session\n", "badheader", "STOP_DELIST_SCHEMA")
        self._delist_stop((H_ + "S00N01\t2027-01-04\textra\n").encode(), "3fields", "STOP_DELIST_SCHEMA")
        self._delist_stop((H_ + "S00N01\t01/04/2027\n").encode(), "baddate", "STOP_DELIST_SCHEMA")
        self._delist_stop((H_ + "S00N01\t2027-01-04\nS00N01\t2027-01-05\n").encode(), "dup", "STOP_DELIST_SCHEMA")
        self._delist_stop((H_ + "NOSUCH\t2027-01-04\n").encode(), "unknown", "STOP_DELIST_UNKNOWN")
        self._delist_stop((H_ + "S00N01\t2027-01-09\n").encode(), "saturday", "STOP_DELIST_SESSION")  # not a session
        self._delist_stop((H_ + "S00N01\t2028-01-04\n").encode(), "beyond", "STOP_DELIST_SESSION")

    def test_verified_schema_stops(self):
        for tag, text in (
            ("zero", b""),
            ("dict", b"{}"),
            ("flat", b'["XLE", "2027-01-04"]'),
            ("etf", b'[["XXX", "2027-01-04"]]'),
            ("date", b'[["XLE", "nope"]]'),
            ("len", b'[["XLE"]]'),
            ("nonstr", b'[["XLE", 5]]'),
        ):
            fx = _fx_with("v_" + tag)
            p = fx["root"] / f"V_{tag}.json"
            p.write_bytes(text)
            rc, _, err = run_score_err(dict(fx, verified=p, verified_sha=C.sha256_file(p)))
            self.assertEqual(rc, 2, tag)
            self.assertIn("STOP_VERIFIED_SCHEMA", err, tag)

    def test_delistings_semantics_news_after_last_session_ignored(self):
        """v1.1 L38-40: items time-stamped after the name's last session are ignored (calendar day > last session, ET)."""
        root = synth.new_root("dlsem")
        d1, _ = synth.write_d1(root, 10)
        dl = synth.write_delistings(root, [("S00N01", "2027-01-06")])
        uni = C.load_d1(d1, dl)
        self.assertEqual(uni.last_session, {"S00N01": date(2027, 1, 6)})
        its = [synth.item(f"u{i}", datetime(2027, 1, 6 + i, 14, tzinfo=UTC), [("S00N01", 0.9, 0.5)]) for i in range(3)]
        items, _ = C.build_items([_call(its, datetime(2027, 1, 12, tzinfo=UTC), hours=24 * 5)], uni)
        kept = sorted(k[0] for k, it in items.items() if it.entries)
        self.assertEqual(kept, ["u0"])  # 01-06 kept (the last session day); 01-07 and 01-08 ignored
        # without a declaration nothing is dropped
        items2, _ = C.build_items([_call(its, datetime(2027, 1, 12, tzinfo=UTC), hours=24 * 5)], C.load_d1(d1))
        self.assertEqual(sorted(k[0] for k, it in items2.items() if it.entries), ["u0", "u1", "u2"])

    def test_verified_moves_reach_rv_week(self):
        fx = synth.build_full("vmflow", gamma=0.30, seed=11)
        vm = synth.write_verified(
            fx["root"], [("XLE", "2027-01-13"), ("XLE", "2027-01-14"), ("XLK", "2027-02-02")], name="VM2.json"
        )
        seen = {}
        orig = S.rv_week

        def spy(px, cal, monday, verified, etf, stale):
            seen.setdefault(etf, set()).update(verified)
            return orig(px, cal, monday, verified, etf, stale)

        S.rv_week = spy
        try:
            rc, _v, _ = run_score_err(dict(fx, verified=vm, verified_sha=C.sha256_file(vm)))
        finally:
            S.rv_week = orig
        self.assertEqual(rc, 0)
        self.assertEqual(seen["XLE"], {date(2027, 1, 13), date(2027, 1, 14)})
        self.assertEqual(seen["XLK"], {date(2027, 2, 2)})
        self.assertEqual(seen["XLF"], set())

    def test_health_calendar_sha_required_and_checked(self):
        fx = synth.build_full("hcal", gamma=0.3, seed=41)
        base = ["--d1-root", str(fx["d1"]), "--d2-parent", str(fx["d2"]), "--calendar", str(fx["cal"])]
        out = synth.new_root("hout") / "h.json"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            H.main(base + ["--out", str(out)])
        self.assertEqual(cm.exception.code, 2)
        for bad in ("1" * 64, fx["cal_sha"][:12], fx["cal_sha"].upper(), ""):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = H.main(base + ["--calendar-sha", bad, "--out", str(out)])
            self.assertEqual(rc, 2)
            self.assertIn("STOP_CALENDAR_SHA", err.getvalue())
        self.assertFalse(out.exists())
        self.assertEqual(H.main(base + ["--calendar-sha", fx["cal_sha"], "--out", str(out)]), 0)
        self.assertEqual(json.loads(out.read_text())["calendar_sha256"], fx["cal_sha"])

    def test_health_delistings_needs_its_sha(self):
        fx = synth.build_full("hdel", gamma=0.3, seed=41)
        base = [
            "--d1-root",
            str(fx["d1"]),
            "--d2-parent",
            str(fx["d2"]),
            "--calendar",
            str(fx["cal"]),
            "--calendar-sha",
            fx["cal_sha"],
        ]
        out = synth.new_root("hout2") / "h.json"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = H.main(base + ["--delistings", str(fx["delist"]), "--out", str(out)])
        self.assertEqual(rc, 2)
        self.assertIn("STOP_DELISTINGS_SHA", err.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = H.main(base + ["--delistings", str(fx["delist"]), "--delistings-sha", "1" * 64, "--out", str(out)])
        self.assertEqual(rc, 2)
        self.assertIn("STOP_DELISTINGS_SHA", err.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = H.main(base + ["--delistings-sha", fx["delist_sha"], "--out", str(out)])
        self.assertEqual(rc, 2)
        self.assertIn("STOP_DELISTINGS_SHA", err.getvalue())
        self.assertEqual(
            H.main(base + ["--delistings", str(fx["delist"]), "--delistings-sha", fx["delist_sha"], "--out", str(out)]),
            0,
        )


def _with_version(real, name, value):
    return {**real(), name: value}


class TestEnvPin(unittest.TestCase):
    """The recorded libraries must be installed (STOP_ENV otherwise) and their versions are recorded."""

    def test_check_env_returns_all_versions(self):
        got = C.check_env()
        self.assertEqual(set(got), {"python", *C.RECORDED_LIBS})
        self.assertNotIn("ABSENT", got.values())

    def test_each_missing_library_stops(self):
        real = C._installed_versions
        try:
            for name in C.RECORDED_LIBS:
                C._installed_versions = functools.partial(_with_version, real, name, "ABSENT")
                with self.subTest(lib=name):
                    with self.assertRaises(C.StudyStop) as cm:
                        C.check_env()
                    self.assertEqual(cm.exception.code, "STOP_ENV")
                    self.assertIn(name, str(cm.exception))
        finally:
            C._installed_versions = real

    def test_main_refuses_when_a_library_is_missing(self):
        fx = synth.build_full("envstop", gamma=0.0, seed=51)
        real = C._installed_versions
        C._installed_versions = lambda: {**real(), "scipy": "ABSENT"}
        try:
            rc, v, err = run_score_err(fx)
        finally:
            C._installed_versions = real
        self.assertEqual(rc, 2)
        self.assertIsNone(v)
        self.assertIn("STOP_ENV", err)

    def test_result_records_all_versions(self):
        rc, v, _ = run_score_err(synth.build_full("envrec", gamma=0.30, seed=11))
        self.assertEqual(rc, 0)
        self.assertEqual(v["runtime"], C.check_env())


class TestNoSyntheticOnCommandLine(unittest.TestCase):
    """--synthetic no longer exists on the command line, so the date gate cannot be bypassed from it."""

    def test_flag_is_rejected_by_argparse(self):
        fx = synth.build_full("nosyn", gamma=0.0, seed=61)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            run_score_err(fx, extra=("--synthetic",), synthetic=False)
        self.assertEqual(cm.exception.code, 2)

    def test_source_has_no_cli_flag_and_main_call_has_no_kwargs(self):
        src = (PKG / "score.py").read_text()
        self.assertNotIn('"--synthetic"', src)
        self.assertNotIn("'--synthetic'", src)
        self.assertIn("sys.exit(main())", src)
        tree = ast.parse(src)
        main_fn = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"][0]
        self.assertEqual([a.arg for a in main_fn.args.kwonlyargs], ["fixture_mode"])

    def test_subprocess_cli_rejects_flag_and_refuses_before_date(self):
        import subprocess

        fx = synth.build_full("clisub", gamma=0.0, seed=62)
        out = synth.new_root("cliout") / "v.json"
        base = [
            sys.executable,
            "-B",
            "-m",
            "quant_research.strategies.news_dispersion_sector_vol.score",
            "--d1-root",
            str(fx["d1"]),
            "--d2-parent",
            str(fx["d2"]),
            "--d3-root",
            str(fx["d3"]),
            "--calendar",
            str(fx["cal"]),
            "--calendar-sha",
            fx["cal_sha"],
            "--delistings",
            str(fx["delist"]),
            "--delistings-sha",
            fx["delist_sha"],
            "--verified-moves",
            str(fx["verified"]),
            "--verified-moves-sha",
            fx["verified_sha"],
            "--addendum-sha",
            fx["addendum_sha"],
            "--out",
            str(out),
        ]
        r = subprocess.run(base + ["--synthetic"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("unrecognized arguments", r.stderr)
        self.assertFalse(out.exists())
        if datetime.now(C.ET).date() < C.SCORING_DATE_ET:  # the real-clock gate (true until 2027-12-03 ET)
            r = subprocess.run(base, capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertIn("STOP_BEFORE_SCORING_DATE", r.stderr)
            self.assertFalse(out.exists())

    def test_fixture_mode_keyword_still_requires_marked_paths(self):
        fx = _fx_with("fm")
        bare = Path(synth.C.SYNTHETIC_ROOT) / "plain_copy_dir"
        bare.mkdir(parents=True, exist_ok=True)
        rc, _, err = run_score_err(dict(fx, d1=bare))
        self.assertEqual(rc, 2)
        self.assertIn("STOP_SYNTHETIC_PATH", err)


class TestGoverningAddendumSha(unittest.TestCase):
    """the result 'spec' field records the addendum sha PASSED IN, never the superseded r1 sha."""

    R1_SHA = "9e9cb6a727a7565f478ac24a7b48335e912ec4b2abd8d8bfc4c55f3d6346b81b"

    def test_required_and_recorded(self):
        fx = synth.build_full("s8a", gamma=0.30, seed=11)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            run_score_err(fx, drop=("--addendum-sha",))
        self.assertEqual(cm.exception.code, 2)
        mine = "c" * 64
        rc, v, _ = run_score_err(fx, shas={"--addendum-sha": mine})
        self.assertEqual(rc, 0)
        self.assertEqual(v["spec"]["addendum_governing_sha256"], mine)
        self.assertNotIn("s8a", v["spec"])  # old r1 field name is gone
        self.assertNotIn(self.R1_SHA, json.dumps(v))

    def test_malformed_addendum_sha_refuses(self):
        fx = synth.build_full("s8abad", gamma=0.0, seed=63)
        for bad in ("c" * 63, "C" * 64, "", "g" * 64):
            rc, _, err = run_score_err(fx, shas={"--addendum-sha": bad})
            self.assertEqual(rc, 2, bad)
            self.assertIn("STOP_ADDENDUM_SHA", err)

    def test_r1_sha_not_in_package_code(self):
        for n in ("score.py", "common.py", "health.py"):
            self.assertNotIn(self.R1_SHA, (PKG / n).read_text())


def _eq_edit(target_etf, spec):
    """d3_edit for synth.build_full: spec = {iso: ('eq', volume|None) | ('drop',)}; 'eq' sets adjusted_close equal
    to the (already edited) prior row's, in calendar order."""

    def edit(etf, rows):
        if etf != target_etf:
            return rows
        out = []
        for d_, e_, p_, v_ in rows:
            act = spec.get(d_)
            if act is None:
                out.append((d_, e_, p_, v_))
            elif act[0] == "eq":
                out.append((d_, e_, out[-1][2], act[1]))
            elif act[0] == "drop":
                continue
        return out

    return edit


class TestStaleRule(unittest.TestCase):
    """r3 stale rule (v1.1 s7): unit = ETF-day; clauses (i) equal close & volume 0/missing,
    (ii) missing bar on a pinned session, (iii) >= 3 consecutive sessions each equal to the prior (all stale)."""

    def setUp(self):
        self.cal = synth.calendar_dates()
        self.px = {d: 100.0 + 0.37 * i for i, d in enumerate(self.cal)}  # strictly increasing: never equal to any other
        self.vol = dict.fromkeys(self.cal, 1000)

    def _eq(self, days, vol=1000):
        for d in days:
            i = self.cal.index(d)
            self.px[d] = self.px[self.cal[i - 1]]
            self.vol[d] = vol

    def test_clean_series_has_no_stale_day(self):
        self.assertEqual(S.stale_days(self.px, self.vol, self.cal), {})

    def test_clause_i_volume_zero_vs_null_vs_positive(self):
        d = date(2027, 1, 13)
        for v, exp in ((0, {d: ("i",)}), (None, {d: ("i",)}), (1, {}), (1000, {})):
            self.setUp()
            self._eq([d], vol=v)
            self.assertEqual(S.stale_days(self.px, self.vol, self.cal), exp, v)
        self.setUp()
        self.vol[d] = 0  # volume 0 but close CHANGED: not stale
        self.assertEqual(S.stale_days(self.px, self.vol, self.cal), {})
        self.vol.pop(d)  # volume key absent = missing, close changed: not stale
        self.assertEqual(S.stale_days(self.px, self.vol, self.cal), {})

    def test_clause_ii_missing_session(self):
        del self.px[date(2027, 1, 13)]
        self.assertEqual(S.stale_days(self.px, self.vol, self.cal), {date(2027, 1, 13): ("ii",)})
        self.assertIsNone(
            S.rv_week(self.px, self.cal, date(2027, 1, 11), set(), "XLE", S.stale_days(self.px, self.vol, self.cal))
        )

    def test_clause_ii_only_pinned_sessions_up_to_last_target_friday(self):
        cal = self.cal + [date(2027, 11, 29)]  # a session after 2027-11-26 is never checked
        self.assertEqual(S.stale_days(self.px, self.vol, cal), {})

    def test_clause_iii_run_of_2_not_stale_run_of_3_stale(self):
        two = [date(2027, 1, 12), date(2027, 1, 13)]
        self._eq(two)
        self.assertEqual(S.stale_days(self.px, self.vol, self.cal), {})
        self.assertIsNotNone(_rv(self.px, self.cal, date(2027, 1, 11), set(), "XLE", self.vol))
        self.setUp()
        three = [date(2027, 1, 12), date(2027, 1, 13), date(2027, 1, 14)]
        self._eq(three)
        self.assertEqual(S.stale_days(self.px, self.vol, self.cal), dict.fromkeys(three, ("iii",)))
        self.assertNotIn(date(2027, 1, 11), S.stale_days(self.px, self.vol, self.cal))  # the level-setting day
        self.assertIsNone(_rv(self.px, self.cal, date(2027, 1, 11), set(), "XLE", self.vol))
        self.setUp()
        four = three + [date(2027, 1, 15)]
        self._eq(four)
        self.assertEqual(set(S.stale_days(self.px, self.vol, self.cal)), set(four))

    def test_clause_iii_run_across_week_boundary(self):
        run = [date(2027, 1, 14), date(2027, 1, 15), date(2027, 1, 19)]  # Thu, Fri, Tue (01-18 MLK holiday)
        self._eq(run)
        st = S.stale_days(self.px, self.vol, self.cal)
        self.assertEqual(st, dict.fromkeys(run, ("iii",)))
        self.assertIsNone(S.rv_week(self.px, self.cal, date(2027, 1, 11), set(), "XLE", st))
        self.assertIsNone(S.rv_week(self.px, self.cal, date(2027, 1, 18), set(), "XLE", st))
        self.assertIsNotNone(S.rv_week(self.px, self.cal, date(2027, 1, 4), set(), "XLE", st))

    def test_missing_bar_breaks_a_run(self):
        self._eq([date(2027, 1, 12), date(2027, 1, 13)])
        del self.px[date(2027, 1, 14)]
        self.px[date(2027, 1, 15)] = self.px[date(2027, 1, 13)]  # prior session missing: no comparison possible
        self.assertEqual(S.stale_days(self.px, self.vol, self.cal), {date(2027, 1, 14): ("ii",)})

    def test_multiple_clauses_recorded(self):
        three = [date(2027, 1, 12), date(2027, 1, 13), date(2027, 1, 14)]
        self._eq(three)
        self.vol[date(2027, 1, 13)] = None
        st = S.stale_days(self.px, self.vol, self.cal)
        self.assertEqual(st[date(2027, 1, 13)], ("i", "iii"))
        self.assertEqual(st[date(2027, 1, 12)], ("iii",))

    def test_threshold_constant(self):
        self.assertEqual(S.STALE_RUN_MIN, 3)

    def test_rv_week_requires_stale_argument(self):
        with self.assertRaises(TypeError):
            S.rv_week(self.px, self.cal, date(2027, 1, 11), set(), "XLE")  # no default: cannot be skipped silently

    def test_no_test_shim_and_no_not_implemented(self):
        src = (PKG / "score.py").read_text()
        self.assertNotIn("NotImplementedError", src)
        self.assertNotIn("is_stale_bar", src)
        self.assertNotIn("_no_stale_rule", Path(__file__).read_text().replace('"_no_stale_rule"', ""))
        tree = ast.parse(src)
        hits = [
            (fn.name)
            for fn in tree.body
            if isinstance(fn, ast.FunctionDef)
            for n in ast.walk(fn)
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "stale_days"
        ]
        self.assertEqual(hits, ["build_panel"])

    # ---- loader: volume ----
    def _d3(self, tag, vols):
        root = synth.new_root(tag)
        d3 = root / "d3"
        d3.mkdir()
        base = [("2026-11-02", 100.0, 7), ("2026-11-03", 100.0, vols[0]), ("2026-11-04", 101.0, vols[1])]
        for etf in C.SECTOR_ETF.values():
            synth.write_av_parquet(d3 / f"{etf}.parquet", etf, base)
        synth.seal(d3)
        return d3

    def test_real_loader_reads_volume_and_null_is_missing_not_stop(self):
        d3 = self._d3("vol", [None, 0])
        px, vol = S.load_d3(d3, synthetic=False)
        self.assertEqual(vol["XLK"], {date(2026, 11, 2): 7, date(2026, 11, 3): None, date(2026, 11, 4): 0})
        import pyarrow.parquet as pq

        self.assertEqual(str(pq.read_schema(d3 / "XLK.parquet").field("volume").type), "int64")
        cal = [date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)]
        self.assertEqual(S.stale_days(px["XLK"], vol["XLK"], cal), {date(2026, 11, 3): ("i",)})

    def test_missing_volume_column_stops(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        d3 = self._d3("novol", [1, 1])
        pq.write_table(pa.table({"date": [date(2026, 11, 2)], "adjusted_close": [1.0]}), d3 / "XLB.parquet")
        synth.seal(d3)
        with self.assertRaises(C.StudyStop) as cm:
            S.load_d3(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_D3_SCHEMA")

    def test_negative_volume_stops(self):
        d3 = self._d3("negvol", [-1, 1])
        with self.assertRaises(C.StudyStop) as cm:
            S.load_d3(d3, synthetic=False)
        self.assertEqual(cm.exception.code, "STOP_D3_SCHEMA")

    # ---- full pipeline: gate counting and logging ----
    def test_full_pipeline_gate_counting_and_log(self):
        """XLE edits; week index of 2027-03-08 is W=13 -> rows k=12..16 use it (5 rows); 03-15 week W=14."""
        base = run_score_err(synth.build_full("stbase", gamma=0.30, seed=11))[1]
        self.assertEqual(base["gates"]["valid_sector_weeks"], 550)
        self.assertEqual(base["stale_bars"]["n_stale_etf_days"], 0)
        cases = (
            (
                "run3",
                {"2027-03-09": ("eq", 1000), "2027-03-10": ("eq", 1000), "2027-03-11": ("eq", 1000)},
                5,
                [["XLE", "2027-03-09", "iii"], ["XLE", "2027-03-10", "iii"], ["XLE", "2027-03-11", "iii"]],
            ),
            ("run2", {"2027-03-09": ("eq", 1000), "2027-03-10": ("eq", 1000)}, 0, []),
            (
                "xweek",
                {"2027-03-11": ("eq", 5), "2027-03-12": ("eq", 5), "2027-03-15": ("eq", 5)},
                6,
                [["XLE", "2027-03-11", "iii"], ["XLE", "2027-03-12", "iii"], ["XLE", "2027-03-15", "iii"]],
            ),
            ("vol0", {"2027-03-10": ("eq", 0)}, 5, [["XLE", "2027-03-10", "i"]]),
            ("volnull", {"2027-03-10": ("eq", None)}, 5, [["XLE", "2027-03-10", "i"]]),
            ("volpos", {"2027-03-10": ("eq", 1)}, 0, []),
            ("missing", {"2027-03-10": ("drop",)}, 5, [["XLE", "2027-03-10", "ii"]]),
            ("end", {"2027-11-24": ("eq", 0)}, 1, [["XLE", "2027-11-24", "i"]]),
        )
        for tag, spec, n_rows, log in cases:
            for fmt in ("csv",) if tag != "volnull" else ("csv", "parquet"):
                fx = synth.build_full(
                    "st_" + tag + fmt, gamma=0.30, seed=11, d3_format=fmt, d3_edit=_eq_edit("XLE", spec)
                )
                rc, v, err = run_score_err(
                    fx, synthetic=(fmt == "csv"), today=None if fmt == "csv" else date(2027, 12, 3)
                )
                self.assertEqual(rc, 0, (tag, err))
                self.assertEqual(v["gates"]["valid_sector_weeks"], 550 - n_rows, tag)
                self.assertEqual(v["gates"]["per_sector_valid_weeks"]["Energy"], 50 - n_rows, tag)
                self.assertEqual(v["gates"]["per_sector_valid_weeks"]["Financials"], 50, tag)
                self.assertEqual(v["stale_bars"]["stale_etf_days"], log, tag)
                self.assertEqual(v["stale_bars"]["n_stale_etf_days"], len(log), tag)
                self.assertEqual(v["health_meta"]["stale_bars"], v["stale_bars"], tag)

    def test_many_stale_days_drive_gate_failure_inconclusive(self):
        """No fill-forward: stale days count against the gates (here gate b fails -> INCONCLUSIVE, no regression)."""
        spec = {}
        m = date(2026, 11, 16)
        while m <= date(2027, 11, 22):  # every Wednesday (none is an NYSE holiday in this span)
            spec[(m + timedelta(days=2)).isoformat()] = ("eq", 0)
            m += timedelta(days=7)
        etfs = ("XLE", "XLF", "XLK", "XLV", "XLU")

        def edit(etf, rows):
            if etf in etfs:
                return _eq_edit(etf, spec)(etf, rows)
            return rows

        fx = synth.build_full("st_gate", gamma=0.30, seed=11, d3_edit=edit)
        rc, v, err = run_score_err(fx)
        self.assertEqual(rc, 0, err)
        self.assertEqual(v["gates"]["valid_sector_weeks"], 550 - 5 * 50)
        self.assertEqual(v["gates"]["per_sector_valid_weeks"]["Energy"], 0)
        self.assertFalse(v["gates"]["gate_b"])
        self.assertFalse(v["gates"]["gate_c"])
        self.assertEqual(v["verdict"], "INCONCLUSIVE")
        self.assertIsNone(v["beta_D"])
        self.assertEqual(v["stale_bars"]["n_stale_etf_days"], 5 * len(spec))
        self.assertEqual(v["stale_bars"]["n_by_clause"], {"i": 5 * len(spec), "ii": 0, "iii": 0})


class TestDottedTickers(unittest.TestCase):
    """exact-match mapping is UNCHANGED (BRK-B vs BRK.B stays a mapping failure); near misses are COUNTED."""

    def _dotted_uni(self):
        root = synth.new_root("dot")
        d1, _ = synth.write_d1(root, 10)
        for fn in ("sp500_gics_constituents.csv", "ALIAS.tsv"):
            t = (d1 / fn).read_text().replace("S00N05", "BRK.B")
            (d1 / fn).write_text(t)
        synth.seal(d1)
        return C.load_d1(d1)

    def test_exact_match_unchanged_and_near_miss_counted(self):
        uni = self._dotted_uni()
        self.assertIn("BRK.B", uni.symbol_to_company)
        self.assertNotIn("BRK-B", uni.symbol_to_company)
        it = synth.item(
            "u",
            datetime(2027, 1, 5, 14, tzinfo=UTC),
            [("BRK.B", 0.9, 0.2), ("BRK-B", 0.9, 0.9), ("NOSUCH", 0.9, 0.1), ("S00N01", 0.9, 0.3)],
        )
        items, _ = C.build_items([_call([it], datetime(2027, 1, 6, tzinfo=UTC))], uni)
        e = items[("u", "20270105T140000")]
        self.assertEqual(sorted(x.company for x in e.entries), ["BRK.B", "S00N01"])  # BRK-B NOT mapped
        self.assertEqual(e.n_unmapped, 2)
        self.assertEqual(e.n_near_miss, 1)  # only BRK-B is a near miss

    def test_near_miss_reaches_health_and_score_meta(self):
        fx = synth.build_full("dotmeta", gamma=0.30, seed=11)
        # one extra unmapped-but-near-miss ticker: S01N01 written as 'S01N01' maps; 'S01n01'.upper() maps => near miss.
        uni = C.load_d1(fx["d1"])
        it = synth.item("u", datetime(2027, 1, 5, 14, tzinfo=UTC), [("s01n01", 0.9, 0.3)])
        items, _ = C.build_items([_call([it], datetime(2027, 1, 6, tzinfo=UTC))], uni)
        self.assertEqual(items[("u", "20270105T140000")].n_near_miss, 1)
        rep = H.health(fx["d1"], fx["d2"], fx["cal"], fx["cal_sha"])
        self.assertEqual(rep["items"]["ticker_mapping_near_misses"], 0)
        _rc, v, _ = run_score_err(fx)
        self.assertEqual(v["health_meta"]["ticker_mapping_near_misses"], 0)
        self.assertEqual(v["health_meta"]["ticker_mapping_failures"], rep["items"]["ticker_mapping_failures"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
