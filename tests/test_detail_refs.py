"""Detail reference scan (`backend/detail_refs.py`): golden positives / negatives from real
(anonymized) RFI sentences, cleaning, de-dup order, sources, round windows, the 500 cap."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest

from backend import detail_refs as dr

POSITIVES = [
    ("See detail 6/S7.236 for the beam pocket.", ["6/S7.236"]),
    ("Per 17B/S7.221 and 2B2/S7.213, confirm.", ["17B/S7.221", "2B2/S7.213"]),
    ("Refer to D/S7.207.", ["D/S7.207"]),
    ("Ref: 3/A8.52.01 at grid C", ["3/A8.52.01"]),
    ("Detail 7/A0.0.0B shows", ["7/A0.0.0B"]),
    ("typo kept 17F/S.206 as written", ["17F/S.206"]),
    ("sheet 8/S9159 and 19/S9", ["8/S9159", "19/S9"]),
    ("Detail 17/ S7.303 per architect", ["17/S7.303"]),
    ("See 8/S7.200.", ["8/S7.200"]),
    ("(6/S7.236)", ["6/S7.236"]),
    ("Details 6/S7.236, 12/S7.001; 4/S-501:", ["6/S7.236", "12/S7.001", "4/S-501"]),
    ("Ref.: 5/A-501", ["5/A-501"]),
]

NEGATIVES = [
    "Received 04/28/26, due 4/28/2026.",
    "Response: N/A",
    "Contractor and/or engineer to confirm",
    "Applies to INC2/INC3 scope",
    "Provide w/ S7.2 detail",
    'Use 3/4" bolts and 1/2 inch plate',
    "See https://acc.example.com/a/S7.2 and http://x.org/6/S7.236",
    "Option A/B, s/b revised",
    "Spec 05 12 00 / 2.3",
]


@pytest.mark.parametrize("text, expected", POSITIVES)
def test_positives(text, expected):
    assert dr.find_refs(text) == expected


@pytest.mark.parametrize("text", NEGATIVES)
def test_negatives(text):
    assert dr.find_refs(text) == []


def _at(day):
    return datetime(2026, 1, day, tzinfo=timezone.utc).isoformat()


def test_scan_sources_dedupe_and_order():
    data = {
        "title": "Beam at 6/S7.236",
        "question": "<p>See 12/S7.001 and 6/S7.236</p>",
        "responses": [
            {"text": "Use 3/A8.52.01", "state": "submitted", "createdAt": _at(2)},
            {"text": "Draft 9/S1.1", "state": "draft", "createdAt": _at(3)},
        ],
        "draftResponses": [{"text": "1/S1.2"}],
        "officialResponse": "Per D/S7.207",
    }
    assert dr.scan(data) == ["6/S7.236", "12/S7.001", "3/A8.52.01", "D/S7.207"]
    assert dr.scan(data, official=False) == ["6/S7.236", "12/S7.001", "3/A8.52.01"]


def test_scan_round_window():
    data = {"title": "t 1/S1.1", "question": "",
            "responses": [{"text": "2/S2.2", "state": "submitted", "createdAt": _at(2)},
                          {"text": "3/S3.3", "state": "submitted", "createdAt": _at(10)}]}
    start = datetime(2026, 1, 5, tzinfo=timezone.utc)
    assert dr.scan(data, start=start, official=False) == ["1/S1.1", "3/S3.3"]
    assert dr.scan(data, end=start, official=False) == ["1/S1.1", "2/S2.2"]


def test_value_joins_and_caps(caplog):
    assert dr.value([]) is None
    assert dr.value(["6/S7.236", "12/S7.001"]) == "6/S7.236; 12/S7.001"
    refs = [f"{n}/S7.{n:03d}" for n in range(100)]
    with caplog.at_level(logging.WARNING):
        out = dr.value(refs)
    assert len(out) <= 500 and out.endswith(refs[out.count(";")])
    assert all(part in refs for part in out.split("; "))
    assert "cut" in caplog.text


def test_present_is_loose():
    have = dr.present("6 / s7.236, 12/S7.001 and 3/A8.52.01")
    assert dr.fold("6/S7.236") in have
    assert dr.fold("3/A8.52.01") in have
    assert dr.fold("6/S7.23") not in have
