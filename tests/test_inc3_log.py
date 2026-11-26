"""INC 3 log export: pure derivations of the master-sheet columns."""
from __future__ import annotations

from datetime import date

from backend import inc3_log as L
from backend.rfi_columns import parse_ts

NYA = "NYAUSER00001"


def test_columns_exact_order():
    assert L.COLUMNS == (
        "Hot RFIs", "RFI Number", "Description", "Detail Ref", "SEQ", "Trade Partner",
        "RFI Rec'd", "Due (+7 days)", "Due (ACC)", "Returned", "Days Held",
        "Critical enough to merit R&R request or Review in Schuff Record shops? (Y/N)",
        "Response", "Engr", "SSK#", "version", "Addl Notes", "Drawing / Spec Impact",
        "INFO/NMA/ACD/RFI", "CCD #", "NMA/ACD #")


def test_rfi_number():
    assert L.rfi_number("00310") == "310"
    assert L.rfi_number("00316.1") == "316.1"
    assert L.rfi_number("05887") == "5887"
    assert L.rfi_number("0") == "0"
    assert L.rfi_number("A-1") == "A-1"
    assert L.rfi_number(None) == ""


def test_engineer_initials():
    assert L.engineer_initials("[JB w/ DPOR SN, 10/09/2025] Provide...") == "JB"
    assert L.engineer_initials("[ES, NYA with DPOR EE, 10/1/2025] ok") == "ES"
    assert L.engineer_initials("<p>[ABC] text</p>") == "ABC"
    assert L.engineer_initials("[JBX1 w/] x") == ""
    assert L.engineer_initials("[Jb w/ x]") == ""
    assert L.engineer_initials("JB said [JB]") == ""
    assert L.engineer_initials(None) == ""


def test_seq_text():
    assert L.seq_text(["Level 1 › SEQ 32", "Level 2 › Seq 33", "Roof"], "Seq 15") == "32, 33"
    assert L.seq_text([], "INC 3 - Seq 34 - North Penthouse") == "34"
    assert L.seq_text(None, "SEQ 15 and SEQ 15") == "15"
    assert L.seq_text(["Unknown location"], "no sequence") == ""


def test_ssk_text():
    assert L.ssk_text(["SSK-310-01.pdf", "photo.jpg", "RFI 310 ssk2.PDF"]) == "SSK-310-01, RFI 310 ssk2"
    assert L.ssk_text([]) == "" and L.ssk_text(None) == ""


def test_suggest_type():
    assert L.suggest_type("[JB] ACD required for the beam.") == "ACD"
    assert L.suggest_type("No ACD required. See NMA 12.") == "NMA"
    assert L.suggest_type("no acd required") == ""
    assert L.suggest_type("Issue an NMA.") == "NMA"
    assert L.suggest_type("Proceed as noted.") == ""
    assert L.suggest_type("ANMAX is not a tag") == ""


def test_split_ccd():
    assert L.split_ccd("CCD 45, NMA 12") == ("CCD 45", "NMA 12")
    assert L.split_ccd("CCD 45") == ("CCD 45", "")
    assert L.split_ccd("ACD 7") == ("", "ACD 7")
    assert L.split_ccd("12; 13") == ("12", "13")
    assert L.split_ccd("1, 2, 3") == ("1, 2, 3", "")
    assert L.split_ccd(None) == ("", "")


def test_returned_and_response():
    data = {
        "answeredAt": "2026-03-20T18:00:00.000Z",
        "officialResponse": "<p>Official</p>",
        "responses": [
            {"createdBy": NYA, "createdAt": "2026-03-01T18:00:00.000Z", "text": "early"},
            {"createdBy": "OTHER", "createdAt": "2026-03-06T18:00:00.000Z", "text": "theirs"},
            {"createdBy": NYA, "createdAt": "2026-03-10T18:00:00.000Z", "text": "[JB w/ X] first"},
            {"createdBy": NYA, "createdAt": "2026-03-12T18:00:00.000Z", "text": "<b>[ES] latest</b>"},
        ],
    }
    received = parse_ts("2026-03-05T00:00:00Z")
    assert L.returned_at(data, received, NYA) == parse_ts("2026-03-10T18:00:00Z")
    assert L.returned_at(data, parse_ts("2026-04-01T00:00:00Z"), NYA) == parse_ts(
        "2026-03-20T18:00:00Z")  # no NYA response after receipt -> answeredAt
    assert L.returned_at({"responses": []}, received, NYA) is None
    assert L.response_text(data, NYA) == "[ES] latest"
    assert L.response_text(data, "NOBODY") == "Official"
    assert L.response_text({}, NYA) == ""


def test_log_row_full():
    row = {
        "customIdentifier": "00316.1",
        "title": "INC 3 - Seq 15 - Beam",
        "locations": ["Level 2 › SEQ 32"],
        "20860698-83f4-4cd7-9268-12a26b829820": "Schuff",
        "eb5a579a-543a-4241-ac84-c12be28a7d67": "CCD 45, NMA 12",
        "dueDate": "2026-03-13T00:00:00.000Z",
        "responses": [{"createdBy": NYA, "createdAt": "2026-03-10T23:30:00.000Z",
                       "text": "[JB w/ DPOR SN, 03/10/2026] ACD required."}],
    }
    # received late on 03/02 PT (03/03 UTC)
    out = L.log_row(row, user_id=NYA, received=parse_ts("2026-03-03T05:00:00Z"),
                    attachment_names=["SSK-316-01.pdf"])
    assert list(out)[:len(L.COLUMNS)] == list(L.COLUMNS)
    assert out["RFI Number"] == "316.1"
    assert out["Description"] == "INC 3 - Seq 15 - Beam"
    assert out["SEQ"] == "32"
    assert out["Trade Partner"] == "Schuff"
    assert out["RFI Rec'd"] == "2026-03-02"
    assert out["Due (+7 days)"] == "2026-03-09"
    assert out["Due (ACC)"] == "2026-03-13"
    assert out["Returned"] == "2026-03-10"
    assert out["Days Held"] == 8
    assert out["Engr"] == "JB"
    assert out["SSK#"] == "SSK-316-01"
    assert out["INFO/NMA/ACD/RFI"] == "ACD" and out["_suggested"] == ["INFO/NMA/ACD/RFI"]
    assert (out["CCD #"], out["NMA/ACD #"]) == ("CCD 45", "NMA 12")
    for blank in ("Hot RFIs", "Detail Ref", "version", "Addl Notes", "Drawing / Spec Impact",
                  "Critical enough to merit R&R request or Review in Schuff Record shops? (Y/N)"):
        assert out[blank] == ""


def test_log_row_sparse():
    out = L.log_row({"customIdentifier": "07", "title": None}, user_id=None, received=None,
                    attachment_names=None)
    assert out["RFI Number"] == "7"
    assert out["RFI Rec'd"] is None and out["Returned"] is None and out["Days Held"] is None
    assert out["_suggested"] == [] and out["Trade Partner"] == ""
    assert L.pt_date(None) is None and L.calendar_date("bad") is None
    assert L.calendar_date("2026-02-30") is None
    assert L.calendar_date("2026-12-04") == date(2026, 12, 4)
