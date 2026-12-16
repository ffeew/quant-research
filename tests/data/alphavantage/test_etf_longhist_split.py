"""Byte-level holdout split of an Alpha Vantage daily series (synthetic responses)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from quant_research.data.alphavantage.etf_longhist import fetch_split as fs


def _body(dates: list[str]) -> bytes:
    entries = ",\n".join(
        f'        "{d}": {{"1. open": "1.0", "2. high": "2.0", "3. low": "0.5", "4. close": "1.5"}}' for d in dates
    )
    return (
        '{\n    "Meta Data": {"2. Symbol": "SYN"},\n    "Time Series (Daily)": {\n' + entries + "\n    }\n}"
    ).encode()


DATES = ["2022-04-01", "2022-03-30", "2022-03-29", "2022-03-28", "2020-01-02"]


def test_split_counts_and_partitions() -> None:
    split = fs.split_time_series(_body(DATES))
    assert (split.n_dev, split.n_holdout) == (3, 2)
    assert split.first_date == "2020-01-02"
    assert split.last_dev_date == "2022-03-29"
    assert (split.first_holdout_date, split.last_holdout_date) == ("2022-03-30", "2022-04-01")
    assert dict(split.keys)["2022-03-30"] == "holdout"
    assert dict(split.keys)["2022-03-29"] == "dev"


def test_dev_document_has_no_holdout_dates() -> None:
    split = fs.split_time_series(_body(DATES))
    decoded = json.loads(split.dev_doc)
    assert sorted(decoded["Time Series (Daily)"]) == ["2020-01-02", "2022-03-28", "2022-03-29"]
    assert b"2022-03-30" not in split.dev_doc
    assert b"2022-04-01" not in split.dev_doc
    assert b"Time Series" not in split.holdout_bytes


def test_all_holdout_series_leaves_an_empty_dev_document() -> None:
    split = fs.split_time_series(_body(["2022-05-02", "2022-04-01"]))
    assert split.n_dev == 0
    assert json.loads(split.dev_doc)["Time Series (Daily)"] == {}


@pytest.mark.parametrize("first_key", ["Error Message", "Information", "Note"])
def test_vendor_error_bodies_stop(first_key: str) -> None:
    body = json.dumps({first_key: "limit"}).encode()
    with pytest.raises(fs.SplitError) as exc:
        fs.split_time_series(body)
    assert exc.value.code == "S1"


def test_unsorted_or_duplicate_keys_stop() -> None:
    with pytest.raises(fs.SplitError) as exc:
        fs.split_time_series(_body(["2022-03-28", "2022-03-29"]))
    assert exc.value.code == "S5"
    with pytest.raises(fs.SplitError):
        fs.split_time_series(_body(["2022-03-29", "2022-03-29"]))


def test_main_needs_a_key_and_a_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert fs.main([]) == 2
    monkeypatch.delenv("ALPHAVANTAGE_API_KEY", raising=False)
    assert fs.main([str(tmp_path / "out")]) == 2
    assert "ALPHAVANTAGE_API_KEY" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
