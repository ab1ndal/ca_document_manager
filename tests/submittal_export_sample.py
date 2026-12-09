"""A synthetic ACC Submittals log export and the stored submittals it belongs to (setup flow
Task 6). Every name, company, number and value is made up; only the structure mirrors ACC's
export: three sheets ("Overview" with title rows, "Formatted data" and "Data" with one header
row and one row per submittal), ACC's own columns in ACC's order, then the project's custom
fields. `tests/fixtures/submittals/export_sample.xlsx` is written by `build_xlsx`
(`python -m tests.submittal_export_sample` regenerates it; `test_fixture_is_current` checks it).

What the sample holds (the tests' expectations):
- s1: a person ball in court "Name (Company)", a person manager / responsible contractor, mixed
  watchers (a person and a company), two reviewers (one known as "... (Removed)"), a creator
  shown "(Removed)"; its "Updated at" is the stored time in Pacific time (UTC-8).
- s2: a company ball in court and responsible contractor, one reviewer the project knows
  under another name (a conflict), an older revision's reviewer (never paired).
- s3: number "Unspecified" (joins by ID), a role ball in court, a company manager.
- s4: changed in ACC since the export (another revision): only "Created by" is read.
- s5: changed since the export (another "Updated at"): only "Created by" is read.
- s6: a company with parentheses in its name; a watcher company the project knows under
  another name (a conflict).
- s7: the export's ID is unknown, its number joins.
- s8: stored only; one export row (ID 555) matches no stored submittal.
- custom fields: "PHASE" (matches), "AGENCY REVIEW" (one option removed from the template),
  the field stored as "Review Type" in the column "Review Kind" (renamed: by values),
  "Created By" (a custom field named like ACC's "Created by" column; one value: too few to
  check), "Cost Code" (no column), two fields called "Area" (the column matches the second),
  "Extra Notes" (a column matching no field).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "submittals" / "export_sample.xlsx"

ACC_HEADERS = [
    "Number", "ID", "Spec #", "Spec", "Spec sub section", "Priority", "Ball in court",
    "Pending action from", "Ball in court due date", "Status", "Revision", "Title", "Type",
    "Package #", "Package", "Review response(s)", "Final response", "Responsible contractor",
    "Responsible contractor company", "Manager", "Reviewers", "Watchers", "Sent to submitter",
    "Submitter due date", "Received from submitter", "Submit days off", "Manager due date",
    "Sent for review", "Received from review", "Published", "Required Date",
    "Required approval date", "Required on job site date", "Lead time (days)", "Created at",
    "Created by", "Updated at", "Updated by", "Description"]
CUSTOM_HEADERS = ["Created By", "PHASE", "AGENCY REVIEW", "Review Kind", "Area", "Extra Notes"]
HEADERS = ACC_HEADERS + CUSTOM_HEADERS

# names the project already has before the import
KNOWN_PEOPLE = {"u-cara": "Cara Diaz (Removed)", "u-dev": "Dev Ito"}
KNOWN_LOOKUPS = {"company_names": {"c-known": {"name": "Known Co", "source": "admin"}}}

PACIFIC = timedelta(hours=-8)


def _t(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, 30, 250000, tzinfo=timezone.utc)


def _attr(aid: str, name: str, *values, removed=()) -> dict:
    return {"id": aid, "type": "list", "name": name,
            "value": [{"value": v, "isRemoved": v in removed} for v in values]}


# sid -> what is stored (parties as (kind, id); reviewers per revision)
STORED = {
    "s1": dict(sys=101, number="00101", spec="05 12 00", rev=0, updated=_t(10, 20, 15),
               ball=[("user", "u-alex")], manager=("user", "u-bo"), sub=("user", "u-alex"),
               watchers=[("user", "u-fay"), ("company", "c-contoso")],
               reviewers={0: [("user", "u-cara"), ("user", "u-dev")]},
               created_by="u-eli", updated_by="u-bo",
               attrs=[_attr("a-phase", "PHASE", "PH2"), _attr("a-agency", "AGENCY REVIEW",
                                                              "Structural"),
                      _attr("a-kind", "Review Type", "For Review"),
                      _attr("a-createdby", "Created By", "Gil Ross"),
                      _attr("a-area1", "Area", "North"), _attr("a-area2", "Area", "L1")]),
    "s2": dict(sys=102, number="00102", spec="05 12 00", rev=1, updated=_t(11, 17, 5),
               ball=[("company", "c-north")], manager=("user", "u-bo"),
               sub=("company", "c-north"), watchers=[],
               reviewers={0: [("user", "u-old")], 1: [("user", "u-dev")]},
               created_by="u-alex", updated_by="u-bo",
               attrs=[_attr("a-phase", "PHASE", "PH3"),
                      _attr("a-agency", "AGENCY REVIEW", "Fire", removed=("Fire",)),
                      _attr("a-kind", "Review Type", "For Record Only"),
                      _attr("a-cost", "Cost Code", "CC-1"),
                      _attr("a-area1", "Area", "South"), _attr("a-area2", "Area", "L2")]),
    "s3": dict(sys=103, number=None, spec="03 30 00", rev=0, updated=_t(12, 16, 40),
               ball=[("role", "r-design")], manager=("company", "c-contoso"), sub=None,
               watchers=[], reviewers={}, created_by="u-bo", updated_by="u-bo",
               attrs=[_attr("a-phase", "PHASE", "PH2"),
                      _attr("a-kind", "Review Type", "For Review"),
                      _attr("a-cost", "Cost Code", "CC-2"), _attr("a-area2", "Area", "L3")]),
    "s4": dict(sys=104, number="00104", spec="03 30 00", rev=2, updated=_t(13, 18, 0),
               ball=[("user", "u-zed")], manager=("user", "u-zed"), sub=None, watchers=[],
               reviewers={}, created_by="u-fay", updated_by="u-zed", attrs=[]),
    "s5": dict(sys=105, number="00105", spec="03 30 00", rev=0, updated=_t(14, 18, 0),
               ball=[("user", "u-yan")], manager=("user", "u-yan"), sub=None, watchers=[],
               reviewers={}, created_by="u-gus", updated_by="u-yan", attrs=[]),
    "s6": dict(sys=106, number="00106", spec="08 44 13", rev=0, updated=_t(15, 21, 30),
               ball=[("user", "u-fay")], manager=("user", "u-bo"), sub=("user", "u-fay"),
               watchers=[("company", "c-known")], reviewers={}, created_by="u-bo",
               updated_by="u-bo",
               attrs=[_attr("a-phase", "PHASE", "PH1"),
                      _attr("a-agency", "AGENCY REVIEW", "Structural"),
                      _attr("a-kind", "Review Type", "For Record Only")]),
    "s7": dict(sys=107, number="00107", spec="08 44 13", rev=0, updated=_t(16, 19, 0),
               ball=[], manager=None, sub=None, watchers=[], reviewers={}, created_by="u-bo",
               updated_by="u-bo", attrs=[]),
    "s8": dict(sys=108, number="00108", spec="08 44 13", rev=0, updated=_t(17, 19, 0),
               ball=[], manager=None, sub=None, watchers=[], reviewers={}, created_by="u-bo",
               updated_by="u-bo", attrs=[]),
}

# The export rows (ACC's columns by header; anything not given is blank)
_ROWS = [
    {"ID": "101", "Number": "00101", "Revision": 0, "Ball in court": "Alex Rivera (Northwind Steel)",
     "Pending action from": "Alex Rivera (Northwind Steel)", "Manager": "Bo Chen",
     "Responsible contractor": "Alex Rivera", "Responsible contractor company": "Northwind Steel",
     "Watchers": "Fay Wong; Contoso Concrete", "Reviewers": "Cara Diaz; Devon Ito; Cara Diaz",
     "Created by": "Eli Park (Removed)", "Updated by": "Bo Chen", "sid": "s1",
     "Created By": "Gil Ross", "PHASE": "PH2", "AGENCY REVIEW": "Structural",
     "Review Kind": "For Review", "Area": "L1", "Extra Notes": "check anchors"},
    {"ID": "102", "Number": "00102", "Revision": 1, "Ball in court": "Northwind Steel",
     "Manager": "Bo Chen", "Responsible contractor": "Northwind Steel",
     "Reviewers": "Devon Ito", "Created by": "Alex Rivera", "Updated by": "Bo Chen",
     "sid": "s2", "PHASE": "PH3", "AGENCY REVIEW": "Fire", "Review Kind": "For Record Only",
     "Area": "L2", "Extra Notes": "resubmit"},
    {"ID": "103", "Number": "Unspecified", "Revision": 0, "Ball in court": "Design Team",
     "Manager": "Contoso Concrete", "Created by": "Bo Chen", "Updated by": "Bo Chen",
     "sid": "s3", "PHASE": "PH2", "Review Kind": "For Review", "Area": "L3"},
    {"ID": "104", "Number": "00104", "Revision": 1, "Ball in court": "Wrong Name",
     "Manager": "Wrong Name", "Created by": "Fay Wong", "Updated by": "Wrong Name",
     "sid": "s4"},
    {"ID": "105", "Number": "00105", "Revision": 0, "Ball in court": "Other Name",
     "Manager": "Other Name", "Created by": "Gus Hale", "Updated by": "Other Name",
     "sid": "s5", "updated": datetime(2026, 11, 14, 10, 0, 12)},  # not the stored moment
    {"ID": "106", "Number": "00106", "Revision": 0,
     "Ball in court": "Fay Wong (Contoso Glass (West))", "Manager": "Bo Chen",
     "Responsible contractor": "Fay Wong", "Responsible contractor company": "Contoso Glass (West)",
     "Watchers": "Known Company Inc", "Created by": "Bo Chen", "Updated by": "Bo Chen",
     "sid": "s6", "PHASE": "PH1", "AGENCY REVIEW": "Structural",
     "Review Kind": "For Record Only"},
    {"ID": "999", "Number": "00107", "Revision": 0, "Created by": "Bo Chen",
     "Updated by": "Bo Chen", "sid": "s7"},
    {"ID": "555", "Number": "00555", "Revision": 0, "Created by": "Nobody Known",
     "Updated by": "Nobody Known"},
]


def _naive(dt: datetime) -> datetime:
    """A stored UTC time as the export writes it: Pacific (UTC-8), no zone, milliseconds."""
    local = (dt + PACIFIC).replace(tzinfo=None)
    return local.replace(microsecond=local.microsecond // 1000 * 1000)


def export_rows() -> list[list]:
    """The header row and one row per submittal, as in the "Data" sheet."""
    out = [list(HEADERS)]
    for r in _ROWS:
        stored = STORED.get(r.get("sid") or "")
        values = {
            "Spec #": stored["spec"] if stored else "01 00 00",
            "Spec": "Sample Spec", "Priority": "Normal", "Status": "Open - In review",
            "Title": f"PH2 - Sample item {r['ID']}", "Type": "Shop Drawings",
            "Created at": _naive(_t(1, 15)),
            "Updated at": (r["updated"] if r.get("updated")
                           else _naive(stored["updated"]) if stored else _naive(_t(2, 15))),
        }
        values.update({k: v for k, v in r.items() if k in HEADERS})
        out.append([values.get(h) for h in HEADERS])
    return out


def build_xlsx(path: Path = FIXTURE) -> Path:
    from openpyxl import Workbook

    wb = Workbook()
    overview = wb.active
    overview.title = "Overview"
    for _ in range(11):
        overview.append([None] * 11)
    overview["B2"] = "SAMPLE PROJECT - ALL PHASES"
    overview["B3"] = "Submittal item summary"
    overview["B4"] = "Submittal item summary"
    for title in ("Formatted data", "Data"):
        ws = wb.create_sheet(title)
        for row in export_rows():
            ws.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def stored_raw(sid: str) -> dict:
    s = STORED[sid]
    return {"id": sid, "identifier": s["sys"], "createdBy": s["created_by"],
            "updatedBy": s["updated_by"], "customAttributes": s["attrs"]}


def items():
    """The stored submittals as `import_submittal_export.Item`s."""
    from backend.import_submittal_export import Item

    out = []
    for sid, s in STORED.items():
        parties = [{"role": "ball", "kind": k, "id": i, "revision": s["rev"]}
                   for k, i in s["ball"]]
        for role, p in (("manager", s["manager"]), ("subcontractor", s["sub"])):
            if p:
                parties.append({"role": role, "kind": p[0], "id": p[1], "revision": s["rev"]})
        parties += [{"role": "watcher", "kind": k, "id": i, "revision": s["rev"]}
                    for k, i in s["watchers"]]
        for rev, ps in s["reviewers"].items():
            parties += [{"role": "reviewer", "kind": k, "id": i, "revision": rev, "step": 1}
                        for k, i in ps]
        out.append(Item(id=sid, number=s["number"], system_number=str(s["sys"]),
                        spec=s["spec"], revision=s["rev"], updated_at=s["updated"],
                        parties=tuple(parties), raw=stored_raw(sid)))
    return out


if __name__ == "__main__":
    print(build_xlsx())
