"""ACC Submittals log export import (setup flow Task 6): the join, party names, custom-field
checks, what an apply writes (only where nothing is known), the route (`/fields/import?kind=
submittal`, the last-import read) and the sync keeping export names. The export is the
synthetic sample of `tests.submittal_export_sample` (no real project data)."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
from datetime import datetime, timezone

import pytest

from backend import import_submittal_export as m
from backend import sync_submittals as ss
from backend.import_acc_export import cell_text
from backend.sources.submittals import Party
from tests import submittal_export_sample as S
from tests.test_app import AUTH, BASE, PM_AUTH, P

ROWS = None


def rows():
    global ROWS
    if ROWS is None:
        ROWS = m.read_rows(S.FIXTURE, m.ID_HEADER)
    return ROWS


def learned(**kw):
    kw.setdefault("people", S.KNOWN_PEOPLE)
    kw.setdefault("companies", {"c-known": "Known Co"})
    return m.learn(rows(), S.items(), **kw)


# ====================================================================== the sample

def test_fixture_is_current():
    """The committed workbook is what `build_xlsx` writes: three sheets, the header row and
    the rows of `export_rows` in both data sheets."""
    from openpyxl import load_workbook

    wb = load_workbook(S.FIXTURE, read_only=True, data_only=True)
    try:
        assert wb.sheetnames == ["Overview", "Formatted data", "Data"]
        want = [[cell_text(c) for c in r] for r in S.export_rows()]
        for name in ("Formatted data", "Data"):
            got = [[cell_text(c) for c in r] for r in wb[name].iter_rows(values_only=True)]
            assert [g + [""] * (len(want[0]) - len(g)) for g in got] == want
    finally:
        wb.close()


def test_reads_the_first_sheet_with_a_header():
    head = m.find_header(rows(), m.ID_HEADER)
    assert head == (0, 0)
    assert [cell_text(c) for c in rows()[0]] == S.HEADERS


def test_no_header_is_an_error():
    with pytest.raises(ValueError):
        m.learn([["a", "b"], ["c", "d"]], S.items())


# ====================================================================== join

def test_join_by_id_then_number():
    lr = learned()
    assert (lr.rows, lr.joined, lr.unmatched, lr.ambiguous) == (8, 7, 1, 0)
    # s4: another revision; s5: another "Updated at" (not a time-zone shift of the stored one)
    assert lr.changed == 2


def test_number_join_needs_a_unique_match():
    items = S.items()
    twin = dataclasses.replace(next(i for i in items if i.id == "s7"), id="s7b",
                               system_number="117")
    lr = m.learn(rows(), items + [twin])
    assert lr.ambiguous == 1 and lr.joined == 6


def test_unspecified_number_never_joins_by_number():
    items = [dataclasses.replace(i, system_number=None) for i in S.items()]
    lr = m.learn(rows(), items)
    # without the system number: s1, s2, s4-s7 by number; "Unspecified" (s3) and 555 not
    assert lr.joined == 6 and lr.unmatched == 2


def test_same_moment_in_any_whole_quarter_hour_zone():
    stored = datetime(2026, 11, 10, 20, 15, 30, 250000, tzinfo=timezone.utc)
    assert m._same_moment(stored, datetime(2026, 11, 10, 12, 15, 30, 250000))  # UTC-8
    assert m._same_moment(stored, datetime(2026, 11, 11, 1, 45, 30, 250000))  # UTC+5:30
    assert m._same_moment(stored, datetime(2026, 11, 10, 12, 15, 31))  # within 2 s
    assert not m._same_moment(stored, datetime(2026, 11, 10, 12, 15, 40))
    assert not m._same_moment(stored, datetime(2026, 11, 9, 12, 15, 30, 250000))  # 32 h


# ====================================================================== parties

def test_split_person():
    assert m.split_person("Alex Rivera (Northwind Steel)") == ("Alex Rivera", "Northwind Steel")
    assert m.split_person("Eli Park (Removed)") == ("Eli Park", None)
    assert m.split_person("Fay Wong (Contoso Glass (West))") == ("Fay Wong",
                                                                  "Contoso Glass (West)")
    assert m.split_person("Bo Chen") == ("Bo Chen", None)
    assert m.split_person("(Odd)") == ("(Odd)", None)
    assert m.split_person("Broken (paren") == ("Broken (paren", None)


def test_party_names_learned():
    lr = learned()
    assert lr.names == {
        ("company", "c-contoso"): "Contoso Concrete",   # a watcher and a manager
        ("company", "c-known"): "Known Company Inc",
        ("company", "c-north"): "Northwind Steel",      # ball in court + contractor
        ("role", "r-design"): "Design Team",
        ("user", "u-alex"): "Alex Rivera",
        ("user", "u-bo"): "Bo Chen",
        ("user", "u-dev"): "Devon Ito",                 # the reviewer left once Cara is known
        ("user", "u-eli"): "Eli Park",                  # "(Removed)" dropped
        ("user", "u-fay"): "Fay Wong",
        ("user", "u-gus"): "Gus Hale",                  # creator of a changed submittal
    }
    assert lr.user_companies == {"u-alex": "Northwind Steel", "u-fay": "Contoso Glass (West)"}


def test_changed_submittals_read_only_their_creator():
    names = learned().names
    assert ("user", "u-zed") not in names and ("user", "u-yan") not in names
    assert ("user", "u-fay") in names and ("user", "u-gus") in names


def test_older_revision_reviewer_never_paired():
    assert ("user", "u-old") not in learned().names


def test_list_cells_need_as_many_names_as_parties():
    lr = learned(people={})  # nobody known: s1's two reviewers can't be told apart
    assert ("user", "u-cara") not in lr.names and lr.names[("user", "u-dev")] == "Devon Ito"
    # (u-dev from s2, where it is the only reviewer)


def test_majority_wins_and_the_other_reading_is_a_conflict():
    body = rows()
    extra = list(body[1])
    extra[S.HEADERS.index("ID")] = "101"
    extra[S.HEADERS.index("Manager")] = "Robert Chen"
    lr = m.learn(body + [extra, list(body[1])], S.items())
    assert lr.names[("user", "u-bo")] == "Bo Chen"
    assert any('"Bo Chen", "Robert Chen"' in c for c in lr.conflicts)


# ====================================================================== custom fields

def test_custom_field_checks():
    lr = learned()
    assert lr.field_checks == [
        {"header": "Created By", "field": "Created By", "status": "few_values"},
        {"header": "PHASE", "field": "PHASE", "status": "match"},
        {"header": "AGENCY REVIEW", "field": "AGENCY REVIEW", "status": "match"},
        {"header": "Area", "field": "Area", "status": "match"},
        {"header": "Review Kind", "field": "Review Type", "status": "by_values"},
    ]
    notes = "\n".join(lr.field_notes)
    assert '2 ACC fields are called "Area"' in notes
    assert 'Column "Created By" has the name of an ACC column' in notes
    assert 'Column "Review Kind" holds the values of the ACC field the stored submittals ' \
           'call "Review Type"' in notes
    assert 'Column "Extra Notes" matches no ACC field' in notes
    assert 'The option "Fire" of "AGENCY REVIEW" was removed from ACC\'s template' in notes
    assert 'The ACC field "Cost Code" has no column in this export' in notes
    assert 'The ACC field "Area" has no column' in notes  # the other "Area"


def test_created_by_columns_split_between_acc_and_custom():
    headers = S.HEADERS
    builtin, custom = m._classify(headers, {"Created By"})
    assert builtin["created by"] == headers.index("Created by")
    assert headers.index("Created By") in custom
    # no custom field with that name: a differently spelled header is still ACC's column
    builtin, custom = m._classify(["ID", "Created By", "Status"], set())
    assert builtin["created by"] == 1 and custom == []
    # a custom field spelled exactly like ACC's column: the second one is the custom field
    builtin, custom = m._classify(["ID", "Created by", "Created by"], {"Created by"})
    assert builtin["created by"] == 1 and custom == [2]


def test_values_that_disagree_are_said():
    items = S.items()
    for i, it in enumerate(items):
        attrs = [dict(a, value=[{"value": "PH9", "isRemoved": False}])
                 if a["id"] == "a-phase" else a for a in it.raw["customAttributes"]]
        items[i] = dataclasses.replace(it, raw=dict(it.raw, customAttributes=attrs))
    lr = m.learn(rows(), items)
    check = next(c for c in lr.field_checks if c["header"] == "PHASE")
    assert check["status"] == "values_differ"
    assert any('Column "PHASE" agrees with the ACC field "PHASE" on only 0 of 4' in n
               for n in lr.field_notes)


def test_an_unnamed_field_matched_by_values():
    items = S.items()
    for i, it in enumerate(items):
        attrs = [{k: v for k, v in a.items() if k != "name"} if a["id"] == "a-kind" else a
                 for a in it.raw["customAttributes"]]
        items[i] = dataclasses.replace(it, raw=dict(it.raw, customAttributes=attrs))
    lr = m.learn(rows(), items)
    assert {"header": "Review Kind", "field": "Unnamed field", "status": "by_values"} \
        in lr.field_checks
    assert any("holds the values of an ACC field without a name" in n for n in lr.field_notes)


# ====================================================================== plan

def test_plan_names_only_where_nothing_is_known():
    lr = learned()
    plan = m.plan_names(lr, dict(S.KNOWN_PEOPLE), {}, json.loads(json.dumps(S.KNOWN_LOOKUPS)))
    assert plan.people == {"u-alex": "Alex Rivera", "u-bo": "Bo Chen", "u-eli": "Eli Park",
                           "u-fay": "Fay Wong", "u-gus": "Gus Hale"}
    assert plan.people_companies == {"u-alex": "Northwind Steel",
                                     "u-fay": "Contoso Glass (West)"}
    assert plan.companies == {
        "c-known": {"name": "Known Co", "source": "admin"},  # kept
        "c-contoso": {"name": "Contoso Concrete", "source": "export"},
        "c-north": {"name": "Northwind Steel", "source": "export"}}
    assert plan.roles == {"r-design": {"name": "Design Team", "source": "export"}}
    assert plan.counts == {"peopleNamed": 5, "companiesNamed": 2, "rolesNamed": 1,
                           "peopleCompanies": 2}
    assert sorted(lr.conflicts) == [
        'The export calls a company "Known Company Inc"; this project knows it as '
        '"Known Co" (kept)',
        'The export calls a person "Devon Ito"; this project knows them as "Dev Ito" (kept)']


def test_plan_known_person_gains_only_a_missing_company():
    lr = learned()
    people = {**S.KNOWN_PEOPLE, "u-alex": "ALEX RIVERA (Removed)", "u-fay": "F. Wong"}
    plan = m.plan_names(lr, people, {}, {})
    # same person: only the company is written, never the name again (its source stays)
    assert "u-alex" not in plan.people and "u-alex" not in plan.people_companies
    assert plan.company_only == {"u-alex": "Northwind Steel"}
    assert plan.counts["peopleCompanies"] == 1
    assert "u-fay" not in plan.people  # another name: neither name nor company written
    assert "u-fay" not in plan.company_only
    plan = m.plan_names(lr, people, {"u-alex": "Elsewhere"}, {})
    assert "u-alex" not in plan.people and plan.company_only == {}  # never replaced


def test_plan_export_replaces_a_learned_company_name_only():
    """A company named only by learning (lowest rank) takes the export's name; a payload /
    admin / export name is kept (a different one is a conflict)."""
    lr = learned()
    lookups = {"company_names": {
        "c-north": {"name": "Northwind (guess)", "source": "learned"},
        "c-contoso": {"name": "Contoso Concrete", "source": "learned"},  # same name: no write
        "c-known": {"name": "Known Co", "source": "admin"}}}
    plan = m.plan_names(lr, dict(S.KNOWN_PEOPLE), {}, lookups)
    assert plan.companies["c-north"] == {"name": "Northwind Steel", "source": "export"}
    assert plan.companies["c-contoso"] == {"name": "Contoso Concrete", "source": "learned"}
    assert plan.companies["c-known"] == {"name": "Known Co", "source": "admin"}
    assert plan.counts["companiesNamed"] == 1
    assert not any("Northwind" in c for c in lr.conflicts)
    assert any("Known Co" in c for c in lr.conflicts)


# ====================================================================== freshness

class _Col:
    def __init__(self, cols):
        self.cols = cols

    def __call__(self, name):
        return self.cols.get(name)


def _item(rev=2, updated=datetime(2026, 11, 14, 18, 0, tzinfo=timezone.utc)):
    return dataclasses.replace(S.items()[0], revision=rev, updated_at=updated)


@pytest.mark.parametrize("cell,fresh", [
    ("11/14/2026 10:00 AM", True),          # Pacific (UTC-8), as ACC writes it
    ("11/14/2026 10:00:00 AM", True),
    ("11/14/2026 10:00 am", True),
    ("11/14/2026 10:05 AM", False),          # another moment
    ("11/14/2026", True),                    # date only: the same day in some zone
    ("11/12/2026", False),
    ("2026-11-14 10:00:00", True),
    ("soon", False),                         # can't be read: no proof
    ("", False),
    (None, False),
])
def test_fresh_updated_at_cells(cell, fresh):
    col = _Col({"updated at": 0})
    assert m._fresh([cell], [cell_text(cell)], _item(), col) is fresh


@pytest.mark.parametrize("cell,fresh", [
    ("2", True), ("2.0", True), ("2 (reopened)", True), (2, True),
    ("1 (reopened)", False), ("3", False), ("rev two", False), ("", False),
])
def test_fresh_revision_cells(cell, fresh):
    col = _Col({"revision": 0})
    assert m._fresh([cell], [cell_text(cell)], _item(), col) is fresh


def test_fresh_without_the_columns_or_stored_values():
    assert m._fresh([], [], _item(), _Col({})) is True
    col = _Col({"revision": 0, "updated at": 1})
    item = _item(rev=None, updated=None)
    assert m._fresh(["x", "y"], ["x", "y"], item, col) is True


def test_us_text_times_parse():
    assert m._excel_time("11/14/2026 10:00 AM") == datetime(2026, 11, 14, 10, 0)
    assert m._excel_time("11/14/2026 1:05:09 PM") == datetime(2026, 11, 14, 13, 5, 9)
    assert m._excel_time("11/14/2026") == datetime(2026, 11, 14)
    assert m._excel_time("14/14/2026") is None
    assert m._revision_number("1 (reopened)") == 1
    assert m._revision_number("x") is None


# ====================================================================== store + route


def _seed(clock):
    from tests.test_app_conditions_submittal import _env
    from tests.test_sync_submittals import FakeSource, rec, rev, task

    env = _env(clock)
    records, revisions = [], {}
    for sid, s in S.STORED.items():
        r = rec(sid, revision=s["rev"], ball=s["ball"], number=s["number"],
                manager=s["manager"], updated=s["updated"])
        r = dataclasses.replace(
            r, subcontractor=Party(*s["sub"]) if s["sub"] else None,
            watchers=tuple(Party(*w) for w in s["watchers"]),
            spec_section=s["spec"], extra={"systemNumber": s["sys"]}, raw=S.stored_raw(sid))
        records.append(r)
        if s["reviewers"]:
            revisions[sid] = tuple(rev(n, [task(k, i, "in_progress") for k, i in ps])
                                   for n, ps in sorted(s["reviewers"].items()))
    src = FakeSource(records, revisions=revisions)
    from backend.sync import NO_PICK_CHECK
    res = ss.run_submittal_sync(src, env.store, P, "full", expect_platform=NO_PICK_CHECK,
                                now=env.clock)
    assert res["status"] in ("ok", "warning"), res
    env.store.merge_people(P, S.KNOWN_PEOPLE, "activity")
    lk = env.store.get_submittal_lookups(P)
    env.store.set_submittal_lookups(P, {"company_names": {
        **(lk.get("company_names") or {}), **S.KNOWN_LOOKUPS["company_names"]}}, now=env.clock())
    return env, src


@pytest.fixture
def senv(clock):
    return _seed(clock)


def _upload(env, kind="submittal", dry=None):
    form = {} if dry is None else {"dryRun": dry}
    query = f"?kind={kind}" if kind else ""
    return env.http.post(f"{BASE}/fields/import{query}",
                         files={"file": ("Submittals.xlsx", S.FIXTURE.read_bytes(),
                                         "application/octet-stream")},
                         data=form, headers=PM_AUTH)


_IDS = ("u-alex", "u-bo", "u-dev", "u-eli", "u-fay", "u-gus", "c-north", "c-contoso",
        "c-known", "r-design", "a-phase", "a-kind", "s1", "s2")


def _no_ids(text: str) -> None:
    for raw in _IDS:
        assert f'"{raw}"' not in text, raw


def test_import_company_only_keeps_the_person_name_and_source(senv, monkeypatch):
    """A named person who only gains a company: `fill_people_companies`, never `merge_people`
    with the export source for them (the name keeps its own source and rank)."""
    env, _ = senv
    env.store.merge_people(P, {"u-alex": "ALEX RIVERA (Removed)"}, "activity")
    merged = []
    real = env.store.merge_people
    monkeypatch.setattr(env.store, "merge_people", lambda pid, people, source, companies=None:
                        merged.append(dict(people)) or real(pid, people, source, companies))
    out = m.import_submittal_export(S.FIXTURE, env.store, P)
    assert out["peopleCompanies"] >= 1
    assert all("u-alex" not in people for people in merged)
    assert env.store.get_people(P)["u-alex"] == "ALEX RIVERA (Removed)"
    assert env.store.get_companies(P)["u-alex"] == "Northwind Steel"
    # still the activity rank: another activity name renames it
    assert real(P, {"u-alex": "Alex R."}, "activity") == 1


def test_route_dry_run_writes_nothing(senv):
    env, _ = senv
    people0, lk0 = env.store.get_people(P), env.store.get_submittal_lookups(P)
    r = _upload(env, dry="true")
    assert r.status_code == 200, r.text
    ui = r.json()
    assert ui["kind"] == "submittal" and ui["dryRun"] is True
    assert (ui["rows"], ui["joined"], ui["unmatched"], ui["changed"]) == (8, 7, 1, 2)
    assert (ui["companiesNamed"], ui["rolesNamed"], ui["peopleNamed"]) == (2, 1, 5)
    assert len(ui["conflicts"]) == 2 and ui["fieldChecks"] and ui["fieldNotes"]
    _no_ids(r.text)
    assert env.store.get_people(P) == people0
    assert env.store.get_submittal_lookups(P) == lk0
    assert not [a for a in env.store.list_audit(P) if a["action"] == "fields_imported"]


def test_route_apply_names_parties_and_audits(senv):
    env, _ = senv
    r = env.http.get(f"{BASE}/fields/import/last?kind=submittal", headers=PM_AUTH)
    assert r.json() == {"imported": False, "at": None}
    r = _upload(env)
    assert r.status_code == 200, r.text
    ui = r.json()
    assert ui["dryRun"] is False and ui["peopleNamed"] == 5 and ui["companiesNamed"] == 2
    _no_ids(r.text)
    lk = env.store.get_submittal_lookups(P)
    assert lk["company_names"]["c-north"] == {"name": "Northwind Steel", "source": "export"}
    assert lk["company_names"]["c-known"]["name"] == "Known Co"
    assert lk["role_names"]["r-design"] == {"name": "Design Team", "source": "export"}
    people = env.store.get_people(P)
    assert people["u-alex"] == "Alex Rivera" and people["u-dev"] == "Dev Ito"
    assert people["u-cara"] == "Cara Diaz (Removed)"
    assert env.store.get_companies(P)["u-fay"] == "Contoso Glass (West)"
    entry = next(a for a in env.store.list_audit(P) if a["action"] == "fields_imported")
    assert entry["detail"]["itemKind"] == "submittal"
    assert entry["detail"]["companiesNamed"] == 2 and entry["detail"]["conflicts"] == 2
    r = env.http.get(f"{BASE}/fields/import/last?kind=submittal", headers=PM_AUTH)
    assert r.json()["imported"] is True and r.json()["at"]
    r = env.http.get(f"{BASE}/fields/import/last", headers=PM_AUTH)
    assert r.json() == {"imported": False, "at": None}  # the RFI import: never applied
    # the table now shows the names (no "Unnamed company")
    from backend.submittal_rows import SubmittalNames
    names = SubmittalNames.from_store(env.store, P)
    assert names.name("company", "c-north") == "Northwind Steel"
    # a second apply names nothing new
    again = _upload(env).json()
    assert (again["companiesNamed"], again["rolesNamed"], again["peopleNamed"]) == (0, 0, 0)


def test_route_sync_keeps_export_names(senv):
    env, src = senv
    assert _upload(env).status_code == 200
    from backend.sync import NO_PICK_CHECK
    res = ss.run_submittal_sync(src, env.store, P, "full", expect_platform=NO_PICK_CHECK,
                                now=env.clock)
    assert res["status"] in ("ok", "warning"), res
    lk = env.store.get_submittal_lookups(P)
    assert lk["company_names"]["c-north"] == {"name": "Northwind Steel", "source": "export"}
    assert lk["role_names"]["r-design"]["name"] == "Design Team"


def test_route_refusals(senv, monkeypatch):
    from backend import app_fields
    env, _ = senv
    assert _upload(env, kind="memo").status_code == 400
    env.store.set_item_kinds(P, ["rfi"], "admin@nya.com")
    r = _upload(env)
    assert r.status_code == 404 and r.json()["error"] == "kind_not_enabled"
    env.store.set_item_kinds(P, ["rfi", "submittal"], "admin@nya.com")
    r = env.http.post(f"{BASE}/fields/import?kind=submittal",
                      files={"file": ("s.xlsx", S.FIXTURE.read_bytes(), "x")}, headers=AUTH)
    assert r.status_code == 403

    @contextlib.contextmanager
    def busy(*_a, **_k):
        yield None

    monkeypatch.setattr(app_fields.sync_core, "waiting_sync_lock", busy)
    lk0 = env.store.get_submittal_lookups(P)
    r = _upload(env)
    assert r.status_code == 409 and r.json()["error"] == "sync_running"
    assert env.store.get_submittal_lookups(P) == lk0
    assert _upload(env, dry="1").status_code == 200  # a preview takes no lock
    # the server gives up well before the browser's 60 s upload timeout: the client gets 409
    assert app_fields.IMPORT_LOCK_WAIT <= 30


def test_route_csv_export(senv):
    import csv
    env, _ = senv
    buf = io.StringIO()
    w = csv.writer(buf)
    for row in S.export_rows():
        w.writerow([cell_text(c) for c in row])
    r = env.http.post(f"{BASE}/fields/import?kind=submittal",
                      files={"file": ("log.csv", buf.getvalue().encode(), "text/csv")},
                      data={"dryRun": "1"}, headers=PM_AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["joined"] == 7 and r.json()["companiesNamed"] == 2


# ====================================================================== sync keeps names

def test_build_party_names_keeps_export_names():
    prev = {"company_names": {"c1": {"name": "From Export", "source": "export"},
                              "c2": {"name": "Old Admin", "source": "admin"}},
            "role_names": {"r1": {"name": "Team", "source": "export"}}}
    parties = {"s1": [{"role": "ball", "kind": "company", "id": "c1"},
                      {"role": "ball", "kind": "role", "id": "r1"}],
               "s2": [{"role": "ball", "kind": "company", "id": "c3", "name": "Payload Co"}]}
    companies, roles, _ = ss.build_party_names(parties, {}, {}, prev)
    assert companies["c1"] == {"name": "From Export", "source": "export"}
    assert companies["c3"] == {"name": "Payload Co", "source": "payload"}
    assert roles == {"r1": {"name": "Team", "source": "export"}}
    # the payload and the Admin read rank above an export name
    parties["s1"][0]["name"] = "Payload Name"
    companies, _, _ = ss.build_party_names(parties, {}, {"company:c1": "Admin Name"}, prev)
    assert companies["c1"] == {"name": "Payload Name", "source": "payload"}
    parties["s1"][0].pop("name")
    companies, _, _ = ss.build_party_names(parties, {}, {"company:c1": "Admin Name"}, prev)
    assert companies["c1"] == {"name": "Admin Name", "source": "admin"}


def test_learn_with_no_stored_items_joins_nothing():
    lr = m.learn(rows(), [])
    assert lr.joined == 0 and lr.unmatched == 8 and lr.names == {}


def test_timezone_free_times_are_utc():
    assert m._ts("2026-11-10T20:15:30Z") == datetime(2026, 11, 10, 20, 15, 30,
                                                     tzinfo=timezone.utc)
    assert m._ts("bad") is None and m._ts(None) is None
    assert m._excel_time("2026-11-10 12:00:00") == datetime(2026, 11, 10, 12)
    assert m._excel_time("") is None
