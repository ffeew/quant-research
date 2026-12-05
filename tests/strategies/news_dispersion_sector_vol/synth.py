"""Synthetic fixture generator for news-dispersion tests. Generates EVERYTHING in code; reads no real data.
Writes under common.SYNTHETIC_ROOT (scratch) with the SYNTHETIC_FIXTURE_MARKER marker,
in the exact schemas the pinned writer code emits (D1 csv/tsv, D2 roots, D3 columns as CSV)."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import random
import tempfile
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from quant_research.strategies.news_dispersion_sector_vol import common as C

# TEST-ONLY fixture-root override (lives in test code, not in the scored package): lets the test run be
# pointed at another scratch dir. The package itself has no such knob.
_ov = os.environ.get("NEWS_DISPERSION_TEST_FIXTURE_ROOT")
if _ov:
    C.SYNTHETIC_ROOT = Path(_ov)

UTC = UTC
HOLIDAYS = {
    date(2026, 11, 26),
    date(2026, 12, 25),
    date(2027, 1, 1),
    date(2027, 1, 18),
    date(2027, 2, 15),
    date(2027, 3, 26),
    date(2027, 5, 31),
    date(2027, 6, 18),
    date(2027, 7, 5),
    date(2027, 9, 6),
    date(2027, 11, 25),
}


def new_root(tag: str) -> Path:
    C.SYNTHETIC_ROOT.mkdir(parents=True, exist_ok=True)
    p = Path(tempfile.mkdtemp(prefix=f"{tag}_", dir=C.SYNTHETIC_ROOT))
    (p / C.SYNTHETIC_MARKER).write_text("synthetic\n")
    return p


def seal(root: Path) -> None:
    names = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and p.name != "SHA256SUMS")
    lines = [f"{hashlib.sha256((root / n).read_bytes()).hexdigest()}  {n}" for n in names]
    (root / "SHA256SUMS").write_text("\n".join(lines) + "\n")


def calendar_dates(start=date(2026, 11, 2), end=date(2027, 11, 26)) -> list[date]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5 and d not in HOLIDAYS:
            out.append(d)
        d += timedelta(days=1)
    return out


def write_calendar(root: Path, dates=None) -> Path:
    p = root / "XNYS_SESSIONS.txt"
    p.write_text("".join(f"{d.isoformat()}\n" for d in (dates or calendar_dates())))
    return p


def write_d1(root: Path, n_per_sector: dict[Any, Any] | int = 10) -> tuple[Path, dict[Any, Any]]:
    d1 = root / "d1"
    d1.mkdir()
    rows, alias, sym_sector = [], [], {}
    cik = 1000
    for si, sec in enumerate(C.SECTORS):
        n = n_per_sector if isinstance(n_per_sector, int) else n_per_sector.get(sec, 10)
        for j in range(n):
            cik += 1
            if si == 0 and j == 0:  # one multi-class issuer: GOOG/GOOGL style
                syms = ["ZZB", "ZZBA"]
            else:
                syms = [f"S{si:02d}N{j:02d}"]
            for s in syms:
                rows.append(
                    {"symbol": s, "security": f"Co {s}", "gics_sector": sec, "gics_sub_industry": "x", "cik": str(cik)}
                )
                sym_sector[s] = sec
            alias.append(
                {
                    "cik": str(cik),
                    "primary_symbol": min(syms, key=lambda x: (len(x), x)),
                    "all_symbols": ",".join(sorted(syms)),
                    "n_classes": str(len(syms)),
                }
            )
    with open(d1 / "sp500_gics_constituents.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["symbol", "security", "gics_sector", "gics_sub_industry", "cik"])
        w.writeheader()
        w.writerows(rows)
    with open(d1 / "ALIAS.tsv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["cik", "primary_symbol", "all_symbols", "n_classes"], delimiter="\t")
        w.writeheader()
        w.writerows(alias)
    seal(d1)
    return d1, sym_sector


def write_delistings(root: Path, rows=(), name: str = "DELISTINGS.tsv", header="primary_symbol\tlast_session") -> Path:
    """Sealed-delistings fixture. Empty file format = the header line only (rows = [])."""
    p = root / name
    p.write_text(header + "\n" + "".join(f"{sym}\t{d}\n" for sym, d in rows))
    return p


def write_verified(root: Path, rows=(), name: str = "VERIFIED_MOVES.json") -> Path:
    """Verified-moves fixture. Empty file format = the JSON text []."""
    p = root / name
    p.write_text(json.dumps([list(r) for r in rows]))
    return p


S8A_SHA = hashlib.sha256(b"synthetic governing addendum addendum").hexdigest()


def tp(dt_utc: datetime) -> str:
    return dt_utc.astimezone(UTC).strftime("%Y%m%dT%H%M%S")


def item(url, t_utc, tags):
    return {
        "url": url,
        "time_published": tp(t_utc),
        "title": "t",
        "ticker_sentiment": [
            {
                "ticker": tk,
                "relevance_score": f"{r:.6f}",
                "ticker_sentiment_score": f"{s:.6f}",
                "ticker_sentiment_label": "Neutral",
            }
            for tk, r, s in tags
        ],
    }


def write_d2_root(parent: Path, name: str, calls: list[dict[Any, Any]], status="PASS", resolution="UTC") -> Path:
    """calls: dicts with time_from/time_to (YYYYMMDDTHHMM), pull_ts (aware dt), feed (list), http_status."""
    r = parent / name
    (r / "raw").mkdir(parents=True)
    recs = []
    for i, c in enumerate(calls, 1):
        fn = f"raw_{c['time_from']}_{c['time_to']}_d0_{i:04d}.json"
        payload = c.get("payload", {"items": str(len(c["feed"])), "feed": c["feed"]})
        w = {
            "pull_ts_utc": c["pull_ts"].astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "time_from": c["time_from"],
            "time_to": c["time_to"],
            "depth": 0,
            "redacted_query": "q",
            "http_status": c.get("http_status", 200),
            "item_count": len(c["feed"]),
            "payload": payload,
        }
        (r / "raw" / fn).write_text(json.dumps(w, sort_keys=True))
        recs.append(
            {
                "time_from": c["time_from"],
                "time_to": c["time_to"],
                "item_count": len(c["feed"]),
                "cap_hit": len(c["feed"]) >= 1000,
                "split": False,
                "raw_filename": f"raw/{fn}",
            }
        )
    (r / "RECEIPT.json").write_text(json.dumps({"status": status, "q2_resolution": resolution}))
    (r / "COUNTS.json").write_text(json.dumps({"calls": recs}))
    (r / "MANIFEST").write_text("synthetic\n")
    seal(r)
    return r


def day_calls(
    items_by_day: dict[Any, Any], days: list[date], skip=frozenset(), late=frozenset()
) -> list[dict[Any, Any]]:
    out = []
    for d in days:
        if d in skip:
            continue
        a = datetime.combine(d, time(0), tzinfo=UTC)
        pull = a + timedelta(days=1, hours=1) + (timedelta(days=30) if d in late else timedelta(0))
        out.append(
            {
                "time_from": a.strftime("%Y%m%dT%H%M"),
                "time_to": (a + timedelta(days=1)).strftime("%Y%m%dT%H%M"),
                "pull_ts": pull,
                "feed": items_by_day.get(d, []),
            }
        )
    return out


AV_COLUMNS = [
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
]  # av_sector_etf_bars.py FIELD_MAP order (+ date, symbol)


def av_parquet_schema():
    import pyarrow as pa

    f = pa.float64()
    return pa.schema(
        [
            ("date", pa.date32()),
            ("symbol", pa.string()),
            ("open", f),
            ("high", f),
            ("low", f),
            ("close", f),
            ("adjusted_close", f),
            ("volume", pa.int64()),
            ("dividend_amount", f),
            ("split_coefficient", f),
        ]
    )


def write_av_parquet(path: Path, etf: str, rows) -> None:
    """rows: iterable of (iso_date, adjusted_close) or (iso_date, adjusted_close, volume|None). Writes the
    av_sector_etf_bars.py D3 schema with pyarrow (volume int64; None -> null; default volume 1000)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = [r if len(r) == 3 else (r[0], r[1], 1000) for r in rows]
    cols = {
        "date": [date.fromisoformat(d) for d, _, _v in rows],
        "symbol": [etf] * len(rows),
        "open": [p for _, p, _v in rows],
        "high": [p for _, p, _v in rows],
        "low": [p for _, p, _v in rows],
        "close": [p for _, p, _v in rows],
        "adjusted_close": [p for _, p, _v in rows],
        "volume": [v for _, _p, v in rows],
        "dividend_amount": [0.0] * len(rows),
        "split_coefficient": [1.0] * len(rows),
    }
    pq.write_table(pa.table(cols, schema=av_parquet_schema()), path)


