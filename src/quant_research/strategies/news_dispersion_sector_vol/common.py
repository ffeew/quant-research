"""News-dispersion sector-volatility study (NEWS-DISP-SECVOL v1.1): shared loading and rule code.

Pure input handling: study calendar, D1 universe/alias pooling, D2 pull roots,
dedup, pull timing, A2.2/A2.3 buffer, relevance filter, per-tag attribution,
coverage (fail-closed). It deliberately has NO numeric/statistics imports and
computes no dispersion, mean sentiment, RV, regression or correlation.
Used by health.py (counts only) and by the scoring module (statistic).

Spec: research/news_dispersion_sector_vol/FINDINGS.md (design summary of the pre-registration, v1.1 plus
      its erratum and addendum).
Input schemas (from the data writers, not their outputs):
  D1 sp500_gics_freeze.py (quant_research.data.pipelines.sp500_gics_freeze): sp500_gics_constituents.csv
      (symbol,security,gics_sector,gics_sub_industry,cik); ALIAS.tsv (cik,primary_symbol,all_symbols,n_classes)
  D2 forward daily news pull: one root per daily run with RECEIPT.json
      (status, q2_resolution, ...) and raw/raw_*.json wrappers {pull_ts_utc,time_from,time_to,depth,
      http_status,item_count,payload:{feed:[{url,time_published,ticker_sentiment:[{ticker,
      relevance_score,ticker_sentiment_score,...}]}]}}; COUNTS.json calls[] with cap_hit/split.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from importlib import metadata as _metadata
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = UTC

# ---- fixed study constants (v1.1 s4/s6, addendum A2) ----
FIRST_SIGNAL_MONDAY = date(2026, 12, 7)
N_SIGNAL_WEEKS = 50
CUTOFF_TIME = time(16, 0)
BUFFER = timedelta(hours=5)  # addendum A2.2: [C-5h, C+5h) excluded
START_CUTOFF_ET = datetime(2026, 12, 4, 16, 0, tzinfo=ET)  # A2.3
LATE_TAIL = timedelta(hours=24)  # v1.1 s7: first retrieved before cutoff + 24h
RELEVANCE_MIN = 0.5
MIN_ENTRIES_PER_NAME = 2
MIN_NAMES_PER_SECTOR_WEEK = 8
SCORING_DATE_ET = date(2027, 12, 3)
SECTOR_ETF = {
    "Information Technology": "XLK",
    "Financials": "XLF",
    "Health Care": "XLV",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Energy": "XLE",
    "Industrials": "XLI",
    "Materials": "XLB",
    "Utilities": "XLU",
    "Real Estate": "XLRE",
    "Communication Services": "XLC",
}
SECTORS = tuple(SECTOR_ETF)
TP_RE = re.compile(r"^([0-9]{8})T([0-9]{6})$")
REQ_RE = re.compile(r"^[0-9]{8}T[0-9]{4}$")


# ---- runtime libraries recorded in the result (versions come from uv.lock) ----
RECORDED_LIBS = ("numpy", "scipy", "pandas", "pyarrow")


class StudyStop(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _installed_versions() -> dict[str, str]:
    """Versions of the running interpreter and of the recorded libraries (metadata only: no numeric import here)."""
    out = {"python": ".".join(str(x) for x in sys.version_info[:3])}
    for name in RECORDED_LIBS:
        try:
            out[name] = _metadata.version(name)
        except _metadata.PackageNotFoundError:
            out[name] = "ABSENT"
    return out


def check_env() -> dict[str, str]:
    """STOP_ENV if any recorded library is not installed. Returns the versions, which the scorer records."""
    got = _installed_versions()
    absent = sorted(k for k, v in got.items() if v == "ABSENT")
    if absent:
        raise StudyStop("STOP_ENV", "missing libraries: " + ", ".join(absent))
    return got


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sums(root: Path) -> None:
    """Fail closed unless root/SHA256SUMS exists and every listed file matches."""
    sums = root / "SHA256SUMS"
    if not sums.is_file():
        raise StudyStop("STOP_NO_SUMS", str(root))
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, name = line.split("  ", 1)
        if sha256_file(root / name) != digest:
            raise StudyStop("STOP_SUMS_MISMATCH", f"{root}/{name}")


# ---- weeks and cutoffs ----
def signal_mondays() -> list[date]:
    return [FIRST_SIGNAL_MONDAY + timedelta(days=7 * k) for k in range(N_SIGNAL_WEEKS)]


def cutoff_for_monday(monday: date) -> datetime:
    """Week w cutoff C_w = Friday(w) 16:00 ET (wall clock, DST-aware)."""
    return datetime.combine(monday + timedelta(days=4), CUTOFF_TIME, tzinfo=ET)


def _wall(dt_et: datetime, delta: timedelta) -> datetime:
    # ET wall-clock arithmetic (addendum A2.2: band edges are ET wall-clock times)
    naive = dt_et.replace(tzinfo=None) + delta
    return naive.replace(tzinfo=ET)


def week_window(monday: date) -> tuple[datetime, datetime]:
    """Effective (post-buffer) window [Fri(w-1) 21:00 ET, Fri(w) 11:00 ET)."""
    c_prev = cutoff_for_monday(monday - timedelta(days=7))
    c = cutoff_for_monday(monday)
    return _wall(c_prev, BUFFER), _wall(c, -BUFFER)


def raw_window(monday: date) -> tuple[datetime, datetime]:
    """v1.1 s4 window [Fri(w-1) 16:00, Fri(w) 16:00) ET (coverage is judged on this)."""
    return cutoff_for_monday(monday - timedelta(days=7)), cutoff_for_monday(monday)


def parse_time_published(value: str) -> datetime:
    """addendum A2.1: YYYYMMDDTHHMMSS, no zone, read as UTC, converted to ET."""
    m = TP_RE.match(str(value or "").strip())
    if not m:
        raise StudyStop("BAD_TIME_PUBLISHED", repr(value)[:40])
    naive = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    return naive.replace(tzinfo=UTC).astimezone(ET)


def in_buffer_band(t_et: datetime) -> bool:
    """True if t lies in [Fri 11:00, Fri 21:00) ET of any Friday (A2.2) incl. 2026-12-04 (A2.3)."""
    if t_et.weekday() != 4:
        return False
    wall = t_et.astimezone(ET).time()
    return time(11, 0) <= wall < time(21, 0)


def assign_week(t_et: datetime) -> date | None:
    """Return the signal Monday whose effective window contains t, else None.

    None for: buffer-band items, items before 2026-12-04 21:00 ET (A2.3/C-PRE),
    items at/after the last effective window end.
    """
    if in_buffer_band(t_et):
        return None
    for monday in signal_mondays():
        lo, hi = week_window(monday)
        if lo <= t_et < hi:
            return monday
    return None


def week_of_raw_window(t_et: datetime) -> date | None:
    for monday in signal_mondays():
        lo, hi = raw_window(monday)
        if lo <= t_et < hi:
            return monday
    return None


# ---- D1 ----
DELIST_HEADER = ["primary_symbol", "last_session"]
VERIFIED_FORMAT_NOTE = "JSON list of [ETF, ISO date] pairs; the EMPTY file is the JSON text []"


def canon_ticker(sym: str) -> str:
    """Punctuation-insensitive form used ONLY to count near-miss mapping failures (BRK.B vs BRK-B); never to map."""
    return str(sym).strip().upper().replace(".", "-")


@dataclass
class Universe:
    symbol_to_company: dict[str, str]
    company_sector: dict[str, str]
    last_session: dict[str, date] = field(default_factory=dict)
    canon_to_companies: dict[str, set[Any]] = field(default_factory=dict)


def load_delistings(path: Path, known_primaries: Any) -> dict[str, date]:
    """v1.1 s2 (L38-40): TSV, tab-separated, UTF-8, header EXACTLY 'primary_symbol<TAB>last_session', then one row per
    name whose last session (last session with a primary-listing close) is declared (ISO YYYY-MM-DD).
    EMPTY file = the header line ONLY ("no delistings declared"); a 0-byte file, a missing/changed header, a row
    that is not 2 fields, a bad date, an unknown primary symbol or a repeated symbol each STOP."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise StudyStop("STOP_DELIST_SCHEMA", "unreadable") from None
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    if not lines or lines[0].rstrip("\r").split("\t") != DELIST_HEADER:
        raise StudyStop("STOP_DELIST_SCHEMA", "header must be exactly primary_symbol<TAB>last_session")
    last: dict[str, date] = {}
    for ln in lines[1:]:
        parts = ln.rstrip("\r").split("\t")
        if len(parts) != 2 or not parts[0]:
            raise StudyStop("STOP_DELIST_SCHEMA", "row is not 2 tab-separated fields")
        sym, d = parts
        if sym not in known_primaries:
            raise StudyStop("STOP_DELIST_UNKNOWN", sym)
        if sym in last:
            raise StudyStop("STOP_DELIST_SCHEMA", f"repeated symbol {sym}")
        try:
            last[sym] = date.fromisoformat(d)
        except ValueError:
            raise StudyStop("STOP_DELIST_SCHEMA", f"bad date for {sym}") from None
    return last


