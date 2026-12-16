"""Fetch Alpha Vantage TIME_SERIES_DAILY_ADJUSTED (full history) and split it at the holdout cut by bytes.

The response is cut at the first key on or after the holdout date. The holdout span is written as raw
bytes (``holdout/<SYMBOL>.bin``) and never JSON-decoded: only its date keys are read, to count rows.
The pre-cut span is rebuilt into a valid JSON document (``dev/<SYMBOL>.json``). Every call is logged
with the response sha256; the API key comes from ALPHAVANTAGE_API_KEY and is never logged or stored.

Usage: python -m quant_research.data.alphavantage.etf_longhist.fetch_split <out_root> [SYMBOL ...]
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

SYMBOLS = ["SPY", "XLK", "XLF", "XLE", "XLV", "XLI", "XLP", "XLU", "XLY", "XLB", "XLRE", "XLC", "BIL"]
CUT = "2022-03-30"
MIN_INTERVAL_S = 1.2
KEY_RE = re.compile(rb'"(\d{4}-\d{2}-\d{2})"\s*:\s*\{')
TS_KEY = b'"Time Series (Daily)"'
ERROR_KEYS = (b"Error Message", b"Information", b"Note")


class RowWriter(Protocol):
    def writerow(self, row: Sequence[object], /) -> object: ...


class SplitError(Exception):
    """A coded stop: the response is not a valid daily series or the split self-check failed."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


@dataclass(frozen=True)
class Split:
    dev_doc: bytes
    holdout_bytes: bytes
    n_dev: int
    n_holdout: int
    first_date: str
    last_dev_date: str
    first_holdout_date: str
    last_holdout_date: str
    keys: list[tuple[str, str]]  # (date, partition) for every date key


def split_time_series(body: bytes, cut: str = CUT) -> Split:
    """Split one raw response at ``cut``. Holdout entries are not decoded."""
    head = body[:2048]
    first = re.search(rb'^\s*\{\s*"([^"]+)"', head)
    first_key = first.group(1) if first else b""
    if first_key in ERROR_KEYS or TS_KEY not in head:
        raise SplitError("S1", f"not a valid time series (first key {first_key[:40]!r}, {len(body)} bytes)")
    ts_pos = body.index(TS_KEY)
    open_br = body.index(b"{", ts_pos + len(TS_KEY))
    if body[ts_pos + len(TS_KEY) : open_br].strip() != b":":
        raise SplitError("S5", "unexpected bytes after the series key")
    stripped = body.rstrip()
    if not stripped.endswith(b"}"):
        raise SplitError("S5", "document does not end with a closing brace")
    close_br = len(stripped[:-1].rstrip()) - 1
    if body[close_br : close_br + 1] != b"}":
        raise SplitError("S5", "series close not found")
    series = body[open_br + 1 : close_br]
    keys = [(m.start(), m.group(1).decode()) for m in KEY_RE.finditer(series)]
    dates = [d for _, d in keys]
    if not dates or dates != sorted(dates, reverse=True) or len(set(dates)) != len(dates):
        raise SplitError("S5", "date keys are not strictly newest-first and unique")
    hold = [(o, d) for o, d in keys if d >= cut]
    dev = [(o, d) for o, d in keys if d < cut]
    if hold and dev and hold[-1][0] > dev[0][0]:
        raise SplitError("S5", "ordering")
    split_at = dev[0][0] if dev else len(series)
    hold_bytes, dev_span = series[:split_at], series[split_at:]
    if hold_bytes + dev_span != series:
        raise SplitError("S5", "byte concatenation differs from the series span")
    n_hold, n_dev = len(KEY_RE.findall(hold_bytes)), len(KEY_RE.findall(dev_span))
    if n_hold != len(hold) or n_dev != len(dev) or n_hold + n_dev != len(keys):
        raise SplitError("S5", f"key counts {n_hold}+{n_dev} != {len(keys)}")
    dev_doc = body[: open_br + 1] + b"\n        " + dev_span + body[close_br:]
    decoded = json.loads(dev_doc)  # the development document only; holdout bytes are not in it
    dev_keys = list(decoded["Time Series (Daily)"])
    if len(dev_keys) != len(dev) or (dev_keys and max(dev_keys) >= cut):
        raise SplitError("S5", "development document check failed")
    if hold_bytes.count(b"Time Series") or dev_span.count(b"Meta Data"):
        raise SplitError("S5", "span contamination")
    return Split(
        dev_doc=dev_doc,
        holdout_bytes=hold_bytes,
        n_dev=len(dev),
        n_holdout=len(hold),
        first_date=dates[-1],
        last_dev_date=dev[0][1] if dev else "",
        first_holdout_date=hold[-1][1] if hold else "",
        last_holdout_date=hold[0][1] if hold else "",
        keys=[(d, "holdout" if d >= cut else "dev") for _, d in keys],
    )


