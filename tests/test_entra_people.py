"""Pure Entra mapping and refresh plan (backend/entra_people.py). Fixtures hold invented people only."""
from __future__ import annotations

import json
import random
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend import entra_people as ep
from backend.entra_people import CsvFormatError, EntraUser, FirmRow

DATA = Path(__file__).parent / "data"
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _oid(n: int) -> str:
    return f"0a1b2c3d-0000-4000-8000-{n:012d}"


def _user(n: int, upn: str = "", *, mail: str = "", name: str = "", enabled: bool | None = True,
          created: datetime | None = None, **kw) -> EntraUser:
    upn = upn or f"user{n}@example-test.com"
    given, _, surname = (name or f"User {n}").partition(" ")
    base = dict(oid=_oid(n), upn=upn, mail=mail, display_name=name or f"User {n}", given_name=given,
                surname=surname, job_title="", department="", account_enabled=enabled,
                user_type="Member", created_at=created)
    base.update(kw)
    return EntraUser(**base)


def _row(rid: str, oid: int | None = None, upn: str = "", *, mail: str = "", name: str = "",
         state: str = "enabled", **kw) -> FirmRow:
    given, _, surname = (name or f"Row {rid}").partition(" ")
    base = dict(id=rid, oid=_oid(oid) if oid is not None else None, upn=upn, mail=mail,
                display_name=name or f"Row {rid}", given_name=given, surname=surname,
                job_title="", department="", entra_state=state, source="entra",
                oid_source="graph" if oid is not None else None)
    base.update(kw)
    return FirmRow(**base)


def _graph_pages() -> list[dict]:
    return [json.loads((DATA / name).read_text(encoding="utf-8"))
            for name in ("entra_users_page1.json", "entra_users_page2.json")]


# --- Graph mapping -------------------------------------------------------------------------------

def test_graph_select_has_no_filter():
    assert "accountEnabled" in ep.GRAPH_SELECT and "createdDateTime" in ep.GRAPH_SELECT
    assert ep.GRAPH_PAGE_SIZE == 999
    assert not hasattr(ep, "GRAPH_FILTER")  # R2.3: guests are dropped client-side only


