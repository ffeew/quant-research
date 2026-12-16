from __future__ import annotations

import csv
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from quant_research.data.pipelines import sp500_gics_freeze as m


@pytest.fixture(autouse=True)
def _contact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(m.CONTACT_ENV, "research-contact@example.com")


SCRIPT = Path(m.__file__)

SECTORS = list(m.PREREG_SECTORS)
SHARE_CLASSES: list[tuple[Any, ...]] = [
    ("GOOG", "Alphabet Inc. (Class C)", "Communication Services", "Interactive Media & Services", 1652044),
    ("GOOGL", "Alphabet Inc. (Class A)", "Communication Services", "Interactive Media & Services", 1652044),
    ("FOX", "Fox Corporation (Class B)", "Communication Services", "Movies & Entertainment", 1754301),
    ("FOXA", "Fox Corporation (Class A)", "Communication Services", "Movies & Entertainment", 1754301),
    ("NWS", "News Corp (Class B)", "Communication Services", "Publishing", 1564708),
    ("NWSA", "News Corp (Class A)", "Communication Services", "Publishing", 1564708),
]


def _row(symbol, security, sector, sub, cik) -> str:
    cik_s = f"{int(cik):010d}"
    return (
        "<tr>"
        f"<td>{symbol}</td><td>{security}</td><td>{sector}</td><td>{sub}</td>"
        f"<td>x</td><td>x</td><td>{cik_s}</td><td>x</td></tr>"
    )


def build_html(n: int = 500, revision_id: str = "123456789", extra_sector=None, dup_symbol=False, bad_cik=False) -> str:
    rows: list[tuple[Any, ...]] = list(SHARE_CLASSES)
    used = {r[0] for r in rows}
    i = 0
    while len(rows) < n:
        symbol = f"S{i:03d}"
        if symbol in used:
            i += 1
            continue
        sector = extra_sector if (extra_sector and len(rows) == n - 1) else SECTORS[i % 11]
        cik = 2000000 + i
        if bad_cik and len(rows) == n - 1:
            rows.append((symbol, f"Co {symbol}", sector, "Sub", "NOTANUMBER"))
        else:
            rows.append((symbol, f"Co {symbol}", sector, "Sub Industry", cik))
        used.add(symbol)
        i += 1
    if dup_symbol and n >= 2:
        last = list(rows[-1])
        last[0] = rows[0][0]
        rows[-1] = tuple(last)
    parts = []
    for idx, r in enumerate(rows):
        if bad_cik and idx == len(rows) - 1:
            parts.append(
                f"<tr><td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>{r[3]}</td>"
                "<td>x</td><td>x</td><td>12A45</td><td>x</td></tr>"
            )
        else:
            parts.append(_row(*r))
    body = "\n".join(parts)
    return f"""<!DOCTYPE html>
<html><body>
<p>Revision wgRevisionId {revision_id} oldid={revision_id}</p>
<table class="wikitable sortable" id="constituents">
<tr><th>Symbol</th><th>Security</th><th>GICS Sector</th><th>GICS Sub-Industry</th>
<th>Headquarters Location</th><th>Date added</th><th>CIK</th><th>Founded</th></tr>
{body}
</table></body></html>
"""


def _write_html(tmp_path: Path, html: str, name: str = "snap.html") -> Path:
    path = tmp_path / name
    path.write_text(html, encoding="utf-8")
    return path


def _rev(revid: str, ts: str) -> dict[str, Any]:
    return {"revid": int(revid) if str(revid).isdigit() else revid, "timestamp": ts}


def _query_body(revisions: list[dict[str, Any]]) -> str:
    return json.dumps({"query": {"pages": [{"title": m.WIKI_TITLE, "revisions": revisions}]}})


def _parse_body(html: str, oldid: str) -> str:
    return json.dumps({"parse": {"oldid": int(oldid), "text": html}})


def test_happy_path_500_rows(tmp_path: Path) -> None:
    snap = _write_html(tmp_path, build_html(500, revision_id="987654321"))
    receipt = m.run_freeze(
        html_path=snap,
        revision_id="987654321",
        out_root=tmp_path / "out",
        script_path=SCRIPT,
    )
    assert receipt["status"] == "PASS"
    assert receipt["n_rows"] == 500
    assert receipt["n_multiclass_issuers"] == 3
    assert receipt["primary_symbol_rule"] == "shortest symbol, then lexicographic"
    with (tmp_path / "out" / "ALIAS.tsv").open() as handle:
        aliases = list(csv.DictReader(handle, delimiter="\t"))
    by = {a["cik"]: a for a in aliases}
    assert by["0001652044"]["primary_symbol"] == "GOOG"


