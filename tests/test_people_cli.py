"""people_cli (people-directory plan, Task 6): in-memory store; Graph and git are stubs."""
from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import pytest

from backend import people_cli
from backend.entra_directory import GraphError, ListResult
from backend.entra_people import EntraUser
from backend.store import AuditQuery
from tests.fakes import InMemoryStore

P = "ucsf"
BY = "admin@nyase.com"
GUID = "{:08x}-0000-4000-8000-000000000000"
SETTINGS = SimpleNamespace(pg_host="localhost", pg_db="cadocmgr_test", firm_email_domains=frozenset(),
                           firm_directory_source="off")


def _eu(n: int, *, given="Ann", surname=None, enabled=True) -> EntraUser:
    return EntraUser(oid=GUID.format(n), upn=f"user{n}@nyase.com", mail=f"user{n}@nyase.com",
                     display_name=f"{given} {surname or f'Bee{n}'}", given_name=given,
                     surname=surname or f"Bee{n}", job_title="Engineer", department="SE",
                     account_enabled=enabled, user_type="Member", created_at=None)


class StubGraph:
    def __init__(self, users=(), error=None):
        self.users, self.error, self.calls = list(users), error, 0

    def list_users(self, **kw):
        self.calls += 1
        if self.error:
            raise GraphError(self.error, 403)
        on_page = kw.get("on_page")
        if on_page:
            on_page(1)
        return ListResult(users=list(self.users), pages=1, complete=True)


@pytest.fixture
def store(clock, monkeypatch, tmp_path):
    s = InMemoryStore(now=clock)
    s.create_project(P, "UCSF", "acc", BY)
    monkeypatch.setattr(people_cli, "_store_from_env", lambda: (s, None, SETTINGS))
    monkeypatch.setattr(people_cli, "_git_ignored", lambda path: True)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "backups").mkdir()
    return s


def _graph(monkeypatch, graph):
    monkeypatch.setattr(people_cli, "_directory_factory", lambda: graph)
    return graph


def _file(tmp_path, name, data) -> str:
    path = tmp_path / "backups" / name
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")
    return f"backups/{name}"


def _firm_audit(store):
    return store.search_audit(AuditQuery(firm_only=True), 500)


def _kept(store, email, name, initials=None):
    return store.add_firm_person_manual(email=email, name=name, initials=initials, by=BY)


# ------------------------------------------------------------------ firm-refresh

def test_firm_refresh_dry_run_writes_nothing(store, monkeypatch, capsys):
    graph = _graph(monkeypatch, StubGraph([_eu(1), _eu(2, given="Bo")]))
    assert people_cli.main(["firm-refresh"]) == 0
    out = capsys.readouterr().out
    assert "adds 2" in out and "add       Ann Bee1  user1@nyase.com" in out
    assert GUID.format(1) not in out and "dry run" in out
    assert store.list_firm_people() == [] and graph.calls == 1
    assert store.firm_refresh_state()["running"] is False
    assert "database:" not in out


def test_firm_refresh_confirm_applies_and_prints_counts(store, monkeypatch, capsys):
    graph = _graph(monkeypatch, StubGraph([_eu(1), _eu(2, given="Bo")]))
    assert people_cli.main(["firm-refresh", "--confirm", "--by", BY]) == 0
    out = capsys.readouterr().out
    assert out.index("database: localhost / cadocmgr_test") < out.index("applied")
    assert "add       Bo Bee2  user2@nyase.com" in out and graph.calls == 1
    assert sorted(p["upn"] for p in store.list_firm_people()) == [
        "user1@nyase.com", "user2@nyase.com"]
    assert store.firm_refresh_state()["lastStatus"] == "ok"
    # again: nothing new
    assert people_cli.main(["firm-refresh", "--confirm"]) == 0
    assert "plan: no changes" in capsys.readouterr().out
    assert len(store.list_firm_people()) == 2


