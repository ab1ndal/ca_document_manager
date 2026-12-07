"""INC 3 log export: pure derivations of the master-sheet columns."""
from __future__ import annotations

import hashlib
import json
from datetime import date

import pytest

from backend import inc3_log as L
from backend.catalog import build_catalog
from backend.rfi_columns import parse_ts

NYA = "NYAUSER00001"
# The ids the log read before fields were found by name (UCSF).
UCSF_TRADE_PARTNER = "20860698-83f4-4cd7-9268-12a26b829820"
UCSF_CCD = "eb5a579a-543a-4241-ac84-c12be28a7d67"


def _catalog(names: dict[str, str | None]):
    """A catalog with custom fields key -> name (None = unnamed)."""
    return build_catalog("p1", "rfi", {"version": 1, "fields": [
        {"field_key": k, "origin": "custom", "name_manual": n, "value_kind": "text",
         "hidden": False} for k, n in names.items()], "options": []}, {})


# UCSF's custom field names as its catalog holds them (backups/catalog-seed-*.json).
UCSF_CATALOG = _catalog({
    UCSF_TRADE_PARTNER: "Trade Partner", UCSF_CCD: "CCD #, NMA/ACD #",
    "ba7a05f1-6973-45f6-afbd-62d30cf79979": "Increment",
    "187a59c9-0c02-4722-a779-14e01fce52b0": "CCD Status",
    "11111111-0000-4000-8000-000000000013": "13 - Trade Partner Input Required",
    "11111111-0000-4000-8000-000000000099": None})
UCSF_FIELDS = L.log_fields(UCSF_CATALOG)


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
    # the table's "Responded by NYA": the same first response, never answeredAt
    assert L.first_response_at(data, received, NYA) == parse_ts("2026-03-10T18:00:00Z")
    assert L.first_response_at(data, parse_ts("2026-04-01T00:00:00Z"), NYA) is None
    assert L.first_response_at(data, None, NYA) == parse_ts("2026-03-01T18:00:00Z")
    assert L.first_response_at(data, received, None) is None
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
                    attachment_names=["SSK-316-01.pdf"], fields=UCSF_FIELDS)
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


def _full_row() -> dict:
    return {
        "customIdentifier": "00316.1", "title": "INC 3 - Seq 15 - Beam",
        "locations": ["Level 2 › SEQ 32"], UCSF_TRADE_PARTNER: "Schuff",
        UCSF_CCD: "CCD 45, NMA 12", "dueDate": "2026-03-13T00:00:00.000Z",
        "responses": [{"createdBy": NYA, "createdAt": "2026-03-10T23:30:00.000Z",
                       "text": "[JB w/ DPOR SN, 03/10/2026] ACD required."}]}


def test_ucsf_fields_resolve_to_the_former_ids_and_output_is_unchanged():
    assert UCSF_FIELDS.trade_partner.key == UCSF_TRADE_PARTNER
    assert UCSF_FIELDS.ccd_numbers.key == UCSF_CCD
    assert UCSF_FIELDS.blank() == {}
    out = L.log_row(_full_row(), user_id=NYA, received=parse_ts("2026-03-03T05:00:00Z"),
                    attachment_names=["SSK-316-01.pdf"], fields=UCSF_FIELDS)
    assert out.pop("_blank") == {}
    assert out.pop("_rounds") == 1  # added later (one NYA response): the rest is unchanged
    # sha256 of the row the hard-coded ids gave (computed from e75a8ba's inc3_log)
    text = json.dumps(out, ensure_ascii=False)
    assert hashlib.sha256(text.encode()).hexdigest() == (
        "55f3af37358d54071457a478720a20930af5ff3e1d61afcb0edaab929fb0510c")


@pytest.mark.parametrize("name", ["trade partner", "  TRADE   partner ", "07 - Trade Partner"])
def test_field_name_match_is_folded(name):
    fields = L.log_fields(_catalog({"tp-key": name, "ccd-key": "ccd #, nma/acd #"}))
    assert fields.trade_partner.key == "tp-key" and fields.ccd_numbers.key == "ccd-key"


def test_missing_field_blanks_its_columns_and_says_why():
    fields = L.log_fields(_catalog({"other": "Trade Partner Input Required",
                                    "x": "CCD Status"}))
    assert fields.trade_partner.key is None and fields.trade_partner.problem == "missing"
    out = L.log_row(_full_row(), user_id=NYA, received=None, attachment_names=None,
                    fields=fields)
    assert out["Trade Partner"] == "" and out["CCD #"] == "" and out["NMA/ACD #"] == ""
    assert out["_blank"] == {
        "Trade Partner": 'no field named "Trade Partner" in this project',
        "CCD #": 'no field named "CCD #, NMA/ACD #" in this project',
        "NMA/ACD #": 'no field named "CCD #, NMA/ACD #" in this project'}