def test_selects_last_at_or_before_cutoff() -> None:
    revisions = [
        _rev("100", "2026-11-30T20:00:00Z"),
        _rev("200", "2026-11-30T20:59:59Z"),
        _rev("300", "2026-11-30T21:00:00Z"),  # last at or before
        _rev("400", "2026-11-30T21:00:01Z"),
        _rev("500", "2026-11-30T22:00:00Z"),
    ]
    chosen = m.pick_last_revision_at_or_before_close(revisions)
    assert chosen["revid"] == "300"
    assert chosen["timestamp"] == m.CLOSE_UTC


def test_revision_exactly_at_cutoff_accepted() -> None:
    chosen = m.pick_last_revision_at_or_before_close([_rev("300", "2026-11-30T21:00:00Z")])
    assert chosen["revid"] == "300"
    assert chosen["timestamp"] == m.CLOSE_UTC
    official = m.pick_last_revision_at_or_before_close(
        [_rev("300", "2026-11-30T21:00:00Z")],
        official_result=True,
    )
    assert official["revid"] == "300"


def test_revision_one_second_after_cutoff_refused() -> None:
    after = [_rev("400", "2026-11-30T21:00:01Z")]
    with pytest.raises(m.StopError) as exc:
        m.pick_last_revision_at_or_before_close(after)
    assert exc.value.code == "STOP_LATER_REVISION"
    with pytest.raises(m.StopError) as exc:
        m.pick_last_revision_at_or_before_close(after, official_result=True)
    assert exc.value.code == "STOP_LATER_REVISION"


def test_fetch_last_revision_at_or_before_close(tmp_path: Path) -> None:
    html = build_html(500, revision_id="555000300")
    # Official query is rvdir=older, rvlimit=1: the last revision at or before close.
    older = _query_body([_rev("555000300", "2026-11-30T21:00:00Z")])
    transport = m.FixtureTransport(
        {
            "revisions_older": older,
            "parse": _parse_body(html, "555000300"),
        }
    )
    after = lambda: datetime(2026, 11, 30, 22, 0, tzinfo=UTC)
    receipt = m.run_fetch_freeze(
        out_root=tmp_path / "out",
        transport=transport,
        script_path=SCRIPT,
        clock=after,
    )
    assert receipt["status"] == "PASS"
    assert receipt["fetched"] is True
    assert receipt["revision_id"] == "555000300"
    assert receipt["oldid"] == "555000300"
    assert receipt["revision_timestamp_utc"] == "2026-11-30T21:00:00Z"
    assert receipt["use"] == "forward snapshot only"
    assert receipt["selection_rule"] == "last revision at or before 2026-11-30T21:00:00Z"
    assert (tmp_path / "out" / "wikipedia_snapshot.html").is_file()
    assert (tmp_path / "out" / "FETCH_RECEIPT.json").is_file()
    assert receipt["html_sha256"] == m.file_sha256(tmp_path / "out" / "wikipedia_snapshot.html")
    assert receipt["raw_sha256"] == receipt["html_sha256"]
    assert receipt["n_rows"] == 500
    fetch_rec = __import__("json").loads((tmp_path / "out" / "FETCH_RECEIPT.json").read_text())
    assert fetch_rec["selection_rule"] == receipt["selection_rule"]
    assert fetch_rec["oldid"] == "555000300"


def test_before_close_refused(tmp_path: Path) -> None:
    transport = m.FixtureTransport(
        {
            "revisions_older": _query_body([_rev("1", "2026-11-30T21:00:00Z")]),
            "parse": _parse_body(build_html(500, "1"), "1"),
        }
    )
    before = lambda: datetime(2026, 11, 30, 20, 59, tzinfo=UTC)
    with pytest.raises(m.StopError) as exc:
        m.run_fetch_freeze(
            out_root=tmp_path / "out",
            transport=transport,
            script_path=SCRIPT,
            clock=before,
        )
    assert exc.value.code == "STOP_BEFORE_CLOSE"
    assert not (tmp_path / "out").exists()


def test_row_count_and_sectors_and_dup(tmp_path: Path) -> None:
    with pytest.raises(m.StopError) as exc:
        m.run_freeze(
            html_path=_write_html(tmp_path, build_html(10)),
            revision_id="123456789",
            out_root=tmp_path / "a",
            script_path=SCRIPT,
        )
    assert exc.value.code == "STOP_ROW_COUNT"
    with pytest.raises(m.StopError) as exc:
        m.run_freeze(
            html_path=_write_html(tmp_path, build_html(500, extra_sector="Telecommunications"), "b.html"),
            revision_id="123456789",
            out_root=tmp_path / "b",
            script_path=SCRIPT,
        )
    assert exc.value.code == "STOP_SECTORS"
    with pytest.raises(m.StopError) as exc:
        m.run_freeze(
            html_path=_write_html(tmp_path, build_html(500, dup_symbol=True), "c.html"),
            revision_id="123456789",
            out_root=tmp_path / "c",
            script_path=SCRIPT,
        )
    assert exc.value.code == "STOP_DUP_SYMBOL"