def test_firm_refresh_busy_exit_1(store, monkeypatch, capsys):
    _graph(monkeypatch, StubGraph([_eu(1)]))
    assert store.claim_firm_refresh("other-host", trigger="admin")
    assert people_cli.main(["firm-refresh", "--confirm"]) == 1
    assert "a refresh is running" in capsys.readouterr().out
    assert store.list_firm_people() == []


def test_firm_refresh_graph_forbidden_exit_2_words(store, monkeypatch, capsys):
    _graph(monkeypatch, StubGraph(error="graph_forbidden"))
    assert people_cli.main(["firm-refresh"]) == 2
    assert "User.Read.All" in capsys.readouterr().err
    assert people_cli.main(["firm-refresh", "--confirm"]) == 2
    err = capsys.readouterr().err
    assert "User.Read.All" in err and "graph_forbidden" not in err
    assert store.firm_refresh_state()["lastError"] == "graph_forbidden"
    assert store.list_firm_people() == []


def test_firm_refresh_without_account_enabled_warns(store, monkeypatch, capsys):
    import dataclasses
    _graph(monkeypatch, StubGraph([dataclasses.replace(_eu(1), account_enabled=None)]))
    assert people_cli.main(["firm-refresh"]) == 1
    assert "accountEnabled was not returned" in capsys.readouterr().out


def test_firm_refresh_csv(store, tmp_path, monkeypatch, capsys):
    graph = _graph(monkeypatch, StubGraph())
    text = ("id,userPrincipalName,displayName,givenName,surname,mail,accountEnabled,userType\n"
            f"{GUID.format(1)},user1@nyase.com,Ann Bee,Ann,Bee,user1@nyase.com,true,Member\n"
            f"{GUID.format(2)},guest#EXT#@nyase.com,Gus,Gus,T,,true,Guest\n")
    path = _file(tmp_path, "users.csv", text)
    assert people_cli.main(["firm-refresh", "--csv", path]) == 0
    out = capsys.readouterr().out
    assert "add       Ann Bee  user1@nyase.com" in out and "guest 1" in out
    assert store.list_firm_people() == []
    assert people_cli.main(["firm-refresh", "--csv", path, "--confirm"]) == 0
    assert [p["upn"] for p in store.list_firm_people()] == ["user1@nyase.com"]
    assert graph.calls == 0
    bad = _file(tmp_path, "bad.csv", "name,email\nA,a@b.com\n")
    assert people_cli.main(["firm-refresh", "--csv", bad]) == 2
    assert "Object ID" in capsys.readouterr().err


# ------------------------------------------------------------------ graph-check