def _url(symbol: str) -> str:
    return (
        "https://www.alphavantage.co/query?function=TIME_SERIES_DAILY_ADJUSTED"
        f"&symbol={symbol}&outputsize=full&datatype=json&apikey="
    )


def fetch_one(symbol: str, key: str, last_call: float, log: RowWriter) -> tuple[bytes, float]:
    """One call with a second attempt on a network error; any HTTP error code stops the run."""
    url = _url(symbol)
    for attempt in (1, 2):
        wait = MIN_INTERVAL_S - (time.time() - last_call)
        if wait > 0:
            time.sleep(wait)
        last_call = time.time()
        now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with urllib.request.urlopen(url + key, timeout=120) as resp:
                body = resp.read()
                status = resp.status
        except urllib.error.HTTPError as exc:
            log.writerow([symbol, now, exc.code, 0, "", attempt, url + "REDACTED"])
            raise SplitError("S1", f"{symbol} HTTP {exc.code}") from None
        except OSError as exc:
            log.writerow([symbol, now, "NETERR:" + type(exc).__name__, 0, "", attempt, url + "REDACTED"])
            if attempt == 2:
                raise SplitError("NET", f"{symbol} network error twice") from None
            continue
        log.writerow([symbol, now, status, len(body), hashlib.sha256(body).hexdigest(), attempt, url + "REDACTED"])
        return body, last_call
    raise SplitError("NET", f"{symbol} no response")  # pragma: no cover


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        sys.stderr.write("usage: fetch_split <out_root> [SYMBOL ...]\n")
        return 2
    root = Path(args[0])
    symbols = args[1:] or SYMBOLS
    key = os.environ.get("ALPHAVANTAGE_API_KEY", "")
    if not key:
        sys.stderr.write("STOP: ALPHAVANTAGE_API_KEY is not set\n")
        return 2
    (root / "raw" / "holdout").mkdir(parents=True, exist_ok=False)
    (root / "raw" / "dev").mkdir(parents=True)
    last = 0.0
    with (
        (root / "fetch_log.csv").open("w", newline="") as flog,
        (root / "raw" / "holdout" / "MANIFEST.csv").open("w", newline="") as fman,
        (root / "raw" / "all_dates.csv").open("w", newline="") as fdates,
    ):
        log, man, dates = csv.writer(flog), csv.writer(fman), csv.writer(fdates)
        log.writerow(["symbol", "utc_time", "http_status", "bytes", "sha256_full_response", "attempt", "url_redacted"])
        man.writerow(["symbol", "holdout_rows", "first_holdout_date", "last_holdout_date"])
        dates.writerow(["symbol", "date", "partition"])
        for symbol in symbols:
            try:
                body, last = fetch_one(symbol, key, last, log)
                split = split_time_series(body)
            except SplitError as exc:
                sys.stderr.write(f"STOP {exc}\n")
                return 2
            (root / "raw" / "holdout" / f"{symbol}.bin").write_bytes(split.holdout_bytes)
            (root / "raw" / "dev" / f"{symbol}.json").write_bytes(split.dev_doc)
            man.writerow([symbol, split.n_holdout, split.first_holdout_date, split.last_holdout_date])
            dates.writerows([[symbol, d, part] for d, part in split.keys])
            sys.stdout.write(f"{symbol}: dev {split.n_dev} holdout {split.n_holdout} first {split.first_date}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
