"""Pure rules of the NYA firm list (backend/firm_rules.py)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend import firm_rules as fr


def _row(**kw):
    row = dict.fromkeys(fr.FIRM_COLS)
    row.update(id="0123456789ab", link_blocked=False, review_state="new", firm_status="active",
               source="entra", entra_state="enabled", version=1)
    row.update(kw)
    return row


def test_derive_prefers_free_project_initials():
    r = _row(given_name="Ada", surname="Example", display_name="Ada Example")
    assert fr.derive_firm_initials(r, set(), ["AEX"]) == "AEX"
    assert fr.derive_firm_initials(r, {"AEX"}, ["AEX"]) == "AE"  # taken: derived
    assert fr.derive_firm_initials(r, set(), ["ADAEXA"]) == "AE"  # longer than 4: derived
    assert fr.derive_firm_initials(r, {"AE"}, []) == "AEX"
    assert fr.derive_firm_initials(_row(display_name="Room"), set(), []) == "R"
    assert fr.derive_firm_initials(_row(), set(), []) == ""  # nothing to derive from


def test_firm_view_never_carries_the_object_id():
    r = _row(entra_oid="abcdef01-0000-4000-8000-000000000001", link_candidate_oid="x",
             display_name="Ada Example", given_name="Ada", surname="Example",
             upn="ada@nyase.com", email="ada@nyase.com", initials="AE")
    v = fr.firm_view(r, ["AE"], [], frozenset())
    assert v["linked"] is True and v["linkCheck"] is True
    assert "abcdef01" not in str(v) and v["name"] == "Ada Example"
    assert v["suggestion"] is None
    assert fr.firm_view(r, [], [], frozenset({"other.com"}))["suggestion"] == {
        "code": "outside_domains"}


@pytest.mark.parametrize("changes", [
    [{"id": "a", "state": "kept"}],
    [{"id": "a", "state": "nope", "version": 1}],
    [{"id": "", "state": "kept", "version": 1}],
    [{"id": "a", "state": "kept", "version": True}],
    [{"id": "a", "state": "kept", "version": 1}, {"id": "a", "state": "new", "version": 1}],
    ["a"],
])
def test_check_review_changes_refuses(changes):
    with pytest.raises(ValueError):
        fr.check_review_changes(changes)


def test_check_review_changes_sorted_and_capped():
    got = fr.check_review_changes([{"id": "b", "state": "kept", "version": 1},
                                   {"id": "a", "state": "excluded", "version": 2}])
    assert [c["id"] for c in got] == ["a", "b"]
    with pytest.raises(ValueError):
        fr.check_review_changes([{"id": str(i), "state": "kept", "version": 1}
                                 for i in range(2001)])


def test_seen_cutoff_is_pacific_midnight():
    now = datetime(2026, 12, 6, 7, 30, tzinfo=timezone.utc)  # 23:30 Pacific on the 5th
    assert fr.seen_cutoff(now) == datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)


def test_pick_match_prefers_current_rows(caplog):
    left = _row(id="a", firm_status="left")
    cur = _row(id="b")
    missing = _row(id="c", entra_state="missing")
    assert fr.pick_match([left, cur], with_oid=False) == "b"
    assert fr.pick_match([missing, cur], with_oid=False) == "b"
    assert fr.pick_match([left, cur], with_oid=True) is None
    assert fr.pick_match([cur, _row(id="d")], with_oid=False) is None
    assert "candidates=2" in caplog.text
    assert fr.pick_match([], with_oid=False) is None


def test_entra_values_maps_mail_and_blanks():
    assert fr.entra_values({"mail": "a@x.com", "job_title": ""}) == {"email": "a@x.com",
                                                                     "job_title": None}


def test_every_firm_audit_literal_is_listed():
    """The firm writers record actions through a local helper the admin portal's label scan
    cannot see: every firm action literal in the stores must be in `AUDIT_ACTIONS`."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    found = set()
    for path in (root / "backend" / "pg_store.py", root / "tests" / "fakes.py",
                 root / "backend" / "firm_rules.py"):
        found |= set(re.findall(r'"(firm_(?:person|directory)_[a-z_]+)"', path.read_text(
            encoding="utf-8")))
    assert found - {"firm_person_id"} == set(fr.AUDIT_ACTIONS)  # the column name aside
    assert set(fr.REVIEW_AUDIT.values()) | {a for _, a in fr.STATE_AUDIT} <= set(
        fr.AUDIT_ACTIONS)
