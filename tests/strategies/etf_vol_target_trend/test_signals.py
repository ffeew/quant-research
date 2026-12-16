"""H5b signal and plan tests on a synthetic panel (no real data)."""

from __future__ import annotations

import datetime as dt
import math
import random
from typing import Any

import pytest

from quant_research.strategies.etf_vol_target_trend import signals as sg


def _weekdays(start: dt.date, end: dt.date) -> list[dt.date]:
    out: list[dt.date] = []
    d = start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def synth_cols(seed: int = 7, volume: float = 1e9) -> dict[str, list[Any]]:
    rnd = random.Random(seed)
    days = _weekdays(dt.date(1999, 1, 4), sg.DATA_END)
    start = dict.fromkeys(sg.SYMS, dt.date(1999, 1, 4))
    start["XLRE"] = dt.date(2015, 10, 8)
    start["BIL"] = dt.date(2007, 5, 30)
    cols: dict[str, list[Any]] = {
        k: [] for k in ("symbol", "date", "open", "close", "adjusted_close", "volume", "flags")
    }
    for s in sg.SYMS:
        px = 50.0
        for day in days:
            if day < start[s]:
                continue
            sigma = 0.0001 if s == "BIL" else 0.01
            drift = 0.00002 if s == "BIL" else 0.0003
            px *= 1.0 + drift + sigma * rnd.gauss(0, 1)
            cols["symbol"].append(s)
            cols["date"].append(day)
            cols["open"].append(px * 0.999)
            cols["close"].append(px)
            cols["adjusted_close"].append(px)
            cols["volume"].append(volume)
            cols["flags"].append(None)
    return cols


@pytest.fixture(scope="module")
def panel() -> dict[str, Any]:
    return sg.build_panel(synth_cols())


def test_config_grid() -> None:
    cfgs = sg.configs()
    assert len(cfgs) == 11
    assert [c["id"] for c in cfgs if c["role"] == "PRIMARY"] == [sg.PRIMARY_ID]
    assert {c["id"] for c in cfgs} >= {"G_v12_t8", "G_v15_t10", "G_v18_t12", "P", "N1"}
    assert {c["id"]: c["kind"] for c in cfgs}["P"] == "sector_iv"


def test_holdout_and_embargo_dates_stop() -> None:
    with pytest.raises(sg.Blocked, match="HOLDOUT"):
        sg.guard_dates([sg.HOLDOUT0])
    with pytest.raises(sg.Blocked, match="EMBARGO"):
        sg.guard_dates([sg.DATA_END + dt.timedelta(days=1)])
    sg.guard_dates([sg.DATA_END])


def test_panel_rejects_off_calendar_and_duplicate_rows() -> None:
    cols = synth_cols()
    cols["symbol"].append("XLK")
    cols["date"].append(dt.date(2000, 1, 1))  # a Saturday: not an SPY session
    for k in ("open", "close", "adjusted_close", "volume", "flags"):
        cols[k].append(1.0)
    with pytest.raises(sg.Blocked, match="off-calendar"):
        sg.build_panel(cols)
    dup = synth_cols()
    for k in dup:
        dup[k].append(dup[k][0])
    with pytest.raises(sg.Blocked, match="duplicate"):
        sg.build_panel(dup)


def test_signal_calendar_matches_the_registered_window(panel: dict[str, Any]) -> None:
    _, sig = sg.signal_sessions(panel)
    assert panel["dates"][sig[0]] == sg.FIRST_SIGNAL
    assert panel["dates"][sig[-1]] == sg.LAST_SIGNAL
    assert len(sig) == sg.T_DEV


def test_weights_are_long_only_and_sum_to_one(panel: dict[str, Any]) -> None:
    fm = sg.full_months(panel)
    ends, sig = sg.signal_sessions(panel)
    for cf in sg.configs():
        for ie in sig[::17]:
            w, _ = sg.target_weights(panel, fm, ends, cf, ie)
            assert all(v >= 0 for v in w.values())
            assert math.isclose(sum(w.values()), 1.0, abs_tol=1e-9)
            risky = sum(v for k, v in w.items() if k not in ("CASH", sg.BIL))
            assert risky <= 1.0 + 1e-9
            if cf["kind"] == "sector_iv":
                assert all(v <= cf["cap"] + 1e-12 for k, v in w.items() if k in sg.SECT)


def test_sector_variant_enters_xlre_only_after_its_history(panel: dict[str, Any]) -> None:
    cf = next(c for c in sg.configs() if c["id"] == "P")
    agg = sg.plan_aggregates(panel, cf, sg.plan_config(panel, cf))
    first = dt.date.fromisoformat(agg["first_eligible"]["XLRE"])
    assert first >= dt.date(2016, 8, 31)
    assert first < dt.date(2016, 12, 31)


def test_plan_aggregates_are_consistent(panel: dict[str, Any]) -> None:
    fm = sg.full_months(panel)
    es = sg.signal_sessions(panel)
    for cf in sg.configs():
        plan = sg.plan_config(panel, cf, fm, es)
        agg = sg.plan_aggregates(panel, cf, plan)
        assert agg["n_signals"] == sg.T_DEV
        assert agg["T_months"] == sg.T_DEV
        assert 0 < agg["n_fills_with_trade"] <= agg["n_signals"]
        assert agg["one_way_turnover_per_yr"] >= 0
        assert agg["drag_1x"] >= 0
        assert plan["fills"][0]["initial"] is True
        assert all(not f["initial"] for f in plan["fills"][1:])


def test_adv_cap_hits_depend_on_volume() -> None:
    cf = next(c for c in sg.configs() if c["id"] == sg.PRIMARY_ID)
    rich = sg.build_panel(synth_cols(volume=1e12))
    thin = sg.build_panel(synth_cols(volume=1e3))
    a_rich = sg.plan_aggregates(rich, cf, sg.plan_config(rich, cf))
    a_thin = sg.plan_aggregates(thin, cf, sg.plan_config(thin, cf))
    assert a_rich["adv_cap_hits"] == 0
    assert a_thin["adv_cap_hits"] > 0
    assert a_rich["n_fills_with_trade"] == a_thin["n_fills_with_trade"]