def test_source_clean() -> None:
    src = SCRIPT.read_text(encoding="utf-8")
    assert "/dev/fd" not in src
    assert "<(" not in src
    assert "/proc" not in src
    assert re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", src) is None, "no address is hard-coded"
    assert m.CONTACT_ENV == "QR_CONTACT_EMAIL"
    assert m.SELECTION_RULE == "last revision at or before 2026-11-30T21:00:00Z"


def _write_receipt(tmp_path: Path, html_path: Path, oldid: str, name: str = "FETCH_RECEIPT.json") -> Path:
    import hashlib

    sha = hashlib.sha256(html_path.read_bytes()).hexdigest()
    path = tmp_path / name
    path.write_text(
        __import__("json").dumps(
            {
                "oldid": oldid,
                "revision_id": oldid,
                "revision_timestamp_utc": "2026-11-30T21:05:00Z",
                "raw_sha256": sha,
                "html_sha256": sha,
                "use": m.FORWARD_SNAPSHOT,
                "n_fetches": 1,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def test_parse_mode_verifies_receipt_sha(tmp_path: Path) -> None:
    snap = _write_html(tmp_path, build_html(500, revision_id="987654321"))
    receipt_path = _write_receipt(tmp_path, snap, "987654321")
    receipt = m.run_freeze(
        html_path=snap,
        revision_id="987654321",
        out_root=tmp_path / "out",
        script_path=SCRIPT,
        fetch_receipt_path=receipt_path,
        require_fetch_receipt=True,
    )
    assert receipt["status"] == "PASS"
    assert receipt["use"] == "forward snapshot only"
    assert receipt["oldid"] == "987654321"
    assert receipt["raw_sha256"] == m.file_sha256(snap)


def test_saved_html_sha_mismatch_stops(tmp_path: Path) -> None:
    snap = _write_html(tmp_path, build_html(500, revision_id="987654321"))
    receipt_path = _write_receipt(tmp_path, snap, "987654321")
    # Change the saved HTML after the receipt was written.
    snap.write_text(snap.read_text(encoding="utf-8") + "<!-- edited -->\n", encoding="utf-8")
    with pytest.raises(m.StopError) as exc:
        m.run_freeze(
            html_path=snap,
            revision_id="987654321",
            out_root=tmp_path / "out",
            script_path=SCRIPT,
            fetch_receipt_path=receipt_path,
            require_fetch_receipt=True,
        )
    assert exc.value.code == "STOP_SHA_MISMATCH"
    assert not (tmp_path / "out").exists()


def test_second_fetch_is_refused(tmp_path: Path) -> None:
    html = build_html(500, revision_id="555000111")
    transport = m.FixtureTransport(
        {
            "revisions_older": _query_body([_rev("555000111", "2026-11-30T21:00:00Z")]),
            "parse": _parse_body(html, "555000111"),
        }
    )
    after = lambda: datetime(2026, 11, 30, 22, 0, tzinfo=UTC)
    first = m.run_fetch_freeze(
        out_root=tmp_path / "out",
        transport=transport,
        script_path=SCRIPT,
        clock=after,
    )
    assert first["use"] == "forward snapshot only"
    assert (tmp_path / "out" / "FETCH_RECEIPT.json").is_file()
    assert first["oldid"] == "555000111"
    assert first["raw_sha256"] == first["html_sha256"]

    class Boom(m.Transport):
        def get(self, *a, **k):
            raise AssertionError("second fetch must not call the transport")

    with pytest.raises(m.StopError) as exc:
        m.run_fetch_freeze(
            out_root=tmp_path / "out",
            transport=Boom(),
            script_path=SCRIPT,
            clock=after,
        )
    assert exc.value.code == "STOP_ALREADY_FETCHED"
    # Receipt alone, even if the intended out root is new, also stops.
    with pytest.raises(m.StopError) as exc:
        m.check_not_already_fetched(tmp_path / "other", tmp_path / "out" / "FETCH_RECEIPT.json")
    assert exc.value.code == "STOP_ALREADY_FETCHED"


def test_fetch_needs_a_contact_address(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(m.CONTACT_ENV, raising=False)
    transport = m.FixtureTransport(
        {
            "revisions_older": _query_body([_rev("1", "2026-11-30T21:00:00Z")]),
            "parse": _parse_body(build_html(500, "1"), "1"),
        }
    )
    with pytest.raises(m.StopError) as exc:
        m.run_fetch_freeze(
            out_root=tmp_path / "out",
            transport=transport,
            script_path=SCRIPT,
            clock=lambda: datetime(2026, 11, 30, 22, 0, tzinfo=UTC),
        )
    assert exc.value.code == "STOP_NO_CONTACT"
    assert not (tmp_path / "out").exists()