def _token(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{body}.SECRET-SIGNATURE"


def test_graph_check_prints_no_token(monkeypatch, capsys):
    token = _token({"roles": ["User.Read.All"], "iat": 1_800_000_000})
    cred = SimpleNamespace(get_token=lambda scope: SimpleNamespace(token=token, expires_on=0))
    monkeypatch.setattr(people_cli, "_credential", lambda: cred)
    assert people_cli.main(["graph-check"]) == 0
    out = capsys.readouterr().out
    assert "User.Read.All in the token: yes" in out and "token issued: 2027-01-15 00:00 PST" in out
    assert token not in out and "SECRET" not in out
    no_role = _token({"roles": [], "iat": 1_800_000_000})
    cred2 = SimpleNamespace(get_token=lambda scope: SimpleNamespace(token=no_role, expires_on=0))
    monkeypatch.setattr(people_cli, "_credential", lambda: cred2)
    assert people_cli.main(["graph-check"]) == 1

    def boom():
        raise RuntimeError("no az login")
    monkeypatch.setattr(people_cli, "_credential", boom)
    assert people_cli.main(["graph-check"]) == 2


# ------------------------------------------------------------------ offline review

def _refreshed(store, users):
    assert store.claim_firm_refresh("t", trigger="cli")
    from backend.entra_people import plan_refresh
    store.apply_firm_refresh(plan_refresh(store.firm_refresh_rows(), users, complete=True),
                             holder="t", source="entra", by=BY)
    store.finish_firm_refresh("t", status="ok", counts={})


def test_firm_review_export_refuses_tracked_path(store, tmp_path, monkeypatch, capsys):
    _refreshed(store, [_eu(1), EntraUser(oid=GUID.format(9), upn="room@nyase.com", mail="",
                                         display_name="Room 4", given_name="", surname="",
                                         job_title="", department="", account_enabled=True,
                                         user_type="Member", created_at=None)])
    assert people_cli.main(["firm-review-export", "--out", "docs/firm-review.json"]) == 2
    assert "only under backups/" in capsys.readouterr().err
    monkeypatch.setattr(people_cli, "_git_ignored", lambda path: False)
    assert people_cli.main(["firm-review-export", "--out", "backups/firm-review.json"]) == 2
    assert "not git-ignored" in capsys.readouterr().err
    assert not (tmp_path / "backups" / "firm-review.json").exists()
    monkeypatch.setattr(people_cli, "_git_ignored", lambda path: None)  # git unavailable
    assert people_cli.main(["firm-review-export", "--out", "backups/firm-review.json"]) == 0
    assert "warning" in capsys.readouterr().err
    data = json.loads((tmp_path / "backups" / "firm-review.json").read_text(encoding="utf-8"))
    assert data["keep"] == []
    assert data["leaveOut"] == [{"upn": "room@nyase.com", "name": "Room 4",
                                 "suggestion": "no_person_name"}]
    assert data["review"] == [{"upn": "user1@nyase.com", "name": "Ann Bee1",
                               "jobTitle": "Engineer", "department": "SE"}]


def test_firm_review_apply_and_unknown_upn_exit_1(store, tmp_path, capsys):
    _refreshed(store, [_eu(1), _eu(2, given="Bo"), _eu(3, given="Cy")])
    path = _file(tmp_path, "review.json", {
        "keep": ["user1@nyase.com", {"upn": "USER2@nyase.com"}],
        "leaveOut": [{"upn": "user3@nyase.com", "name": "x", "suggestion": None}],
        "left": ["user2@nyase.com"], "inactive": [], "review": [],
        })
    assert people_cli.main(["firm-review", "--file", path]) == 0
    assert "keep      Ann Bee1" in capsys.readouterr().out
    assert {p["reviewState"] for p in store.list_firm_people()} == {"new"}
    assert people_cli.main(["firm-review", "--file", path, "--confirm", "--by", BY]) == 0
    got = {p["upn"]: (p["reviewState"], p["firmStatus"]) for p in store.list_firm_people()}
    assert got == {"user1@nyase.com": ("kept", "active"), "user2@nyase.com": ("kept", "left"),
                   "user3@nyase.com": ("excluded", "active")}
    assert any(a["action"] == "firm_person_status_set" and a["by"] == BY
               for a in _firm_audit(store))
    capsys.readouterr()
    # unknown UPN: listed, exit 1; the rest unchanged and applied
    path = _file(tmp_path, "review2.json", {"keep": ["nobody@nyase.com", "user1@nyase.com"]})
    assert people_cli.main(["firm-review", "--file", path, "--confirm"]) == 1
    out = capsys.readouterr().out
    assert "unknown   nobody@nyase.com" in out and "1 unchanged" in out


def test_firm_review_person_changed_meanwhile_skipped(store, tmp_path, monkeypatch, capsys):
    _refreshed(store, [_eu(1), _eu(2, given="Bo")])
    path = _file(tmp_path, "review.json", {"keep": ["user1@nyase.com", "user2@nyase.com"]})
    real = store.list_firm_people

    def stale_read(**kw):
        people = real(**kw)
        p = next(x for x in people if x["upn"] == "user1@nyase.com")
        store.set_firm_review([{"id": p["id"], "state": "excluded", "version": p["version"]}],
                              by="someone@nyase.com")
        monkeypatch.setattr(store, "list_firm_people", real)
        return people
    monkeypatch.setattr(store, "list_firm_people", stale_read)
    assert people_cli.main(["firm-review", "--file", path, "--confirm"]) == 1
    assert "skipped   Ann Bee1: changed since it was read" in capsys.readouterr().out
    got = {p["upn"]: p["reviewState"] for p in real()}
    assert got == {"user1@nyase.com": "excluded", "user2@nyase.com": "kept"}


def test_firm_status_cli_audited(store, capsys):
    p = _kept(store, "ann.bee@nyase.com", "Ann Bee")
    assert people_cli.main(["firm-status", "--email", "Ann.Bee@nyase.com",
                            "--status", "left"]) == 0
    assert "active -> left" in capsys.readouterr().out
    assert store.firm_person(p["id"])["firmStatus"] == "active"
    assert people_cli.main(["firm-status", "--email", "ann.bee@nyase.com", "--status", "left",
                            "--confirm", "--by", BY]) == 0
    assert store.firm_person(p["id"])["firmStatus"] == "left"
    (a,) = [a for a in _firm_audit(store) if a["action"] == "firm_person_status_set"]
    assert a["by"] == BY and a["detail"]["person"] == p["id"]
    assert people_cli.main(["firm-status", "--email", "nobody@nyase.com",
                            "--status", "left"]) == 1


def test_firm_list_emails_only_when_asked(store, capsys):
    _kept(store, "ann.bee@nyase.com", "Ann Bee")
    assert people_cli.main(["firm-list"]) == 0
    out = capsys.readouterr().out
    assert "Ann Bee  AB  kept  active" in out and "@" not in out
    assert people_cli.main(["firm-list", "--emails", "--status", "active"]) == 0
    assert "ann.bee@nyase.com" in capsys.readouterr().out
    assert people_cli.main(["firm-list", "--status", "left"]) == 0
    assert "0 of 1 people" in capsys.readouterr().out


# ------------------------------------------------------------------ import

IMPORT = {
    "staff": [{"email": "ann.bee@nyase.com", "role": "pm"},
              {"email": "nr@nyase.com", "role": "staff", "initials": "NR", "inactive": True}],
    "outside": [{"name": "Ann Brown", "company": "HDR", "email": "ann@hdr.com",
                 "initials": "ABR"}],
    "companies": [{"label": "SCHUFF"}, {"label": "Old Co", "initials": "OC", "inactive": True}],
}


def _people(store):
    return {p["name"]: p for p in store.list_directory(P)}


def test_import_dry_run_reports_and_writes_nothing(store, tmp_path, capsys):
    _kept(store, "ann.bee@nyase.com", "Ann Bee")
    _kept(store, "nr@nyase.com", "Nina Rae")
    path = _file(tmp_path, "people-ucsf.json", IMPORT)
    n = len(store.list_audit(P))
    assert people_cli.main(["import", "--project", P, "--file", path]) == 0
    out = capsys.readouterr().out
    assert "Ann Bee ann.bee@nyase.com: add" in out
    assert "Nina Rae nr@nyase.com: add (inactive)" in out
    assert "outside  Ann Brown (HDR): add" in out and "company  SCHUFF: add" in out
    assert "dry run" in out and "database:" not in out
    assert store.list_directory(P) == [] and len(store.list_audit(P)) == n


def test_import_confirm_idempotent(store, tmp_path, capsys):
    _kept(store, "ann.bee@nyase.com", "Ann Bee")
    _kept(store, "nr@nyase.com", "Nina Rae")
    path = _file(tmp_path, "people-ucsf.json", IMPORT)
    assert people_cli.main(["import", "--project", P, "--file", path, "--confirm",
                            "--by", BY]) == 0
    out = capsys.readouterr().out
    assert out.startswith("database: localhost / cadocmgr_test")
    got = {n: (p["kind"], p["status"], p["initials"]) for n, p in _people(store).items()}
    assert got == {"Ann Bee": ("staff", "active", "AB"),
                   "Nina Rae": ("staff", "inactive", "NR"),
                   "Ann Brown": ("outside_person", "active", "ABR"),
                   "SCHUFF": ("company", "active", "SCHUFF"),
                   "Old Co": ("company", "inactive", "OC")}
    assert _people(store)["Ann Bee"]["role"] == "pm"
    n = len(store.list_audit(P))
    assert people_cli.main(["import", "--project", P, "--file", path, "--confirm"]) == 0
    out = capsys.readouterr().out
    assert out.count(": exists") == 5
    assert len(store.list_audit(P)) == n and len(store.list_directory(P)) == 5


def test_import_staff_not_in_firm_list_exit_1(store, tmp_path, capsys):
    path = _file(tmp_path, "people-ucsf.json", {"staff": [
        {"email": "new@nyase.com", "role": "staff", "name": "Nia Ewe"}]})
    assert people_cli.main(["import", "--project", P, "--file", path, "--confirm"]) == 1
    assert "new@nyase.com: not on the NYA list" in capsys.readouterr().out
    assert store.list_directory(P) == [] and store.list_firm_people() == []
    assert people_cli.main(["import", "--project", P, "--file", path, "--confirm",
                            "--create-firm-people"]) == 0
    (f,) = store.list_firm_people()
    assert (f["name"], f["source"], f["reviewState"]) == ("Nia Ewe", "manual", "kept")
    assert [p["name"] for p in store.list_directory(P)] == ["Nia Ewe"]


def test_import_inactive_member_has_no_access(store, tmp_path, capsys):
    p = _kept(store, "nr@nyase.com", "Nina Rae")
    store.set_firm_status(p["id"], "left", expected_version=p["version"], by=BY)
    path = _file(tmp_path, "people-ucsf.json", {"staff": [
        {"email": "nr@nyase.com", "role": "staff", "initials": "NR", "inactive": True},
        {"email": "jp@nyase.com", "role": "staff", "initials": "JP", "inactive": True,
         "name": "Jo Pal"}]})
    assert people_cli.main(["import", "--project", P, "--file", path, "--confirm",
                            "--create-firm-people"]) == 0
    got = {n: (x["status"], x["initials"]) for n, x in _people(store).items()}
    assert got == {"Nina Rae": ("former", "NR"), "Jo Pal": ("inactive", "JP")}
    for email in ("nr@nyase.com", "jp@nyase.com"):
        assert store.member_access(P, "", [email])[0] is None
        assert P not in store.memberships("", [email])
    # an active line for someone who left NYA is refused (words), exit 1
    path = _file(tmp_path, "p2.json", {"staff": [{"email": "nr@nyase.com", "role": "staff"}]})
    store.create_project("other-1", "Other", "acc", BY)
    assert people_cli.main(["import", "--project", "other-1", "--file", path,
                            "--confirm"]) == 1
    assert "refused: left NYA" in capsys.readouterr().out


def test_import_initials_conflict_exit_1(store, tmp_path, capsys):
    _kept(store, "ab@nyase.com", "Ann Brook")  # AB NYA-wide
    store.add_directory_person(P, "outside_person", name="Al Bo", initials="AB", by=BY)
    path = _file(tmp_path, "people-ucsf.json", {
        "staff": [{"email": "ab@nyase.com", "role": "staff"}],
        "outside": [{"name": "Cy Dee", "initials": "AB"}]})
    assert people_cli.main(["import", "--project", P, "--file", path]) == 1
    out = capsys.readouterr().out
    assert "conflict: initials AB held by Al Bo" in out
    assert out.count("conflict:") == 2
    assert people_cli.main(["import", "--project", P, "--file", path, "--confirm"]) == 1
    assert [p["name"] for p in store.list_directory(P)] == ["Al Bo"]


def test_import_refuses_tracked_or_malformed_file(store, tmp_path, monkeypatch, capsys):
    path = _file(tmp_path, "people-ucsf.json", {"staff": "nope"})
    assert people_cli.main(["import", "--project", P, "--file", path]) == 2
    path = _file(tmp_path, "broken.json", "{not json")
    assert people_cli.main(["import", "--project", P, "--file", path]) == 2
    monkeypatch.setattr(people_cli, "_git_ignored", lambda p: False)
    path = _file(tmp_path, "ok.json", {"staff": []})
    assert people_cli.main(["import", "--project", P, "--file", path]) == 2
    assert "not git-ignored" in capsys.readouterr().err


def test_unknown_project_exit_2(store, tmp_path, capsys):
    path = _file(tmp_path, "people-x.json", {"staff": []})
    assert people_cli.main(["import", "--project", "nope-1", "--file", path]) == 2
    assert "unknown project" in capsys.readouterr().err
    assert people_cli.main(["reserve-from-audit", "--project", "nope-1"]) == 2


# ------------------------------------------------------------------ reserve-from-audit

def _old_member(store, email, *, initials=None, set_to=None, role="staff"):
    """Audit rows as the code before the people directory wrote them; the member row is gone."""
    detail = {"email": email, "role": role}
    if initials:
        detail["initials"] = initials
    store.add_audit(P, BY, "member_added", detail)
    if set_to:
        store.add_audit(P, BY, "member_initials_set", {"email": email, "from": initials or "",
                                                       "to": set_to})
    store.add_audit(P, BY, "member_removed", {"email": email, "role": role})


def test_reserve_from_audit_finds_deleted_members(store, capsys):
    _old_member(store, "nr@nyase.com", initials="NA", set_to="NR")
    _old_member(store, "jp@nyase.com", initials="JP", role="pm")
    _kept(store, "nr@nyase.com", "Nina Rae")  # on the NYA list (initials NR)
    _kept(store, "still@nyase.com", "Stu Ill")
    store.upsert_member(P, "still@nyase.com", "staff", BY)  # a current member: not listed
    store.add_audit(P, BY, "member_added", {"email": "still@nyase.com", "role": "staff"})
    assert people_cli.main(["reserve-from-audit", "--project", P]) == 0
    out = capsys.readouterr().out
    assert "NR nr@nyase.com: initials NR (from member_initials_set" in out
    assert "JP jp@nyase.com: initials JP (from member_added" in out
    assert "still@" not in out and len(store.list_directory(P)) == 1
    assert people_cli.main(["reserve-from-audit", "--project", P, "--confirm",
                            "--by", BY]) == 0
    got = {p["email"]: (p["status"], p["initials"], p["role"]) for p in store.list_directory(P)}
    assert got["nr@nyase.com"] == ("inactive", "NR", "staff")
    assert got["jp@nyase.com"] == ("inactive", "JP", "pm")
    assert store.member_access(P, "", ["jp@nyase.com"])[0] is None
    assert "name them in the People tab" in capsys.readouterr().out
    # again: nothing left to re-add
    assert people_cli.main(["reserve-from-audit", "--project", P]) == 0
    assert "no deleted members" in capsys.readouterr().out


def test_reserve_from_audit_reports_sign_in_derived_initials_unknown(store, capsys):
    _old_member(store, "signin@nyase.com")  # initials derived at sign-in: never audited
    _old_member(store, "jp@nyase.com", initials="JP")
    assert people_cli.main(["reserve-from-audit", "--project", P, "--confirm"]) == 1
    out = capsys.readouterr().out
    assert ("signin@nyase.com: initials unknown (derived at sign-in, never audited): supply"
            " them in the import file") in out
    emails = {p["email"] for p in store.list_directory(P)}
    assert emails == {"jp@nyase.com"}  # the known one written, the unknown one not