def load_verified_moves(path: Path, etfs: Any) -> dict[str, set[Any]]:
    """v1.1 s7: documented (verified) |r| > 25% moves. JSON list of [ETF, ISO date] pairs.
    EMPTY file = the JSON text [] (no verified moves). Anything else malformed STOPs (STOP_VERIFIED_SCHEMA)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise StudyStop("STOP_VERIFIED_SCHEMA", "unreadable or not JSON") from None
    if not isinstance(data, list):
        raise StudyStop("STOP_VERIFIED_SCHEMA", "top level must be a JSON list")
    out: dict[str, set[Any]] = {}
    for rec in data:
        if not (isinstance(rec, list) and len(rec) == 2 and all(isinstance(x, str) for x in rec)):
            raise StudyStop("STOP_VERIFIED_SCHEMA", "each entry must be [ETF, ISO date]")
        etf, d = rec
        if etf not in etfs:
            raise StudyStop("STOP_VERIFIED_SCHEMA", f"unknown ETF {etf!r}")
        try:
            out.setdefault(etf, set()).add(date.fromisoformat(d))
        except ValueError:
            raise StudyStop("STOP_VERIFIED_SCHEMA", f"bad date {d!r}") from None
    return out


def load_d1(root: Path, delistings: Path | None = None) -> Universe:
    cons = root / "sp500_gics_constituents.csv"
    alias = root / "ALIAS.tsv"
    if not cons.is_file() or not alias.is_file():
        raise StudyStop("STOP_D1_MISSING", str(root))
    sym_sector: dict[str, str] = {}
    sym_cik: dict[str, str] = {}
    with open(cons, encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh)
        if rd.fieldnames != ["symbol", "security", "gics_sector", "gics_sub_industry", "cik"]:
            raise StudyStop("STOP_D1_SCHEMA", str(rd.fieldnames))
        for row in rd:
            if row["gics_sector"] not in SECTOR_ETF:
                raise StudyStop("STOP_D1_SECTOR", row["gics_sector"])
            sym_sector[row["symbol"]] = row["gics_sector"]
            sym_cik[row["symbol"]] = row["cik"]
    s2c: dict[str, str] = {}
    csec: dict[str, str] = {}
    with open(alias, encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh, delimiter="\t")
        if rd.fieldnames != ["cik", "primary_symbol", "all_symbols", "n_classes"]:
            raise StudyStop("STOP_ALIAS_SCHEMA", str(rd.fieldnames))
        for row in rd:
            prim = row["primary_symbol"]
            syms = row["all_symbols"].split(",")
            if prim not in syms or int(row["n_classes"]) != len(syms):
                raise StudyStop("STOP_ALIAS_ROW", prim)
            secs = {sym_sector.get(s) for s in syms}
            if len(secs) != 1 or None in secs:
                raise StudyStop("STOP_ALIAS_SECTOR", prim)
            for s in syms:
                if s in s2c or sym_cik.get(s) != row["cik"]:
                    raise StudyStop("STOP_ALIAS_CONFLICT", s)
                s2c[s] = prim
            sector = secs.pop()
            if sector is None:
                raise StudyStop("STOP_ALIAS_SECTOR", prim)
            csec[prim] = sector
    if set(s2c) != set(sym_sector):
        raise StudyStop("STOP_ALIAS_COVERAGE", "constituents and ALIAS.tsv symbol sets differ")
    last: dict[str, date] = {}
    if delistings is not None:
        last = load_delistings(Path(delistings), csec)
    canon: dict[str, set[Any]] = {}
    for sym, comp in s2c.items():
        canon.setdefault(canon_ticker(sym), set()).add(comp)
    return Universe(s2c, csec, last, canon)


# ---- D2 ----
@dataclass
class Call:
    root: str
    t_from: datetime
    t_to: datetime
    pull_ts: datetime
    ok: bool  # parsed, http 200, no vendor error, not capped
    cap_hit: bool
    item_count: int
    items: list[Any]


def _req_time(spec: str, resolution: str) -> datetime:
    if not REQ_RE.match(spec or ""):
        raise ValueError("bad request time")
    naive = datetime.strptime(spec, "%Y%m%dT%H%M")
    return naive.replace(tzinfo=UTC if resolution == "UTC" else ET).astimezone(ET)


def load_d2_root(root: Path, limit: int = 1000) -> tuple[list[Call], dict[Any, Any]]:
    """Load one daily pull root. Returns calls (failed calls marked ok=False) and a root record.

    Fail-closed: a root whose RECEIPT status != PASS, or with no SUMS / a SUMS mismatch,
    contributes NO coverage (its calls are returned with ok=False).
    """
    rec_info = {"root": str(root), "status": None, "usable": False, "reason": ""}
    try:
        verify_sums(root)
        receipt = json.loads((root / "RECEIPT.json").read_text(encoding="utf-8"))
        rec_info["status"] = receipt.get("status")
        resolution = receipt.get("q2_resolution")
        if receipt.get("status") != "PASS":
            rec_info["reason"] = "receipt status not PASS"
            return [], rec_info
        if resolution not in ("UTC", "ET"):
            rec_info["reason"] = "q2_resolution missing"
            return [], rec_info
    except (StudyStop, OSError, ValueError) as exc:
        rec_info["reason"] = f"root unreadable/unsealed: {type(exc).__name__}"
        return [], rec_info
    calls: list[Call] = []
    raw_dir = root / "raw"
    for p in sorted(raw_dir.glob("raw_*.json")) if raw_dir.is_dir() else []:
        try:
            w = json.loads(p.read_text(encoding="utf-8"))
            t_from = _req_time(w["time_from"], resolution)
            t_to = _req_time(w["time_to"], resolution)
            pull_ts = datetime.strptime(w["pull_ts_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            payload = w["payload"]
            bad = (
                int(w.get("http_status", 0)) != 200
                or not isinstance(payload, dict)
                or any(k in payload for k in ("Error Message", "Information", "Note"))
                or not isinstance(payload.get("feed"), list)
            )
            items = payload.get("feed") if not bad else []
            n = len(items)
            cap = n >= limit
            calls.append(Call(str(root), t_from, t_to, pull_ts, (not bad) and (not cap), cap, n, items))
        except (KeyError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
            continue  # malformed call file: contributes nothing (fail-closed)
    rec_info["usable"] = True
    return calls, rec_info


@dataclass
class Entry:
    company: str
    sector: str
    relevance: float
    score: float


@dataclass
class Item:
    url: str
    time_published: str
    t_et: datetime
    first_pull: datetime
    entries: list[Any]  # kept Entry objects (after filters)
    n_unmapped: int
    n_low_rel: int
    n_near_miss: int = 0  # unmapped tickers that WOULD map after '.'<->'-' normalisation (counted, never mapped)


def build_items(calls: list[Call], uni: Universe) -> tuple[dict[Any, Any], dict[Any, Any]]:
    """Dedup on (url, time_published) keeping the earliest pull_ts version (frozen).

    Returns items by key and counters. Within one item, repeated tags for the same
    company (same ticker or another share class) keep the FIRST occurrence; the
    relevance >= 0.5 filter is then applied to that kept entry.
    """
    first: dict[tuple[str, str], tuple[datetime, dict[Any, Any]]] = {}
    ctr = {"n_raw_items": 0, "n_bad_items": 0, "n_dup_items": 0}
    for c in calls:
        if not c.ok:
            continue
        for it in c.items:
            ctr["n_raw_items"] += 1
            if not isinstance(it, dict) or "url" not in it or "time_published" not in it:
                ctr["n_bad_items"] += 1
                continue
            key = (str(it["url"]), str(it["time_published"]))
            if key in first:
                ctr["n_dup_items"] += 1
                if c.pull_ts < first[key][0]:
                    first[key] = (c.pull_ts, it)
            else:
                first[key] = (c.pull_ts, it)
    items: dict[Any, Any] = {}
    for key, (pts, it) in first.items():
        try:
            t_et = parse_time_published(key[1])
        except StudyStop:
            ctr["n_bad_items"] += 1
            continue
        seen: set[str] = set()
        kept: list[Entry] = []
        n_unmapped = n_low = n_near = 0
        for ts in it.get("ticker_sentiment") or []:
            try:
                tick = str(ts["ticker"])
                company = uni.symbol_to_company.get(tick)
                if company is None:
                    n_unmapped += 1
                    if canon_ticker(tick) in uni.canon_to_companies:
                        n_near += 1
                    continue
                if company in seen:
                    continue
                seen.add(company)
                rel = float(ts["relevance_score"])
                sc = float(ts["ticker_sentiment_score"])
            except (KeyError, TypeError, ValueError):
                n_unmapped += 1
                continue
            if not (rel >= RELEVANCE_MIN) or sc != sc:
                n_low += 1
                continue
            last = uni.last_session.get(company)
            if last is not None and t_et.date() > last:
                continue  # s2: news after the name's last session ignored
            kept.append(Entry(company, uni.company_sector[company], rel, sc))
        items[key] = Item(key[0], key[1], t_et, pts, kept, n_unmapped, n_low, n_near)
    return items, ctr


def attribute(items: dict[Any, Any]) -> tuple[dict[Any, Any], dict[Any, Any]]:
    """Assign kept entries to (sector, monday, company) lists.

    Rules: A2.2 buffer, A2.3 start, late-pull exclusion (first pull must be before
    C_w + 24h). Returns entries[(sector, monday)][company] -> list[Entry] and counts.
    """
    out: dict[Any, Any] = {}
    cnt: dict[str, Any] = {"buffer_dropped": {}, "late_dropped": {}, "out_of_window": 0}
    for it in items.values():
        if in_buffer_band(it.t_et):
            wk = week_of_raw_window(it.t_et) or week_of_raw_window(it.t_et + timedelta(hours=6))
            cnt["buffer_dropped"][wk] = cnt["buffer_dropped"].get(wk, 0) + 1
            continue
        monday = assign_week(it.t_et)
        if monday is None:
            cnt["out_of_window"] += 1
            continue
        if it.first_pull >= cutoff_for_monday(monday) + LATE_TAIL:
            cnt["late_dropped"][monday] = cnt["late_dropped"].get(monday, 0) + 1
            continue
        for e in it.entries:
            out.setdefault((e.sector, monday), {}).setdefault(e.company, []).append(e)
    return out, cnt


def empty_in_market_hours(c: Call, sessions: set[date]) -> bool:
    """v1.1 s7 'empty feed during market days' counts as a failed pull. Operationalised (declared):
    an OK call with 0 items whose window overlaps 09:30-16:00 ET of an NYSE session day."""
    if c.item_count != 0:
        return False
    d = c.t_from.astimezone(ET).date()
    while d <= c.t_to.astimezone(ET).date():
        if d in sessions:
            o = datetime.combine(d, time(9, 30), tzinfo=ET)
            e = datetime.combine(d, time(16, 0), tzinfo=ET)
            if c.t_from < e and c.t_to > o:
                return True
        d += timedelta(days=1)
    return False


def week_coverage(calls: list[Call], sessions: set[date]) -> tuple[dict[Any, Any], dict[Any, Any]]:
    """Fail-closed coverage (v1.1 s7). For each signal week: every instant of the raw window
    [Fri(w-1) 16:00, Fri(w) 16:00) ET (i.e. every calendar day in it) must be covered by
    OK, non-capped calls with pull_ts < C_w + 24h that are not empty during market hours
    (see empty_in_market_hours).
    Returns week_valid[monday] -> bool and per-day records keyed by ET date.
    """
    week_valid: dict[Any, Any] = {}
    day_rec: dict[Any, Any] = {}
    for monday in signal_mondays():
        lo, hi = raw_window(monday)
        deadline = cutoff_for_monday(monday) + LATE_TAIL
        good = sorted(
            [
                (c.t_from, c.t_to, c)
                for c in calls
                if c.ok and c.pull_ts < deadline and not empty_in_market_hours(c, sessions)
            ],
            key=lambda x: x[0],
        )
        # interval union coverage of [lo, hi)
        cur = lo
        for a, b, _ in good:
            if b <= cur:
                continue
            if a > cur:
                break
            cur = b
            if cur >= hi:
                break
        covered = cur >= hi
        ok = covered
        d = lo.date()
        while d <= (hi - timedelta(seconds=1)).date():
            d_lo = max(lo, datetime.combine(d, time(0), tzinfo=ET))
            d_hi = min(hi, datetime.combine(d + timedelta(days=1), time(0), tzinfo=ET))
            n_items = sum(c.item_count for a, b, c in good if a < d_hi and b > d_lo)
            n_cap = sum(1 for c in calls if c.cap_hit and c.t_from < d_hi and c.t_to > d_lo)
            n_empty_mkt = sum(
                1 for c in calls if c.t_from < d_hi and c.t_to > d_lo and empty_in_market_hours(c, sessions)
            )
            n_failed = sum(1 for c in calls if c.t_from < d_hi and c.t_to > d_lo and not c.ok)
            day_rec[(monday, d)] = {
                "items_in_ok_calls": n_items,
                "capped_calls": n_cap,
                "failed_calls": n_failed,
                "empty_market_hours_calls": n_empty_mkt,
            }
            d += timedelta(days=1)
        week_valid[monday] = ok
        day_rec[(monday, "covered")] = covered
    return week_valid, day_rec


def load_calendar(path: Path) -> list[date]:
    """XNYS session list, one ISO date per line, strictly increasing (same format as D3 code)."""
    out: list[date] = []
    for line in Path(path).read_text(encoding="utf-8").split("\n"):
        if line == "":
            continue
        d = date.fromisoformat(line)
        if out and d <= out[-1]:
            raise StudyStop("STOP_BAD_CALENDAR", "not strictly increasing")
        out.append(d)
    if not out:
        raise StudyStop("STOP_BAD_CALENDAR", "empty")
    return out


CAL_LAST_REQUIRED = date(2027, 11, 26)  # early close; must be a session
CAL_HOLIDAY_REQUIRED_ABSENT = date(2027, 11, 25)  # Thanksgiving; must NOT be a session
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def verify_file_pin(path: Any, expected_sha: Any, code: str, label: str) -> None:
    """A required input file AND its full expected sha (no hardcoded pin; no prefix compare; lowercase hex only).
    Stops with `code` (STOP_CALENDAR_SHA / STOP_DELISTINGS_SHA / STOP_VERIFIED_SHA)."""
    if not isinstance(expected_sha, str) or not _HEX64.match(expected_sha):
        raise StudyStop(code, f"{label}: expected sha must be 64 lowercase hex characters")
    if path is None:
        raise StudyStop(code, f"{label}: file not given")
    p = Path(path)
    if not p.is_file():
        raise StudyStop(code, f"{label} file not found: {p}")
    if sha256_file(p) != expected_sha:
        raise StudyStop(code, f"{label} sha256 does not equal the expected pin: {p}")


def verify_calendar_pin(path: Path, expected_sha: str) -> None:
    """Scoring and health need a calendar file AND its full expected sha."""
    verify_file_pin(path, expected_sha, "STOP_CALENDAR_SHA", "calendar")


def verify_delistings_pin(path: Any, expected_sha: Any) -> None:
    verify_file_pin(path, expected_sha, "STOP_DELISTINGS_SHA", "delistings")


def verify_verified_moves_pin(path: Any, expected_sha: Any) -> None:
    verify_file_pin(path, expected_sha, "STOP_VERIFIED_SHA", "verified-moves")


def list_d2_roots(parent: Path) -> list[Path]:
    return sorted(p for p in Path(parent).iterdir() if p.is_dir())


def load_all_d2(parent: Path) -> tuple[list[Call], list[dict[Any, Any]]]:
    calls: list[Call] = []
    roots: list[dict[Any, Any]] = []
    for r in list_d2_roots(parent):
        c, info = load_d2_root(r)
        calls.extend(c)
        roots.append(info)
    return calls, roots


def qualifying(entries_by_company: dict[Any, Any]) -> dict[Any, Any]:
    return {c: es for c, es in entries_by_company.items() if len(es) >= MIN_ENTRIES_PER_NAME}


# ---- synthetic-mode guard ----
SYNTHETIC_ROOT = Path(tempfile.gettempdir()) / "news_dispersion_synthetic_fixtures"
SYNTHETIC_MARKER = "SYNTHETIC_FIXTURE_MARKER"


def check_run_allowed(today_et: date, synthetic: bool, paths: list[Path]) -> None:
    if synthetic:
        # Resolve both sides. On macOS tempfile.gettempdir() is /var/folders while
        # realpath follows /var -> /private/var, so an unresolved root rejects its own files.
        root = Path(os.path.realpath(SYNTHETIC_ROOT))
        for p in paths:
            rp = Path(os.path.realpath(p))
            try:
                rel = rp.relative_to(root)
            except ValueError:
                raise StudyStop("STOP_SYNTHETIC_PATH", f"{p} is not under {SYNTHETIC_ROOT}")
            top = root / rel.parts[0] if rel.parts else root
            if not (top / SYNTHETIC_MARKER).is_file():
                raise StudyStop("STOP_SYNTHETIC_PATH", f"no {SYNTHETIC_MARKER} marker for {p}")
        return
    if today_et < SCORING_DATE_ET:
        raise StudyStop("STOP_BEFORE_SCORING_DATE", f"scoring is fixed at {SCORING_DATE_ET} ET")
