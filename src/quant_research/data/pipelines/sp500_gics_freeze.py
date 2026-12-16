"""Freeze the S&P 500 constituents and GICS sector map from a Wikipedia revision (dataset D1).

Study: NEWS-DISP-SECVOL v1.1 (see research/news_dispersion_sector_vol/FINDINGS.md).

Source: Wikipedia 'List of S&P 500 companies'. Exactly one fetch, after the 2026-11-30 US close, of the
LAST revision with timestamp at or before 2026-11-30T21:00:00Z (16:00 ET). Query: rvstart=2026-11-30T21:00:00Z,
rvdir=older, rvlimit=1. Never the first revision after the close. A returned timestamp after the cutoff or a
missing revision is a STOP. The receipt records oldid, revision timestamp, raw sha256, 'forward snapshot only'
and the selection rule. Constituents and GICS come from that revision only. A later fetch or edit is refused
(STOP_LATER_REVISION / STOP_ALREADY_FETCHED). ``--execute`` is STOP_ALREADY_FETCHED if the out root or its
fetch receipt already exists. Parse mode verifies the saved HTML against the receipt's raw sha256.

The primary symbol of a multi-class issuer is the shortest symbol, then the lexicographically first.

Network access needs ``--execute`` and a contact address in the QR_CONTACT_EMAIL environment variable (it goes
into the User-Agent header only; it is not written to any output).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import html.parser
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCRIPT_NAME = "sp500_gics_freeze.py"
WIKI_TITLE = "List of S&P 500 companies"
WIKI_API = "https://en.wikipedia.org/w/api.php"
CLOSE_UTC = datetime(2026, 11, 30, 21, 0, 0, tzinfo=UTC)
SELECTION_RULE = "last revision at or before 2026-11-30T21:00:00Z"
ROW_MIN = 495
ROW_MAX = 510
CONTACT_ENV = "QR_CONTACT_EMAIL"


def default_user_agent() -> str:
    """User-Agent with the contact address from the environment (STOP_NO_CONTACT when it is not set)."""
    contact = os.environ.get(CONTACT_ENV, "").strip()
    if not contact:
        raise StopError("STOP_NO_CONTACT", f"set {CONTACT_ENV} to a contact address before any network fetch")
    return f"NEWS-DISP-SECVOL/sp500-gics-freeze (contact: {contact})"


PREREG_SECTORS = (
    "Information Technology",
    "Financials",
    "Health Care",
    "Consumer Discretionary",
    "Consumer Staples",
    "Energy",
    "Industrials",
    "Materials",
    "Utilities",
    "Real Estate",
    "Communication Services",
)
SECTOR_TO_ETF = {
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
HEADER_ALIASES = {
    "symbol": "symbol",
    "ticker": "symbol",
    "security": "security",
    "company": "security",
    "gics sector": "gics_sector",
    "gics sub-industry": "gics_sub_industry",
    "gics sub industry": "gics_sub_industry",
    "sub-industry": "gics_sub_industry",
    "cik": "cik",
    "sec filings": "cik",
}
REQUIRED_COLS = ("symbol", "security", "gics_sector", "gics_sub_industry", "cik")
CIK_RE = re.compile(r"^[0-9]+$")
PRIMARY_SYMBOL_RULE = "shortest symbol, then lexicographic"


class StopError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        msg = code if not detail else f"{code}: {detail}"
        super().__init__(msg)


def file_sha256(path: Path) -> str:
    real = Path(os.path.realpath(path))
    digest = hashlib.sha256()
    with real.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


FETCH_RECEIPT_NAME = "FETCH_RECEIPT.json"
FORWARD_SNAPSHOT = "forward snapshot only"


def check_not_already_fetched(out_root: Path, fetch_receipt_path: Path | None = None) -> None:
    """Refuse a second fetch if the out root or a fetch receipt already exists."""
    out_root = Path(out_root)
    if fetch_receipt_path is not None and Path(fetch_receipt_path).exists():
        raise StopError(
            "STOP_ALREADY_FETCHED",
            "a D1 fetch receipt already exists; a second fetch is refused",
        )
    if out_root.exists():
        raise StopError(
            "STOP_ALREADY_FETCHED",
            "the D1 out root already exists; a second fetch is refused",
        )
    if (out_root / FETCH_RECEIPT_NAME).exists():
        raise StopError(
            "STOP_ALREADY_FETCHED",
            "a D1 fetch receipt already exists; a second fetch is refused",
        )


def load_fetch_receipt(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise StopError("STOP_MISSING_PATH", f"fetch receipt is missing: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StopError("STOP_BAD_PAYLOAD", "fetch receipt is not JSON") from exc
    if not isinstance(data, dict):
        raise StopError("STOP_BAD_PAYLOAD", "fetch receipt must be a JSON object")
    return data


def verify_html_against_receipt(html_path: Path, receipt_path: Path) -> str:
    """Parse mode: saved HTML bytes must match the receipt's raw sha256."""
    receipt = load_fetch_receipt(receipt_path)
    expected = str(receipt.get("raw_sha256") or receipt.get("html_sha256") or "").strip().lower()
    if not expected:
        raise StopError("STOP_SHA_MISMATCH", "fetch receipt is missing raw_sha256")
    actual = file_sha256(Path(html_path))
    if actual != expected:
        raise StopError(
            "STOP_SHA_MISMATCH",
            "saved HTML does not match the fetch receipt raw sha256",
        )
    return actual