def build_full(
    tag: str,
    gamma: float,
    seed: int,
    n_per_sector=10,
    skip_days=frozenset(),
    buffer_items=True,
    d3_format="csv",
    d3_edit=None,
) -> dict[Any, Any]:
    """Full synthetic study: news drives D(s,w); ln RV(s,w+1) loads gamma on standardized latent D.
    d3_edit(etf, rows) -> rows, rows = [(iso, etf, adjusted_close, volume|None)], applied after generation (stale tests)."""
    rng = random.Random(seed)
    root = new_root(tag)
    cal = calendar_dates()
    calp = write_calendar(root, cal)
    d1, sym_sector = write_d1(root, n_per_sector)
    mondays = C.signal_mondays()
    latent = {(s, m): rng.gauss(0, 1) for s in C.SECTORS for m in mondays}
    # --- news ---
    items_by_day: dict[Any, Any] = {}
    by_sector: dict[Any, Any] = {}
    for s_, sec in sym_sector.items():
        by_sector.setdefault(sec, []).append(s_)
    uid = 0
    for m in mondays:
        for sec in C.SECTORS:
            syms = sorted(by_sector[sec])
            disp = 0.15 * math.exp(0.5 * latent[(sec, m)])
            mean = rng.uniform(-0.1, 0.1)
            for j, sym in enumerate(syms):
                if sym == "ZZBA":
                    continue
                sc = max(-1.0, min(1.0, mean + disp * rng.gauss(0, 1)))
                for k in range(2):
                    day = m + timedelta(days=(j + k) % 5)
                    t = datetime.combine(day, time(14, 0), tzinfo=UTC) + timedelta(minutes=j)
                    uid += 1
                    # issuer ZZB: second item tagged with the other class (pooling)
                    tick = "ZZBA" if (sym == "ZZB" and k == 1) else sym
                    items_by_day.setdefault(day, []).append(item(f"https://ex.test/{uid}", t, [(tick, 0.8, sc)]))
            if buffer_items:
                fri = m + timedelta(days=4)
                t = datetime.combine(fri, time(12, 30), tzinfo=C.ET).astimezone(UTC)
                uid += 1
                items_by_day.setdefault(fri, []).append(item(f"https://ex.test/b{uid}", t, [(syms[1], 0.9, 0.9)]))
    days = []
    d = date(2026, 12, 4)
    while d <= date(2027, 11, 20):
        days.append(d)
        d += timedelta(days=1)
    for dd in days:  # filler: one unmapped-ticker item per day at 13:00Z (never in a buffer band)
        uid += 1
        items_by_day.setdefault(dd, []).append(
            item(f"https://ex.test/f{uid}", datetime.combine(dd, time(13, 0), tzinfo=UTC), [("NOTINUNI", 0.9, 0.0)])
        )
    d2p = root / "d2"
    d2p.mkdir()
    calls = day_calls(items_by_day, days, skip=skip_days)
    for i in range(0, len(calls), 7):
        write_d2_root(d2p, f"pull_{i:04d}", calls[i : i + 7])
    # --- bars ---
    d3 = root / "d3"
    d3.mkdir()
    mon0 = date(2026, 11, 2)
    all_mondays = [mon0 + timedelta(days=7 * k) for k in range(57)]
    for sec, etf in C.SECTOR_ETF.items():
        mu = math.log(0.15 + 0.1 * rng.random())
        lsig = {}
        prev = mu
        for wm in all_mondays:
            dprev = latent.get((sec, wm - timedelta(days=7)))
            shock = gamma * dprev if dprev is not None else 0.0
            cur = mu + 0.4 * (prev - mu) + shock + 0.15 * rng.gauss(0, 1)
            lsig[wm] = cur
            prev = cur
        px, rows = 100.0, []
        for dd in cal:
            wm = dd - timedelta(days=dd.weekday())
            px *= math.exp(math.exp(lsig[wm]) / math.sqrt(252) * rng.gauss(0, 1))
            rows.append((dd.isoformat(), etf, px, 1000))
        if d3_edit is not None:
            rows = d3_edit(etf, rows)
        if d3_format == "parquet":
            write_av_parquet(d3 / f"{etf}.parquet", etf, [(d_, p_, v_) for d_, _e, p_, v_ in rows])
        else:
            with open(d3 / f"{etf}.csv", "w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["date", "symbol", "adjusted_close", "volume"])
                w.writerows([(d_, e_, repr(p_), "" if v_ is None else v_) for d_, e_, p_, v_ in rows])
    seal(d3)
    dl = write_delistings(root)
    vm = write_verified(root)
    return {
        "root": root,
        "d1": d1,
        "d2": d2p,
        "d3": d3,
        "cal": calp,
        "cal_sha": C.sha256_file(calp),
        "delist": dl,
        "delist_sha": C.sha256_file(dl),
        "verified": vm,
        "verified_sha": C.sha256_file(vm),
        "addendum_sha": S8A_SHA,
    }