def test_ambiguous_field_is_not_guessed():
    fields = L.log_fields(_catalog({"a": "Trade Partner", "b": "01 - trade partner",
                                    UCSF_CCD: "CCD #, NMA/ACD #"}))
    assert fields.trade_partner.key is None and fields.trade_partner.problem == "ambiguous"
    out = L.log_row({**_full_row(), "a": "Schuff", "b": "BEI"}, user_id=NYA, received=None,
                    attachment_names=None, fields=fields)
    assert out["Trade Partner"] == ""
    assert out["_blank"] == {
        "Trade Partner": 'several fields are named "Trade Partner" in this project'}
    assert out["CCD #"] == "CCD 45"


def test_other_project_ids_found_by_name():
    fields = L.log_fields(_catalog({"tp-2": "Trade Partner", "ccd-2": "CCD #, NMA/ACD #"}))
    row = {"customIdentifier": "1", "tp-2": "Acme", "ccd-2": "CCD 9"}
    out = L.log_row(row, user_id=None, received=None, attachment_names=None, fields=fields)
    assert out["Trade Partner"] == "Acme" and out["CCD #"] == "CCD 9" and out["_blank"] == {}


def test_log_row_sparse():
    out = L.log_row({"customIdentifier": "07", "title": None}, user_id=None, received=None,
                    attachment_names=None, fields=UCSF_FIELDS)
    assert out["RFI Number"] == "7"
    assert out["RFI Rec'd"] is None and out["Returned"] is None and out["Days Held"] is None
    assert out["_suggested"] == [] and out["Trade Partner"] == ""
    assert L.pt_date(None) is None and L.calendar_date("bad") is None
    assert L.calendar_date("2026-02-30") is None
    assert L.calendar_date("2026-12-04") == date(2026, 12, 4)


def test_back_with_nya_since_rules():
    first = parse_ts("2026-03-01T00:00:00Z")
    became = parse_ts("2026-03-20T00:00:00Z")
    data = {"responses": [
        {"createdBy": NYA, "createdAt": "2026-03-05T18:00:00.000Z", "text": "a"},
        {"createdBy": NYA, "createdAt": "2026-03-10T18:00:00.000Z", "text": "b"},
        {"createdBy": "OTHER", "createdAt": "2026-03-25T18:00:00.000Z", "text": "theirs"}]}
    back = L.back_with_nya_since
    assert back(data, became, first, NYA, view_group=1) == became
    assert back(data, first, first, NYA, view_group=1) is None  # first import, not a return
    assert back(data, None, first, NYA, view_group=1) is None
    assert back({"responses": []}, became, first, NYA, view_group=1) is None  # never answered
    late = {"responses": [*data["responses"],
                          {"createdBy": NYA, "createdAt": "2026-03-21T00:00:00Z", "text": "c"}]}
    assert back(late, became, first, NYA, view_group=1) is None  # answered this round
    assert back(data, became, first, "OTHER", view_group=1) is None  # theirs after the return
    assert back(data, became, first, None, view_group=1) is None
    for group in (2, 3, None):
        assert back(data, became, first, NYA, view_group=group) is None


def test_nya_rounds_counts_responses_at_or_after_received():
    received = parse_ts("2026-03-01T00:00:00Z")
    data = {"responses": [
        {"createdBy": NYA, "createdAt": "2026-02-20T18:00:00Z", "text": "before"},
        {"createdBy": NYA, "createdAt": "2026-03-01T00:00:00Z", "text": "at"},
        {"createdBy": NYA, "createdAt": "2026-03-10T18:00:00Z", "text": "later"},
        {"createdBy": "OTHER", "createdAt": "2026-03-12T18:00:00Z", "text": "theirs"},
        {"createdBy": NYA, "createdAt": None, "text": "no time"}]}
    assert L.nya_rounds(data, received, NYA) == 2
    assert L.nya_rounds(data, None, NYA) == 3
    assert L.nya_rounds(data, received, None) == 0
    assert L.nya_rounds({}, received, NYA) == 0


def test_log_row_rounds_note():
    received = parse_ts("2026-03-01T00:00:00Z")
    once = {"customIdentifier": "1", "responses": [
        {"createdBy": NYA, "createdAt": "2026-03-02T18:00:00Z", "text": "[JB] a"}]}
    out = L.log_row(once, user_id=NYA, received=received, attachment_names=None,
                    fields=UCSF_FIELDS)
    assert out["_rounds"] == 1 and "_roundsNote" not in out
    none = L.log_row({"customIdentifier": "2"}, user_id=NYA, received=received,
                     attachment_names=None, fields=UCSF_FIELDS)
    assert none["_rounds"] == 0 and "_roundsNote" not in none
    twice = {**once, "responses": [*once["responses"], {
        "createdBy": NYA, "createdAt": "2026-03-20T18:00:00Z", "text": "[YH] b"}]}
    out = L.log_row(twice, user_id=NYA, received=received, attachment_names=None,
                    fields=UCSF_FIELDS)
    assert out["_rounds"] == 2
    assert out["_roundsNote"] == (
        "NYA answered this RFI 2 times: RFI Rec'd and Returned are from the first round, "
        "Response and Engr from the latest.")
    assert out["Returned"] == "2026-03-02" and out["Engr"] == "YH"