def write_fetch_receipt(path: Path, *, oldid: str, revision_timestamp_utc: str, raw_sha256: str) -> None:
    payload = {
        "oldid": oldid,
        "revision_id": oldid,
        "revision_timestamp_utc": revision_timestamp_utc,
        "raw_sha256": raw_sha256,
        "html_sha256": raw_sha256,
        "source": "Wikipedia 'List of S&P 500 companies'",
        "use": FORWARD_SNAPSHOT,
        "selection_rule": SELECTION_RULE,
        "n_fetches": 1,
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _norm_header(text: str) -> str:
    t = re.sub(r"\s+", " ", html.unescape(text or "")).strip().lower()
    return t.replace("\xa0", " ")


def _cell_text(text: str) -> str:
    t = html.unescape(text or "")
    t = t.replace("\xa0", " ")
    return re.sub(r"\s+", " ", t).strip()


class _TableParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict[str, Any]] = []
        self._in_table = False
        self._in_cell = False
        self._row: list[str] = []
        self._cell: list[str] = []
        self._rows: list[list[str]] = []
        self._attrs: dict[str, str] = {}
        self._seen_tr = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k: (v or "") for k, v in attrs}
        if tag == "table" and not self._in_table:
            self._in_table = True
            self._rows = []
            self._attrs = ad
            self._seen_tr = False
            return
        if not self._in_table:
            return
        if tag == "tr":
            self._seen_tr = True
            self._row = []
        elif tag in {"td", "th"} and self._seen_tr:
            self._in_cell = True
            self._cell = []
        elif tag == "br" and self._in_cell:
            self._cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if not self._in_table:
            return
        if tag in {"td", "th"} and self._in_cell:
            self._row.append(_cell_text("".join(self._cell)))
            self._in_cell = False
            self._cell = []
        elif tag == "tr" and self._seen_tr:
            if self._row:
                self._rows.append(self._row)
            self._row = []
        elif tag == "table":
            self.tables.append({"attrs": dict(self._attrs), "rows": list(self._rows)})
            self._in_table = False
            self._rows = []
            self._attrs = {}
            self._seen_tr = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell.append(data)


def parse_tables(html_text: str) -> list[dict[str, Any]]:
    parser = _TableParser()
    parser.feed(html_text)
    parser.close()
    return parser.tables


def _map_headers(header_row: list[str]) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    for i, raw in enumerate(header_row):
        key = HEADER_ALIASES.get(_norm_header(raw))
        if key and key not in mapping:
            mapping[key] = i
    if all(c in mapping for c in REQUIRED_COLS):
        return mapping
    return None


def select_constituents_table(tables: list[dict[str, Any]]) -> tuple[dict[str, int], list[list[str]]]:
    ranked: list[tuple[int, dict[str, Any]]] = []
    for table in tables:
        tid = (table["attrs"].get("id") or "").lower()
        rank = 0 if tid == "constituents" else 1
        ranked.append((rank, table))
    ranked.sort(key=lambda x: x[0])
    for _rank, table in ranked:
        rows = table["rows"]
        if not rows:
            continue
        mapping = _map_headers(rows[0])
        if mapping is not None:
            return mapping, rows[1:]
    raise StopError(
        "STOP_BAD_HTML",
        "no table with Symbol, Security, GICS Sector, GICS Sub-Industry and CIK",
    )


def normalize_cik(raw: str) -> str:
    t = (raw or "").strip().replace(",", "")
    if not t or not CIK_RE.fullmatch(t):
        raise StopError("STOP_CIK", f"CIK is not numeric (length {len(raw or '')})")
    if len(t) > 10:
        raise StopError("STOP_CIK", f"CIK has more than 10 digits ({len(t)})")
    return t.zfill(10)