def test_from_graph_lowercases_and_caps():
    obj = _graph_pages()[0]["value"][0]
    user, reason = ep.from_graph(obj)
    assert reason is None
    assert user.oid == _oid(1)  # the fixture's upper-case GUID is lower-cased
    assert user.upn == "ada.example@example-test.com" and user.mail == "ada.example@example-test.com"
    assert (user.display_name, user.given_name, user.surname) == ("Ada Example", "Ada", "Example")
    assert user.account_enabled is True and user.user_type == "Member"
    assert user.created_at == datetime(2019, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
    long = dict(obj, displayName="x" * 500, jobTitle=" y " * 200)
    user, _ = ep.from_graph(long)
    assert len(user.display_name) == 200 and len(user.job_title) <= 200
    assert ep.from_graph(dict(obj, accountEnabled=None))[0].account_enabled is None


def test_from_graph_refuses_guest_and_missing_id():
    page1, page2 = _graph_pages()
    assert ep.from_graph(page1["value"][2]) == (None, "guest")
    assert ep.from_graph(dict(page1["value"][0], userType="Member",
                              userPrincipalName="x_y.com#EXT#@t.onmicrosoft.com")) == (None, "guest")
    assert ep.from_graph(page2["value"][2]) == (None, "no_id")
    assert ep.from_graph(dict(page1["value"][0], id="not-a-guid")) == (None, "no_id")
    assert ep.from_graph(dict(page1["value"][0], userPrincipalName="")) == (None, "no_upn")
    assert ep.from_graph("nonsense") == (None, "no_id")


def test_from_graph_null_user_type_is_member():
    user, reason = ep.from_graph(_graph_pages()[1]["value"][1])
    assert reason is None and user.upn == "dee.nulltype@example-test.com"
    assert user.created_at is None


# --- CSV -----------------------------------------------------------------------------------------

def test_csv_parses_download_users_headers():
    res = ep.parse_users_csv((DATA / "entra_users_download.csv").read_bytes())
    by_oid = {u.oid: u for u in res.users}
    assert set(by_oid) == {_oid(1), _oid(2), _oid(4)}
    ada = by_oid[_oid(1)]
    assert (ada.upn, ada.display_name, ada.given_name, ada.surname, ada.job_title,
            ada.department, ada.account_enabled) == (
        "ada.example@example-test.com", "Ada Example", "Ada", "Example", "Engineer", "Structures",
        True)
    assert by_oid[_oid(4)].account_enabled is False
    assert sorted(res.skipped) == [(5, "guest"), (7, "bad_object_id"), (8, "duplicate"),
                                   (9, "no_upn")]
    assert res.warnings == []
    assert "oid" in res.fields and "job_title" in res.fields


def test_csv_spaced_preview_headers():
    data = ("Object ID,User principal name,Display name,First name,Last name,Email,"
            "Block sign in,User type [userType]\n"
            f"{_oid(9)},Zed.Test@Example-Test.com,Zed Test,Zed,Test,zed@example-test.com,Yes,Member\n"
            ).encode()
    res = ep.parse_users_csv(data)
    [zed] = res.users
    assert (zed.oid, zed.upn, zed.given_name, zed.surname, zed.mail) == (
        _oid(9), "zed.test@example-test.com", "Zed", "Test", "zed@example-test.com")
    assert zed.account_enabled is False  # "Block sign in: Yes" = disabled


def test_csv_ignores_and_lists_other_columns():
    raw = (DATA / "entra_users_download.csv").read_bytes()
    res = ep.parse_users_csv(raw)
    assert res.ignored_columns == ["objectType", "telephoneNumber", "streetAddress", "city"]
    for u in res.users:
        values = repr(u)
        assert "555" not in values and "Test Street" not in values and "Testville" not in values


def test_csv_missing_columns_named():
    with pytest.raises(CsvFormatError) as e:
        ep.parse_users_csv(b"Display name,Email\nAda,ada@example-test.com\n")
    assert e.value.code == "missing_columns"
    assert e.value.columns == ["Object ID", "User principal name"]
    assert e.value.found == ["Display name", "Email"]
    with pytest.raises(CsvFormatError) as e:
        ep.parse_users_csv(b"")
    assert e.value.code == "missing_columns"


def test_csv_bom_and_version_line():
    body = f"objectId,userPrincipalName,accountEnabled\r\n{_oid(1)},a@example-test.com,True\r\n"
    for prefix in ("", "﻿", "﻿version:v1.0\r\n", "version:v1.0\n"):
        res = ep.parse_users_csv((prefix + body).encode("utf-8"))
        assert [u.upn for u in res.users] == ["a@example-test.com"], prefix
    with pytest.raises(CsvFormatError) as e:
        ep.parse_users_csv(b"objectId,userPrincipalName\n\xff\xfe,\x80\n")
    assert e.value.code == "bad_encoding"


@pytest.mark.parametrize("header, value, expected", [
    ("Block sign in", "Yes", False), ("Block sign in", "No", True),
    ("blockSignIn", "True", False), ("blockSignIn", "false", True),
    ("accountEnabled", "TRUE", True), ("accountEnabled", "No", False),
    ("accountEnabled", "", None), ("accountEnabled", "maybe", None),
])
def test_csv_block_sign_in_inverted(header, value, expected):
    data = f"objectId,userPrincipalName,{header}\n{_oid(1)},a@example-test.com,{value}\n".encode()
    assert ep.parse_users_csv(data).users[0].account_enabled is expected


def test_csv_no_account_enabled_warning():
    data = f"objectId,userPrincipalName\n{_oid(1)},a@example-test.com\n".encode()
    res = ep.parse_users_csv(data)
    assert res.warnings == ["no_account_enabled"]
    assert res.users[0].account_enabled is None


def test_csv_too_large():
    with pytest.raises(CsvFormatError) as e:
        ep.parse_users_csv(b"x" * 101, max_bytes=100)
    assert e.value.code == "too_large"
    rows = "".join(f"{_oid(i)},u{i}@example-test.com\n" for i in range(1, 5))
    with pytest.raises(CsvFormatError) as e:
        ep.parse_users_csv(("objectId,userPrincipalName\n" + rows).encode(), max_rows=3)
    assert e.value.code == "too_large"


# --- review suggestions --------------------------------------------------------------------------

@pytest.mark.parametrize("kw, domains, expected", [
    ({}, frozenset(), None),
    ({"given_name": "", "surname": "", "display_name": "Conference Room 3"}, frozenset(),
     ("leave_out", "no_person_name")),
    ({"account_enabled": False}, frozenset(), ("leave_out", "disabled")),
    ({"account_enabled": None}, frozenset(), None),
    ({}, frozenset({"nya-test.com"}), ("leave_out", "outside_domains")),
    ({"mail": "u@nya-test.com"}, frozenset({"nya-test.com"}), None),
    ({}, frozenset({"example-test.com"}), None),
])
def test_suggest_review_codes(kw, domains, expected):
    assert ep.suggest_review(_user(1, **kw), domains=domains) == expected


# --- refresh plan --------------------------------------------------------------------------------

def _plan(existing, users, *, complete=True, **kw):
    return ep.plan_refresh(existing, users, complete=complete, domains=frozenset(), **kw)


def test_plan_matches_by_oid_first():
    rows = [_row("r1", 1, "old@example-test.com"), _row("r2", None, "user1@example-test.com")]
    plan = _plan(rows, [_user(1)])
    assert plan.links == [] and plan.adds == []
    assert plan.updates == [("r1", {"upn": "user1@example-test.com", "display_name": "User 1",
                                    "given_name": "User", "surname": "1"})]
    assert plan.seen_oids == [_oid(1)]


def test_plan_links_by_upn_only_without_oid():
    rows = [_row("r1", None, "user1@example-test.com", name="User 1")]
    plan = _plan(rows, [_user(1)])
    assert plan.links == [("r1", _user(1))] and plan.adds == []
    rows = [_row("r1", None, "", mail="m1@example-test.com", name="User 1")]
    plan = _plan(rows, [_user(1, mail="m1@example-test.com")])
    assert [rid for rid, _ in plan.links] == ["r1"]


def test_plan_upn_reuse_never_links_to_row_with_other_oid():
    rows = [_row("r1", 1, "x@example-test.com")]
    plan = _plan(rows, [_user(2, "x@example-test.com")], complete=False)
    assert plan.links == [] and [u.oid for u in plan.adds] == [_oid(2)]


def test_plan_ambiguous_link_skips_user():
    rows = [_row("r1", None, "x@example-test.com"), _row("r2", None, "", mail="x@example-test.com")]
    plan = _plan(rows, [_user(1, "x@example-test.com")])
    assert plan.links == [] and plan.adds == [] and [u.oid for u in plan.ambiguous] == [_oid(1)]
    assert "ambiguous_link" in plan.warnings


def test_plan_row_claimed_twice_is_ambiguous():
    rows = [_row("r1", None, "a@example-test.com", mail="b@example-test.com")]
    users = [_user(1, "a@example-test.com"), _user(2, "z@example-test.com", mail="b@example-test.com")]
    plan = _plan(rows, users)
    assert plan.links == [] and plan.adds == []
    assert sorted(u.oid for u in plan.ambiguous) == [_oid(1), _oid(2)]
    assert plan.warnings == ["ambiguous_link"]


@pytest.mark.parametrize("left", [{"firm_status": "left"}, {"review_state": "excluded"}])
def test_plan_never_links_new_oid_to_left_row(left):
    rows = [_row("r1", None, "x@example-test.com", **left)]
    plan = _plan(rows, [_user(7, "x@example-test.com")])
    assert plan.links == []
    assert [u.oid for u in plan.adds] == [_oid(7)]


@pytest.mark.parametrize("left", [{"firm_status": "left"}, {"review_state": "excluded"}])
def test_plan_upn_reuse_after_left_is_ambiguous(left):
    """R2.3 / R3.1(a): the new hire is added "To review" with `upn_reused`; the old oid-less row is
    blocked from email matching (its only change)."""
    rows = [_row("r1", None, "x@example-test.com", **left)]
    plan = _plan(rows, [_user(7, "x@example-test.com")])
    assert "upn_reused" in plan.warnings
    assert plan.blocks == [("r1", _oid(7))]
    assert plan.updates == [] and plan.states == {}
    # already blocked: added again only if still unlisted by oid, never re-blocked
    rows = [_row("r1", None, "x@example-test.com", link_blocked=True, **left)]
    plan = _plan(rows, [_user(7, "x@example-test.com")])
    assert plan.blocks == [] and [u.oid for u in plan.adds] == [_oid(7)]


def test_plan_link_blocked_row_never_linked():
    rows = [_row("r1", None, "x@example-test.com", link_blocked=True)]
    plan = _plan(rows, [_user(7, "x@example-test.com")])
    assert plan.links == [] and [u.oid for u in plan.adds] == [_oid(7)]
    assert plan.warnings == [] and plan.blocks == []


def test_plan_link_refused_when_entra_created_after_row():
    rows = [_row("r1", None, "x@example-test.com", created_at=T0)]
    late = _user(7, "x@example-test.com", created=T0 + timedelta(days=2))
    plan = _plan(rows, [late])
    assert plan.links == [] and plan.adds == [] and plan.ambiguous == [late]
    assert plan.link_candidates == [("r1", _oid(7))]
    assert plan.warnings == ["upn_reused_candidate"]
    # within a day, or either time unknown -> linked
    for created, row_created in ((T0 + timedelta(hours=20), T0), (None, T0),
                                 (T0 + timedelta(days=9), None)):
        rows = [_row("r1", None, "x@example-test.com", created_at=row_created)]
        plan = _plan(rows, [_user(7, "x@example-test.com", created=created)])
        assert [rid for rid, _ in plan.links] == ["r1"]


def test_plan_updates_entra_fields_only():
    row = _row("r1", 1, "user1@example-test.com", name="User 1", job_title="Old",
               firm_status="inactive", review_state="kept")
    user = _user(1, job_title="New", department="Ops")
    plan = _plan([row], [user])
    assert plan.updates == [("r1", {"job_title": "New", "department": "Ops"})]
    for _, changes in plan.updates:
        assert set(changes) <= set(ep.ENTRA_FIELDS)
    assert set(ep.ENTRA_FIELDS) == {"display_name", "given_name", "surname", "upn", "mail",
                                    "job_title", "department"}
    # a CSV without a department column never blanks the stored department
    row = _row("r1", 1, "user1@example-test.com", name="User 1", department="Ops")
    plan = _plan([row], [_user(1)], complete=False, source="csv",
                 fields=frozenset({"oid", "upn", "display_name", "given_name", "surname"}))
    assert plan.updates == []


def test_plan_disabled_enabled_missing_back():
    rows = [
        _row("r1", 1, "user1@example-test.com", name="User 1", state="enabled"),
        _row("r2", 2, "user2@example-test.com", name="User 2", state="disabled"),
        _row("r3", 3, "user3@example-test.com", name="User 3", state="missing"),
        _row("r4", 4, "user4@example-test.com", name="User 4", state="enabled"),
        _row("r5", 5, "user5@example-test.com", name="User 5", state="missing"),
        _row("r6", 6, "user6@example-test.com", name="User 6", state="unknown"),
    ] + [_row(f"z{i}", 100 + i, f"user{100 + i}@example-test.com", name=f"User {100 + i}")
         for i in range(10)]
    users = [_user(1, enabled=False), _user(2, enabled=True), _user(3, enabled=True),
             _user(6, enabled=True)] + [_user(100 + i) for i in range(10)]
    plan = _plan(rows, users)
    assert plan.disabled == ["r1"] and plan.enabled == ["r2"] and plan.back == ["r3"]
    assert plan.missing == ["r4"]  # r5 is already missing
    assert plan.states == {"r1": "disabled", "r2": "enabled", "r3": "enabled", "r4": "missing",
                           "r6": "enabled"}


def test_plan_partial_list_marks_nobody_missing():
    rows = [_row("r1", 1, "user1@example-test.com", name="User 1")]
    plan = _plan(rows, [], complete=False)
    assert plan.missing == [] and plan.states == {}


def test_plan_missing_guard():
    rows = [_row(f"r{i}", i, f"user{i}@example-test.com", name=f"User {i}") for i in range(10)]
    plan = _plan(rows, [_user(i) for i in range(4)])  # 6 of 10 missing (60 %)
    assert plan.missing == [] and "missing_guard" in plan.warnings
    assert all(v != "missing" for v in plan.states.values())
    plan = _plan(rows, [_user(i) for i in range(5)])  # 5 of 10 = max(5, 50 %): allowed
    assert plan.missing == [f"r{i}" for i in range(5, 10)] and plan.warnings == []
    small = rows[:3]
    plan = _plan(small, [])  # 3 of 3, under the floor of 5
    assert plan.missing == ["r0", "r1", "r2"]


def test_plan_csv_never_links_existing_row():
    rows = [_row("r1", None, "x@example-test.com"), _row("r2", 2, "user2@example-test.com",
                                                         name="User 2")]
    users = [_user(1, "x@example-test.com"), _user(2, job_title="Eng"), _user(3)]
    plan = _plan(rows, users, complete=False, source="csv")
    assert plan.links == [] and plan.relinks == []
    assert [u.oid for u in plan.adds] == [_oid(3)]
    assert plan.updates == [("r2", {"job_title": "Eng"})]
    assert plan.skipped == {"matches_unlinked_row": 1}
    assert plan.missing == []


def test_plan_graph_relinks_csv_row():
    """R2.3: a csv-linked row whose oid is absent from a complete list, while a listed user has
    its UPN, is relinked; rows linked by Graph, token or the backfill never are."""
    rows = [_row("r1", 50, "x@example-test.com", oid_source="csv", source="csv")]
    plan = _plan(rows, [_user(7, "x@example-test.com")])
    assert plan.relinks == [("r1", _user(7, "x@example-test.com"))]
    assert plan.adds == [] and plan.missing == []
    assert not _plan(rows, [_user(7, "x@example-test.com")], complete=False).relinks
    for src in ("graph", "token", "member"):
        rows = [_row("r1", 50, "x@example-test.com", oid_source=src)]
        plan = _plan(rows, [_user(7, "x@example-test.com")])
        assert plan.relinks == [] and [u.oid for u in plan.adds] == [_oid(7)]


def test_plan_counts_skipped_input_and_duplicates():
    plan = _plan([], [_user(1), _user(1, "dup@example-test.com")], skipped={"guest": 2})
    assert len(plan.adds) == 1 and plan.adds[0].oid == _oid(1)
    assert plan.skipped == {"guest": 2, "duplicate": 1}


def test_plan_add_suggestions():
    users = [_user(1, enabled=False), _user(2)]
    plan = ep.plan_refresh([], users, complete=True, domains=frozenset())
    assert plan.suggestions == {_oid(1): "disabled"}


def test_plan_is_deterministic():
    rows = [_row(f"r{i}", i if i % 2 else None, f"user{i}@example-test.com", name=f"User {i}")
            for i in range(1, 30)]
    users = [_user(i, enabled=bool(i % 3)) for i in range(1, 40)]
    first = _plan(rows, users)
    rng = random.Random(7)
    for _ in range(5):
        r, u = rows[:], users[:]
        rng.shuffle(r)
        rng.shuffle(u)
        assert _plan(r, u) == first


def test_plan_counts_have_no_names():
    rows = [_row("r1", None, "ada.example@example-test.com", name="Ada Example")]
    users = [ep.from_graph(o)[0] for p in _graph_pages() for o in p["value"]
             if ep.from_graph(o)[0]]
    plan = _plan(rows, users, skipped={"guest": 1, "no_id": 1})
    counts = ep.plan_counts(plan)
    text = json.dumps(counts)
    for word in ("ada", "Ada", "example", "@", "0a1b2c3d", "r1"):
        assert word not in text
    assert counts["links"] == 1 and counts["adds"] == 3
    assert counts["skipped"] == {"guest": 1, "no_id": 1}
    assert all(isinstance(v, int) for k, v in counts.items() if k != "skipped")


def test_firm_row_defaults():
    row = FirmRow(id="r1", oid=None, upn="a@b.com", mail="", display_name="", given_name="",
                  surname="", job_title="", department="", entra_state="unknown", source="member")
    assert (row.firm_status, row.review_state, row.link_blocked, row.created_at) == (
        "active", "new", False, None)
    assert replace(row, link_blocked=True).link_blocked