def normalize_symbol(raw: str) -> str:
    s = (raw or "").strip().upper()
    s = s.replace("\n", "").replace(" ", "")
    if not s or not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", s):
        raise StopError("STOP_BAD_HTML", f"implausible symbol of length {len(s)}")
    return s


@dataclass(frozen=True)
class Constituent:
    symbol: str
    security: str
    gics_sector: str
    gics_sub_industry: str
    cik: str


def parse_constituents(html_text: str) -> list[Constituent]:
    tables = parse_tables(html_text)
    mapping, data_rows = select_constituents_table(tables)
    out: list[Constituent] = []
    for row in data_rows:
        if not any(cell.strip() for cell in row):
            continue

        def col(name: str) -> str:
            idx = mapping[name]
            if idx >= len(row):
                raise StopError("STOP_BAD_HTML", f"short row, missing {name}")
            return row[idx]

        symbol = normalize_symbol(col("symbol"))
        security = _cell_text(col("security"))
        sector = _cell_text(col("gics_sector"))
        sub = _cell_text(col("gics_sub_industry"))
        cik = normalize_cik(col("cik"))
        if not security:
            raise StopError("STOP_BAD_HTML", f"{symbol}: empty security name")
        if not sector:
            raise StopError("STOP_BAD_HTML", f"{symbol}: empty GICS sector")
        if not sub:
            raise StopError("STOP_BAD_HTML", f"{symbol}: empty GICS sub-industry")
        out.append(
            Constituent(
                symbol=symbol,
                security=security,
                gics_sector=sector,
                gics_sub_industry=sub,
                cik=cik,
            )
        )
    return out


def choose_primary(symbols: Iterable[str]) -> str:
    return sorted(symbols, key=lambda s: (len(s), s))[0]


def build_alias_rows(rows: list[Constituent]) -> list[dict[str, str]]:
    by_cik: dict[str, list[str]] = {}
    for row in rows:
        by_cik.setdefault(row.cik, []).append(row.symbol)
    alias: list[dict[str, str]] = []
    for cik, symbols in sorted(by_cik.items(), key=lambda kv: kv[0]):
        uniq = sorted(set(symbols))
        alias.append(
            {
                "cik": cik,
                "primary_symbol": choose_primary(uniq),
                "all_symbols": ",".join(uniq),
                "n_classes": str(len(uniq)),
            }
        )
    return alias


def validate(rows: list[Constituent]) -> dict[str, Any]:
    n = len(rows)
    if n < ROW_MIN or n > ROW_MAX:
        raise StopError("STOP_ROW_COUNT", f"{n} rows is outside {ROW_MIN}-{ROW_MAX}")
    symbols = [r.symbol for r in rows]
    if len(symbols) != len(set(symbols)):
        dups = sorted({s for s in symbols if symbols.count(s) > 1})
        raise StopError("STOP_DUP_SYMBOL", f"duplicate symbols: {','.join(dups[:8])}")
    sectors = {r.gics_sector for r in rows}
    expected = set(PREREG_SECTORS)
    missing = sorted(expected - sectors)
    extra = sorted(sectors - expected)
    if missing or extra:
        raise StopError(
            "STOP_SECTORS",
            f"sector set must match the 11 PREREG names exactly; missing={missing or '[]'} extra={extra or '[]'}",
        )
    for r in rows:
        if not CIK_RE.fullmatch(r.cik):
            raise StopError("STOP_CIK", f"{r.symbol}: CIK is not numeric")
    n_issuers = len({r.cik for r in rows})
    n_multi = sum(1 for cik in {r.cik for r in rows} if sum(1 for r in rows if r.cik == cik) > 1)
    return {
        "n_rows": n,
        "n_unique_symbols": len(set(symbols)),
        "n_issuers": n_issuers,
        "n_multiclass_issuers": n_multi,
        "sectors": sorted(sectors),
        "n_sectors": len(sectors),
    }


def html_contains_revision(html_text: str, revision_id: str) -> bool:
    if not revision_id or not re.fullmatch(r"[0-9]+", revision_id):
        raise StopError("STOP_BAD_REVISION", "revision id must be numeric")
    rid = re.escape(revision_id)
    patterns = (
        r"oldid\s*=\s*" + rid + r"(?![0-9])",
        r"wgRevisionId\s*[:=]\s*" + rid + r"(?![0-9])",
        r"wgRevisionId\s+" + rid + r"(?![0-9])",
        r"stableid\s*=\s*" + rid + r"(?![0-9])",
    )
    return any(re.search(p, html_text, flags=re.I) for p in patterns)


def parse_wiki_timestamp(raw: str) -> datetime:
    s = (raw or "").strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise StopError("STOP_BAD_PAYLOAD", "revision timestamp is not ISO-8601") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def pick_last_revision_at_or_before_close(
    revisions: Sequence[Mapping[str, Any]],
    *,
    official_result: bool = False,
) -> dict[str, Any]:
    """Pin the last revision with timestamp <= CLOSE_UTC.

    The official MediaWiki query is rvstart=CLOSE_UTC, rvdir=older,
    rvlimit=1, so official_result=True expects that single row and STOPs
    if it is missing or its timestamp is > the cutoff. Given a synthetic
    list (official_result=False), later revisions are refused as
    candidates and the newest at-or-before the cutoff is returned.
    """
    if official_result:
        if not revisions:
            raise StopError(
                "STOP_NO_REVISION",
                f"API returned no revision at or before {CLOSE_UTC.strftime('%Y-%m-%dT%H:%M:%SZ')}",
            )
        rev = revisions[0]
        if "timestamp" not in rev or "revid" not in rev:
            raise StopError("STOP_BAD_PAYLOAD", "revision missing revid or timestamp")
        ts = parse_wiki_timestamp(str(rev["timestamp"]))
        if ts > CLOSE_UTC:
            raise StopError(
                "STOP_LATER_REVISION",
                f"revision revid={rev['revid']} ts={ts.isoformat()} is after "
                f"{CLOSE_UTC.strftime('%Y-%m-%dT%H:%M:%SZ')}; refused",
            )
        return {"revid": str(rev["revid"]), "timestamp": ts, "raw": dict(rev)}

    if not revisions:
        raise StopError(
            "STOP_NO_REVISION",
            f"no revision at or before {CLOSE_UTC.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        )
    qualified: list[dict[str, Any]] = []
    after: list[dict[str, Any]] = []
    for rev in revisions:
        if "timestamp" not in rev or "revid" not in rev:
            raise StopError("STOP_BAD_PAYLOAD", "revision missing revid or timestamp")
        ts = parse_wiki_timestamp(str(rev["timestamp"]))
        item = {"revid": str(rev["revid"]), "timestamp": ts, "raw": dict(rev)}
        if ts > CLOSE_UTC:
            after.append(item)
        else:
            qualified.append(item)
    if not qualified:
        raise StopError(
            "STOP_LATER_REVISION" if after else "STOP_NO_REVISION",
            f"no revision at or before {CLOSE_UTC.strftime('%Y-%m-%dT%H:%M:%SZ')}; later revisions are refused",
        )
    return sorted(qualified, key=lambda r: (r["timestamp"], int(r["revid"])))[-1]


class Transport:
    def get(self, url: str, headers: Mapping[str, str]) -> tuple[int, str]:
        raise NotImplementedError


class LiveTransport(Transport):
    def get(self, url: str, headers: Mapping[str, str]) -> tuple[int, str]:
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with urllib.request.urlopen(request, timeout=60) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                body = resp.read().decode("utf-8")
                return status, body
        except urllib.error.HTTPError as exc:
            raise StopError("STOP_HTTP", f"HTTP {exc.code}") from None
        except Exception as exc:
            raise StopError("STOP_HTTP", str(exc)[:200]) from None


class FixtureTransport(Transport):
    def __init__(self, mapping: Mapping[str, str]) -> None:
        # Keys are stable labels: "revisions_older" (rvdir=older pin query), "revisions_newer" (unused), "parse".
        self._mapping = dict(mapping)

    def get(self, url: str, headers: Mapping[str, str]) -> tuple[int, str]:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        action = (qs.get("action") or [""])[0]
        if action == "query":
            rvdir = (qs.get("rvdir") or [""])[0]
            label = "revisions_older" if rvdir == "older" else "revisions_newer"
        elif action == "parse":
            label = "parse"
        else:
            raise StopError("STOP_FIXTURE_MISS", f"no fixture for action={action}")
        if label not in self._mapping:
            raise StopError("STOP_FIXTURE_MISS", f"no fixture for {label}")
        return 200, self._mapping[label]


def wiki_query_url(rvdir: str, rvstart: str, rvlimit: int = 5) -> str:
    params = [
        ("action", "query"),
        ("format", "json"),
        ("formatversion", "2"),
        ("prop", "revisions"),
        ("titles", WIKI_TITLE),
        ("rvprop", "ids|timestamp"),
        ("rvlimit", str(rvlimit)),
        ("rvdir", rvdir),
        ("rvstart", rvstart),
    ]
    return WIKI_API + "?" + urllib.parse.urlencode(params)


def wiki_parse_url(oldid: str) -> str:
    params = [
        ("action", "parse"),
        ("format", "json"),
        ("formatversion", "2"),
        ("oldid", oldid),
        ("prop", "text"),
    ]
    return WIKI_API + "?" + urllib.parse.urlencode(params)


def extract_revisions(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    if not isinstance(payload, Mapping):
        raise StopError("STOP_BAD_PAYLOAD", "API payload is not an object")
    if payload.get("error"):
        raise StopError("STOP_HTTP", "API error object present")
    query = payload.get("query")
    if not isinstance(query, Mapping):
        raise StopError("STOP_BAD_PAYLOAD", "API payload missing query")
    pages = query.get("pages")
    if not isinstance(pages, list) or not pages:
        raise StopError("STOP_BAD_PAYLOAD", "API payload missing pages")
    page = pages[0]
    if page.get("missing"):
        raise StopError("STOP_BAD_PAYLOAD", "wiki title is missing")
    revs = page.get("revisions") or []
    if not isinstance(revs, list):
        raise StopError("STOP_BAD_PAYLOAD", "revisions is not a list")
    return list(revs)


def extract_parse_html(payload: Mapping[str, Any]) -> str:
    if not isinstance(payload, Mapping):
        raise StopError("STOP_BAD_PAYLOAD", "parse payload is not an object")
    parsed = payload.get("parse")
    if not isinstance(parsed, Mapping):
        raise StopError("STOP_BAD_PAYLOAD", "parse payload missing parse")
    text = parsed.get("text")
    if isinstance(text, Mapping) and "text" in text:
        html_text = text["text"]
    elif isinstance(text, str):
        html_text = text
    else:
        raise StopError("STOP_BAD_PAYLOAD", "parse payload missing text")
    if not isinstance(html_text, str) or not html_text.strip():
        raise StopError("STOP_BAD_PAYLOAD", "parsed HTML is empty")
    return html_text


def now_utc(clock: Callable[[], datetime] | None = None) -> datetime:
    if clock is None:
        return datetime.now(UTC)
    value = clock()
    if value.tzinfo is None:
        raise StopError("STOP_BAD_TIME", "clock must be timezone-aware")
    return value.astimezone(UTC)


def fetch_first_revision_html(
    transport: Transport,
    *,
    clock: Callable[[], datetime] | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    wall = now_utc(clock)
    if wall < CLOSE_UTC:
        raise StopError(
            "STOP_BEFORE_CLOSE",
            f"wall clock {wall.isoformat()} is before the 2026-11-30 16:00 ET close "
            f"({CLOSE_UTC.isoformat()}); the freeze must wait",
        )
    headers = {"User-Agent": user_agent or default_user_agent(), "Accept": "application/json"}
    query_url = wiki_query_url(
        "older",
        CLOSE_UTC.strftime("%Y-%m-%dT%H:%M:%SZ"),
        rvlimit=1,
    )
    status, body = transport.get(query_url, headers)
    if status != 200:
        raise StopError("STOP_HTTP", f"revisions query status {status}")
    revs = extract_revisions(json.loads(body))
    chosen = pick_last_revision_at_or_before_close(revs, official_result=True)
    parse_url = wiki_parse_url(chosen["revid"])
    status, body = transport.get(parse_url, headers)
    if status != 200:
        raise StopError("STOP_HTTP", f"parse status {status}")
    html_text = extract_parse_html(json.loads(body))
    html_bytes = html_text.encode("utf-8")
    return {
        "revid": str(chosen["revid"]),
        "revision_timestamp_utc": chosen["timestamp"].strftime("%Y-%m-%dT%H:%M:%SZ"),
        "html": html_text,
        "html_sha256": bytes_sha256(html_bytes),
        "html_bytes": len(html_bytes),
    }


def emit_freeze(
    *,
    rows: list[Constituent],
    out_root: Path,
    html_sha: str,
    html_path_recorded: str,
    revision_id: str,
    revision_timestamp_utc: str | None,
    revision_id_found_in_html: bool | None,
    fetched: bool,
    script_path: Path,
    extra_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    stats = validate(rows)
    aliases = build_alias_rows(rows)
    out_root = Path(out_root)
    if out_root.exists():
        raise StopError("STOP_ROOT_EXISTS", str(out_root))
    out_root.mkdir(parents=True, exist_ok=False)
    constituents_path = out_root / "sp500_gics_constituents.csv"
    with constituents_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["symbol", "security", "gics_sector", "gics_sub_industry", "cik"],
        )
        writer.writeheader()
        for r in rows:
            writer.writerow(
                {
                    "symbol": r.symbol,
                    "security": r.security,
                    "gics_sector": r.gics_sector,
                    "gics_sub_industry": r.gics_sub_industry,
                    "cik": r.cik,
                }
            )
    alias_path = out_root / "ALIAS.tsv"
    with alias_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["cik", "primary_symbol", "all_symbols", "n_classes"],
            delimiter="\t",
        )
        writer.writeheader()
        for row in aliases:
            writer.writerow(row)
    script_sha = file_sha256(script_path)
    receipt: dict[str, Any] = {
        "script": SCRIPT_NAME,
        "script_sha256": script_sha,
        "source": "Wikipedia 'List of S&P 500 companies'",
        "html_path": html_path_recorded,
        "html_sha256": html_sha,
        "revision_id": revision_id,
        "oldid": revision_id,
        "revision_timestamp_utc": revision_timestamp_utc,
        "raw_sha256": html_sha,
        "revision_id_found_in_html": revision_id_found_in_html,
        "fetched": bool(fetched),
        "use": FORWARD_SNAPSHOT,
        "selection_rule": SELECTION_RULE,
        "close_utc": CLOSE_UTC.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "n_rows": stats["n_rows"],
        "n_unique_symbols": stats["n_unique_symbols"],
        "n_issuers": stats["n_issuers"],
        "n_multiclass_issuers": stats["n_multiclass_issuers"],
        "n_sectors": stats["n_sectors"],
        "sectors": stats["sectors"],
        "sector_etf_map": SECTOR_TO_ETF,
        "primary_symbol_rule": PRIMARY_SYMBOL_RULE,
        "row_bounds": [ROW_MIN, ROW_MAX],
        "status": "PASS",
    }
    if extra_receipt:
        receipt.update(extra_receipt)
    (out_root / "RECEIPT.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest = (
        "\n".join(
            [
                f"script={SCRIPT_NAME}",
                f"script_sha256={script_sha}",
                f"html_sha256={html_sha}",
                f"raw_sha256={html_sha}",
                f"revision_id={revision_id}",
                f"oldid={revision_id}",
                f"use={FORWARD_SNAPSHOT}",
                f"selection_rule={SELECTION_RULE}",
                f"n_rows={stats['n_rows']}",
                f"n_issuers={stats['n_issuers']}",
                f"n_multiclass_issuers={stats['n_multiclass_issuers']}",
                "constituents=sp500_gics_constituents.csv",
                "alias=ALIAS.tsv",
                f"status={receipt['status']}",
            ]
        )
        + "\n"
    )
    (out_root / "MANIFEST").write_text(manifest, encoding="utf-8")
    names = ["sp500_gics_constituents.csv", "ALIAS.tsv", "RECEIPT.json", "MANIFEST"]
    if (out_root / "wikipedia_snapshot.html").is_file():
        names.append("wikipedia_snapshot.html")
    if (out_root / FETCH_RECEIPT_NAME).is_file():
        names.append(FETCH_RECEIPT_NAME)
    lines = [f"{file_sha256(out_root / name)}  {name}" for name in sorted(names)]
    (out_root / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name in names + ["SHA256SUMS"]:
        os.chmod(out_root / name, 0o444)
    os.chmod(out_root, 0o555)
    return receipt


def run_freeze(
    *,
    html_path: Path,
    revision_id: str,
    out_root: Path,
    script_path: Path | None = None,
    require_revision_in_html: bool = True,
    fetch_receipt_path: Path | None = None,
    require_fetch_receipt: bool = False,
) -> dict[str, Any]:
    if not revision_id or not re.fullmatch(r"[0-9]+", revision_id):
        raise StopError("STOP_BAD_REVISION", "revision id must be numeric")
    html_path = Path(html_path)
    if not html_path.is_file():
        raise StopError("STOP_MISSING_PATH", f"HTML snapshot is missing: {html_path}")
    if require_fetch_receipt and not fetch_receipt_path:
        raise StopError("STOP_MISSING_PATH", "parse mode requires --fetch-receipt-path")
    html_sha = file_sha256(html_path)
    if fetch_receipt_path:
        html_sha = verify_html_against_receipt(html_path, Path(fetch_receipt_path))
    html_text = html_path.read_text(encoding="utf-8")
    found = html_contains_revision(html_text, revision_id)
    if require_revision_in_html and not found:
        raise StopError(
            "STOP_REVISION_MISMATCH",
            "saved HTML does not contain the stated revision id",
        )
    rows = parse_constituents(html_text)
    return emit_freeze(
        rows=rows,
        out_root=out_root,
        html_sha=html_sha,
        html_path_recorded=str(Path(os.path.realpath(html_path))),
        revision_id=revision_id,
        revision_timestamp_utc=None,
        revision_id_found_in_html=found,
        fetched=False,
        script_path=Path(script_path or __file__),
    )


def run_fetch_freeze(
    *,
    out_root: Path,
    transport: Transport,
    script_path: Path | None = None,
    clock: Callable[[], datetime] | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    out_root = Path(out_root)
    check_not_already_fetched(out_root)
    fetched = fetch_first_revision_html(transport, clock=clock, user_agent=user_agent)
    rows = parse_constituents(fetched["html"])
    script_path = Path(script_path or __file__)
    out = Path(out_root)
    if out.exists():
        raise StopError("STOP_ROOT_EXISTS", str(out))
    out.mkdir(parents=True, exist_ok=False)
    snap = out / "wikipedia_snapshot.html"
    snap.write_text(fetched["html"], encoding="utf-8")
    raw_sha = bytes_sha256(fetched["html"].encode("utf-8"))
    if raw_sha != file_sha256(snap):
        raise StopError("STOP_SHA_MISMATCH", "saved HTML sha does not match the raw fetch sha")
    fetched["html_sha256"] = raw_sha
    fetched["html_bytes"] = snap.stat().st_size
    write_fetch_receipt(
        out / FETCH_RECEIPT_NAME,
        oldid=fetched["revid"],
        revision_timestamp_utc=fetched["revision_timestamp_utc"],
        raw_sha256=raw_sha,
    )
    os.chmod(snap, 0o644)  # sealed read-only with the rest of the root by emit_freeze_into_existing
    return emit_freeze_into_existing(
        rows=rows,
        out_root=out,
        html_sha=raw_sha,
        html_path_recorded=str(Path(os.path.realpath(snap))),
        revision_id=fetched["revid"],
        revision_timestamp_utc=fetched["revision_timestamp_utc"],
        revision_id_found_in_html=html_contains_revision(fetched["html"], fetched["revid"]),
        fetched=True,
        script_path=script_path,
        extra_receipt={
            "html_bytes": fetched["html_bytes"],
            "use": FORWARD_SNAPSHOT,
            "raw_sha256": raw_sha,
            "selection_rule": SELECTION_RULE,
        },
    )


def emit_freeze_into_existing(
    *,
    rows: list[Constituent],
    out_root: Path,
    html_sha: str,
    html_path_recorded: str,
    revision_id: str,
    revision_timestamp_utc: str | None,
    revision_id_found_in_html: bool | None,
    fetched: bool,
    script_path: Path,
    extra_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Like emit_freeze but the root already exists (snapshot already written)."""
    stats = validate(rows)
    aliases = build_alias_rows(rows)
    out_root = Path(out_root)
    constituents_path = out_root / "sp500_gics_constituents.csv"
    with constituents_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["symbol", "security", "gics_sector", "gics_sub_industry", "cik"],
        )
        writer.writeheader()
        for r in rows:
            writer.writerow(
                {
                    "symbol": r.symbol,
                    "security": r.security,
                    "gics_sector": r.gics_sector,
                    "gics_sub_industry": r.gics_sub_industry,
                    "cik": r.cik,
                }
            )
    alias_path = out_root / "ALIAS.tsv"
    with alias_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["cik", "primary_symbol", "all_symbols", "n_classes"],
            delimiter="\t",
        )
        writer.writeheader()
        for row in aliases:
            writer.writerow(row)
    script_sha = file_sha256(script_path)
    receipt: dict[str, Any] = {
        "script": SCRIPT_NAME,
        "script_sha256": script_sha,
        "source": "Wikipedia 'List of S&P 500 companies'",
        "html_path": html_path_recorded,
        "html_sha256": html_sha,
        "revision_id": revision_id,
        "oldid": revision_id,
        "revision_timestamp_utc": revision_timestamp_utc,
        "raw_sha256": html_sha,
        "revision_id_found_in_html": revision_id_found_in_html,
        "fetched": bool(fetched),
        "use": FORWARD_SNAPSHOT,
        "selection_rule": SELECTION_RULE,
        "close_utc": CLOSE_UTC.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "n_rows": stats["n_rows"],
        "n_unique_symbols": stats["n_unique_symbols"],
        "n_issuers": stats["n_issuers"],
        "n_multiclass_issuers": stats["n_multiclass_issuers"],
        "n_sectors": stats["n_sectors"],
        "sectors": stats["sectors"],
        "sector_etf_map": SECTOR_TO_ETF,
        "primary_symbol_rule": PRIMARY_SYMBOL_RULE,
        "row_bounds": [ROW_MIN, ROW_MAX],
        "status": "PASS",
    }
    if extra_receipt:
        receipt.update(extra_receipt)
    (out_root / "RECEIPT.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest = (
        "\n".join(
            [
                f"script={SCRIPT_NAME}",
                f"script_sha256={script_sha}",
                f"html_sha256={html_sha}",
                f"raw_sha256={html_sha}",
                f"revision_id={revision_id}",
                f"oldid={revision_id}",
                f"use={FORWARD_SNAPSHOT}",
                f"selection_rule={SELECTION_RULE}",
                f"revision_timestamp_utc={revision_timestamp_utc or ''}",
                f"n_rows={stats['n_rows']}",
                f"n_issuers={stats['n_issuers']}",
                f"n_multiclass_issuers={stats['n_multiclass_issuers']}",
                "constituents=sp500_gics_constituents.csv",
                "alias=ALIAS.tsv",
                f"status={receipt['status']}",
            ]
        )
        + "\n"
    )
    (out_root / "MANIFEST").write_text(manifest, encoding="utf-8")
    names = ["sp500_gics_constituents.csv", "ALIAS.tsv", "RECEIPT.json", "MANIFEST"]
    if (out_root / "wikipedia_snapshot.html").is_file():
        names.append("wikipedia_snapshot.html")
    if (out_root / FETCH_RECEIPT_NAME).is_file():
        names.append(FETCH_RECEIPT_NAME)
    lines = [f"{file_sha256(out_root / name)}  {name}" for name in sorted(names)]
    (out_root / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name in names + ["SHA256SUMS"]:
        os.chmod(out_root / name, 0o444)
    os.chmod(out_root, 0o555)
    return receipt


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Freeze Wikipedia S&P 500 constituents and GICS sectors as of the 2026-11-30 close."
    )
    p.add_argument("--html-path", default="", help="saved HTML snapshot (no fetch)")
    p.add_argument("--revision-id", default="", help="MediaWiki revision id of that snapshot")
    p.add_argument("--out-root", required=True)
    p.add_argument(
        "--allow-missing-revision-token",
        action="store_true",
        help="tests only; do not use on a real freeze",
    )
    p.add_argument(
        "--execute",
        action="store_true",
        help="fetch the last revision at or before the 2026-11-30 close via the MediaWiki API (one fetch only)",
    )
    p.add_argument(
        "--fixture-dir",
        default="",
        help="test-only dir with revisions_older.json and parse.json",
    )
    p.add_argument(
        "--fetch-receipt-path",
        default="",
        help="FETCH_RECEIPT.json from the single fetch; required in parse mode",
    )
    return p


def load_fixture_transport(fixture_dir: Path) -> FixtureTransport:
    if not fixture_dir.is_dir():
        raise StopError("STOP_MISSING_PATH", f"fixture dir is missing: {fixture_dir}")
    mapping: dict[str, str] = {}
    for label in ("revisions_older", "parse"):
        path = fixture_dir / f"{label}.json"
        if not path.is_file():
            raise StopError("STOP_MISSING_PATH", str(path))
        mapping[label] = path.read_text(encoding="utf-8")
    return FixtureTransport(mapping)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.execute and args.html_path:
        raise StopError("STOP_BAD_FLAGS", "--execute and --html-path conflict")
    if args.execute:
        if args.fixture_dir:
            transport: Transport = load_fixture_transport(Path(args.fixture_dir))
        else:
            # Live fetch is the only network path; still requires --execute
            # and needs QR_CONTACT_EMAIL. Tests never take this branch
            # without a fixture unless someone really passes --execute.
            transport = LiveTransport()
        receipt = run_fetch_freeze(
            out_root=Path(args.out_root),
            transport=transport,
            script_path=Path(__file__),
        )
    else:
        if not args.html_path or not args.revision_id:
            raise StopError(
                "STOP_NO_EXECUTE",
                "refusing to run: pass --html-path and --revision-id, or --execute (optional --fixture-dir in tests)",
            )
        receipt = run_freeze(
            html_path=Path(args.html_path),
            revision_id=args.revision_id,
            out_root=Path(args.out_root),
            script_path=Path(__file__),
            require_revision_in_html=not args.allow_missing_revision_token,
            fetch_receipt_path=Path(args.fetch_receipt_path) if args.fetch_receipt_path else None,
            require_fetch_receipt=True,
        )
    sys.stdout.write(
        json.dumps(
            {
                "status": receipt["status"],
                "n_rows": receipt["n_rows"],
                "n_issuers": receipt["n_issuers"],
                "revision_id": receipt["revision_id"],
                "html_sha256": receipt["html_sha256"],
                "fetched": receipt.get("fetched", False),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except StopError as exc:
        sys.stderr.write(str(exc) + "\n")
        raise SystemExit(1) from None
