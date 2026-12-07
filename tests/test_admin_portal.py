"""Pure admin-portal helpers: settings allow-list, health classification, audit words, CSV."""
from __future__ import annotations

import ast
import json
import pathlib
from datetime import datetime, timezone

import pytest

from backend import admin_portal as ap
from backend import internal_columns
from backend.settings import Settings
from backend.store import DECISION_AUDIT_ACTION, SETTINGS_AUDIT_ACTIONS

UTC = timezone.utc
BACKEND = pathlib.Path(__file__).resolve().parents[1] / "backend"


def _settings(**kw) -> Settings:
    base = dict(app_env="prod", bind_host="0.0.0.0", aps_client_id="client-id",
                aps_client_secret="SECRET-A", aps_redirect_uri="https://x/callback",
                frontend_origins=("https://app.example",), pg_host="db.example.azure.com",
                pg_db="cadocmgr", pg_user="SECRET-D", entra_tenant_id="t",
                entra_api_audience="a", auth_mode="entra",
                firm_admins=frozenset({"a@x.com"}), firm_principals=frozenset({"p@x.com"}),
                token_enc_keys=("SECRET-C", "SECRET-E"), pg_password="SECRET-B")
    base.update(kw)
    return Settings(**base)


SCHED = {"enabled": True, "every": 600, "fullEvery": 86400, "incrementalHours": [6, 20],
         "fullHours": [1, 5], "maxConcurrent": 2, "lastTickAt": None, "projects": {}}


def _overview(settings=None, **kw):
    args = dict(app_version="1.2.3", scheduler=SCHED, prewarm_enabled=True,
                prewarm_pool_size=2, group_build_wait=2.0, catalog_source_env_set=False)
    args.update(kw)
    return ap.settings_overview(settings or _settings(), **args)


# ------------------------------------------------------------------ settings


def test_settings_overview_allow_list_only():
    out = _overview()
    text = json.dumps(out)
    for secret in ("SECRET-A", "SECRET-B", "SECRET-C", "SECRET-D", "SECRET-E"):
        assert secret not in text
    assert set(out) == set(ap.SETTINGS_ALLOWED)
    assert list(out) == list(ap.SETTINGS_ALLOWED)
    assert out["appVersion"] == "1.2.3"
    assert out["apsClientId"] == "client-id"
    assert out["firmAdmins"] == ["a@x.com"]


def test_settings_overview_token_keys_counted_not_shown():
    out = _overview()
    assert out["tokenEncryptionKeys"] == 2
    assert out["tokenPlaintextAllowed"] is False
    out = _overview(_settings(app_env="dev", token_enc_keys=(), token_plaintext_allowed=True))
    assert out["tokenEncryptionKeys"] == 0
    assert out["tokenPlaintextAllowed"] is True


def test_settings_overview_db_kind_local_vs_azure():
    assert _overview()["databaseKind"] == "azure"
    out = _overview(_settings(pg_host="localhost", pg_db="cadocmgr_dev"))
    assert out["databaseKind"] == "local"
    assert out["databaseHost"] == "localhost"
    assert out["databaseName"] == "cadocmgr_dev"


def test_settings_overview_has_no_catalog_source():
    out = _overview()
    assert out["fieldCatalogSourceIgnored"] is False
    assert _overview(catalog_source_env_set=True)["fieldCatalogSourceIgnored"] is True
    keys = [k for k in out if "catalog" in k.lower()]
    assert keys == ["fieldCatalogSourceIgnored"]
    src = (BACKEND / "admin_portal.py").read_text(encoding="utf-8")
    assert "default_source" not in src
    assert "os.environ" not in src  # pure: the route passes the environment flag in


def test_settings_overview_scheduler_off_and_effective_values():
    out = _overview(scheduler=None, prewarm_enabled=False, prewarm_pool_size=3,
                    group_build_wait=5.0)
    assert out["schedulerEnabled"] is False
    assert out["syncEverySeconds"] is None
    assert out["viewPrewarm"] is False
    assert out["prewarmPoolSize"] == 3
    assert out["groupBuildWaitSeconds"] == 5.0
    on = _overview()
    assert on["schedulerEnabled"] is True
    assert on["syncEverySeconds"] == 600
    assert on["incrementalSyncHoursPt"] == [6, 20]


# ------------------------------------------------------------------ health

NOW = datetime(2026, 12, 5, 18, 0, tzinfo=UTC)  # 10:00 PT
NIGHT = datetime(2026, 12, 6, 7, 0, tzinfo=UTC)  # 23:00 PT
PROJ = {"id": "p1", "name": "UCSF", "status": "active",
        "connector_settings": {"project_id": "acc-1"}}
IDENT = {"user_id": "u1", "name": "NYA", "connected": True}
OK_HEALTH = {"running": False, "lastIncrementalSuccessAt": "2026-12-05T17:55:00+00:00",
             "lastFullSuccessAt": "2026-12-05T10:00:00+00:00", "lastError": None,
             "stale": False}
HOURS = (6, 20)


def _h(project=PROJ, identity=IDENT, health=OK_HEALTH, sched=None, running=False, now=NOW):
    return ap.classify_health(project, identity, health, sched, running, now=now,
                              incremental_hours=HOURS)


def test_classify_health_ok_shape():
    out = _h()
    assert out == {"state": "ok", "reason": None, "frozenSince": None}


def test_classify_health_order():
    err = {**OK_HEALTH, "lastError": "boom", "stale": True}
    backoff = {"result": "backoff", "failures": 3, "skipTicks": 2, "clearRequested": False}
    assert _h(health=err, sched=backoff, running=True)["state"] == "running"
    assert _h(health={**err, "running": True}, sched=backoff)["state"] == "running"
    assert _h(health=err, sched=backoff)["state"] == "error"
    assert _h(health={**err, "lastError": None}, sched=backoff)["state"] == "backoff"
    assert _h(health={**OK_HEALTH, "stale": True})["state"] == "stale"
    assert _h(health={**OK_HEALTH, "stale": True}, now=NIGHT)["state"] == "stale"
    # the order the rows sort by
    assert ap.HEALTH_ORDER == ("error", "backoff", "disconnected", "stale", "not_syncable",
                               "running", "off_hours", "ok")


def test_classify_health_backoff_cleared_or_zero_failures_is_not_backoff():
    assert _h(sched={"result": "started", "failures": 0, "skipTicks": 0})["state"] == "ok"
    sched = {"result": "backoff", "failures": 2, "skipTicks": 1, "clearRequested": True}
    assert _h(sched=sched)["state"] == "ok"


NEVER = {"running": False, "lastIncrementalSuccessAt": None, "lastFullSuccessAt": None,
         "lastError": None, "stale": True}


@pytest.mark.parametrize("project,identity,reason", [
    ({**PROJ, "status": "archived"}, IDENT, "archived"),
    ({**PROJ, "connector_settings": {}}, IDENT, "no_platform_project"),
    (PROJ, None, "not_connected"),
    (PROJ, {**IDENT, "connected": False}, "not_connected"),
    (PROJ, {**IDENT, "user_id": None}, "not_identified"),
])
def test_classify_health_not_syncable_reasons(project, identity, reason):
    out = _h(project=project, identity=identity, health=NEVER)
    assert out == {"state": "not_syncable", "reason": reason, "frozenSince": None}


def test_classify_health_disconnected_after_sync_needs_attention():
    gone = {**IDENT, "connected": False}
    synced = {**OK_HEALTH, "lastFullSuccessAt": None, "stale": True,
              "lastError": "acc_disconnected"}
    out = _h(identity=gone, health=synced)
    assert out["state"] == "disconnected"
    assert out["frozenSince"] == "2026-12-05T17:55:00+00:00"
    # unconfirmed account counts as gone too
    assert _h(identity={**IDENT, "user_id": None}, health=synced)["state"] == "disconnected"
    # the latest of the two successes
    both = {**synced, "lastFullSuccessAt": "2026-12-05T18:30:00Z"}
    assert _h(identity=gone, health=both)["frozenSince"] == "2026-12-05T18:30:00+00:00"
    # ranked above stale, counted as needing attention
    order = ap.HEALTH_ORDER
    assert order.index("disconnected") < order.index("stale")
    summary = ap.attention_summary(["disconnected", "ok", "stale", "off_hours", "running"])
    assert summary == {"needAttention": 2, "upToDate": 1}
    # never synced -> not set up; archived -> archived
    assert _h(identity=gone, health=NEVER)["state"] == "not_syncable"
    arch = _h(project={**PROJ, "status": "archived"}, identity=gone, health=synced)
    assert arch == {"state": "not_syncable", "reason": "archived", "frozenSince": None}


def test_classify_health_off_hours_only_when_otherwise_ok():
    assert _h(now=NIGHT) == {"state": "off_hours", "reason": None, "frozenSince": None}
    assert _h(now=NOW)["state"] == "ok"
    assert _h(now=NIGHT, health={**OK_HEALTH, "lastError": "x"})["state"] == "error"
    assert _h(now=NIGHT, running=True)["state"] == "running"
    never = _h(now=NIGHT, identity=None, health=NEVER)
    assert never["state"] == "not_syncable"


def test_health_sort_key_problems_first_then_name():
    rows = [("ok", "A"), ("error", "Z"), ("stale", "B"), ("backoff", "C"), ("ok", "a0")]
    rows.sort(key=lambda r: ap.health_sort_key(r[0], r[1]))
    assert rows == [("error", "Z"), ("backoff", "C"), ("stale", "B"), ("ok", "A"),
                    ("ok", "a0")]


# ------------------------------------------------------------------ audit labels


def _call_name(node: ast.Call) -> str | None:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else None)


# action argument position per audit writer (the `conn` argument counts)
_AUDIT_CALLS = {"_audit": 3, "add_audit": 2, "_audit_view": 3}
# non-literal action expressions in use and where their values come from (below)
_KNOWN_ACTION_EXPRS = {"action", "DECISION_AUDIT_ACTION", "SETTINGS_AUDIT_ACTIONS[key]",
                       "fr.REVIEW_AUDIT[c['state']]"}  # firm_rules.AUDIT_ACTIONS


def _literals(node) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _literals(node.body) | _literals(node.orelse)
    return set()


def _code_audit_actions() -> set[str]:
    actions: set[str] = set()
    unknown: set[str] = set()
    for path in BACKEND.rglob("*.py"):
        if path.name == "admin_portal.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) in _AUDIT_CALLS:
                pos = _AUDIT_CALLS[_call_name(node)]
                if len(node.args) <= pos:
                    continue  # a definition-like call (keywords) is checked by hand
                arg = node.args[pos]
                lits = _literals(arg)
                if lits:
                    actions |= lits
                else:
                    unknown.add(ast.unparse(arg))
            # `action = "..."` (plan_rule_update and friends) feed the `action` variable
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == "action"):
                actions |= _literals(node.value)
    assert unknown <= _KNOWN_ACTION_EXPRS, (
        f"new non-literal audit action expressions {sorted(unknown - _KNOWN_ACTION_EXPRS)}:"
        " list their values in this test")
    from backend import firm_rules

    actions |= {DECISION_AUDIT_ACTION, *SETTINGS_AUDIT_ACTIONS.values(),
                *internal_columns.AUDIT_ACTIONS, *firm_rules.AUDIT_ACTIONS}
    return actions


def test_every_audit_action_has_a_label():
    actions = _code_audit_actions()
    assert {"decision_set", "view_created", "view_updated", "view_deleted", "field_updated",
            "option_updated", "member_added", "disconnected",
            "highlight_rule_enabled"} <= actions  # the scan itself works
    missing = sorted(a for a in actions if a not in ap.AUDIT_LABELS)
    assert not missing, f"audit actions without a label in admin_portal.AUDIT_LABELS: {missing}"


def test_every_labelled_action_is_in_exactly_one_group():
    assert set(ap.AUDIT_GROUPS) == {"Decisions", "Views and rules", "Fields",
                                    "Members and access", "Connection and sync",
                                    "Exports and downloads", "Other"}
    seen: dict[str, int] = {}
    for actions in ap.AUDIT_GROUPS.values():
        for a in actions:
            seen[a] = seen.get(a, 0) + 1
    assert set(seen) == set(ap.AUDIT_LABELS)
    assert all(n == 1 for n in seen.values())


def test_audit_label_fallback_humanizes():
    assert ap.audit_label("member_added") == "Member added"
    assert ap.audit_label("brand_new_thing") == "Brand new thing"


# ------------------------------------------------------------------ audit summaries

NAMES = ap.AuditNames(
    projects={"p1": "UCSF"},
    rfis={"r-uuid": "05221"},
    views={"v-uuid": ("INC 3", "shared"), "v-priv": ("My secret view", "private")},
    fields={"f-key": "Trade Partner"},
    options={"o-id": "Steel"},
)


def _e(action, detail, project="p1"):
    return {"id": 1, "at": "2026-12-05T18:00:00+00:00", "by": "a@x.com", "projectId": project,
            "action": action, "detail": detail}


def test_audit_summary_uses_names_never_ids():
    text = ap.audit_summary(_e("decision_set", {"view": "v-uuid", "rfi": "r-uuid",
                                                "from": None, "to": "accepted"}), NAMES)
    assert text == "Accepted RFI 05221 in INC 3"
    assert "uuid" not in text


def test_audit_summary_unresolved_ids_are_worded():
    text = ap.audit_summary(_e("decision_set", {"view": "v-gone", "rfi": "r-gone",
                                                "from": "accepted", "to": None}), NAMES)
    assert "an RFI no longer stored" in text
    assert "a deleted view" in text
    assert "gone" not in text


def test_audit_summary_unknown_action_generic():
    entry = _e("brand_new_thing", {"x": "some-id"})
    assert ap.audit_summary(entry, NAMES) == "Details are in the export"
    assert ap.audit_label("brand_new_thing") == "Brand new thing"


def test_audit_summary_private_view_not_named():
    text = ap.audit_summary(_e("decision_set", {"view": "v-priv", "rfi": "r-uuid",
                                                "from": None, "to": "rejected"}), NAMES)
    assert "a private view" in text
    assert "secret" not in text


def test_audit_summary_tolerates_bad_details():
    for action in ap.AUDIT_LABELS:
        for detail in (None, {}, {"before": "x", "after": 3, "changes": "y"}, [1, 2]):
            assert isinstance(ap.audit_summary(_e(action, detail), NAMES), str)


# a realistic detail per action (shapes from pg_store / store / app*), with sentinel ids in
# every key that is not a ref key: they must never reach the summary
SENTINEL = "ZZ-ID-ZZ"
SAMPLES = {
    "decision_set": {"view": "v-uuid", "rfi": "r-uuid", "from": None, "to": "accepted"},
    "view_created": {"id": SENTINEL, "before": None,
                     "after": {"name": "INC 3", "visibility": "shared"}},
    "view_updated": {"id": SENTINEL, "before": {"name": "INC 3", "visibility": "shared"},
                     "after": {"name": "INC 3b", "visibility": "shared"}},
    "view_deleted": {"id": SENTINEL, "before": {"name": "Old", "visibility": "private"},
                     "after": None},
    "views_reordered": {"before": [SENTINEL], "after": [SENTINEL]},
    "views_created_from_starter": {"starter": SENTINEL},
    "field_updated": {"key": "f-key", "before": {"name": "Trade", "hidden": False},
                      "after": {"name": "Trade Partner", "hidden": False}},
    "option_updated": {"key": "f-key", "option": "o-id",
                       "before": {"name": "Steel", "hidden": False},
                       "after": {"name": "Steel", "hidden": True}},
    "member_added": {"email": "s@x.com", "role": "staff", "initials": "SX"},
    "role_changed": {"email": "s@x.com", "from": "staff", "to": "pm"},
    "member_removed": {"email": "s@x.com", "role": "pm"},
    "member_initials_set": {"email": "s@x.com", "from": "", "to": "SX"},
    "member_name_filled": {"email": "s@x.com", "nameSet": True, "initials": "SX"},
    "connected": {"name": "NYA ACC", "email": "acc@x.com"},
    "disconnected": {"reason": "refresh_failed"},
    "connection_user_set": {"name": "NYA ACC", "email": "acc@x.com"},
    "connection_user_cleared": {},
    "platform_project_set": {"name": "UCSF ACC", "region": "US", "changed": True},
    "project_created": {"name": "UCSF", "connector": "acc"},
    "project_updated": {"changes": {"name": {"from": "A", "to": "B"}}},
    "internal_column_created": {"column": SENTINEL, "name": "Notes", "type": "text",
                                "scope": "view", "view": "v-uuid"},
    "internal_column_updated": {"column": SENTINEL, "before": {"name": "N", "options": []},
                                "after": {"name": "Notes", "options": []}},
    "internal_column_archived": {"column": SENTINEL, "name": "Notes"},
    "internal_value_set": {"column": SENTINEL, "columnName": "Notes", "view": "v-uuid",
                           "viewName": "INC 3", "rfi": "r-uuid", "rfiNumber": "05221",
                           "before": None, "after": "hi", "version": 1},
    "internal_values_read": {"column": SENTINEL, "columnName": "Notes", "count": 4},
    "internal_column_converted": {"from": [{"column": SENTINEL, "view": "v-uuid",
                                            "name": "Engr", "viewName": "INC 2"},
                                           {"column": SENTINEL, "view": "v-uuid",
                                            "name": "Engr", "viewName": "INC 3"}],
                                  "to": SENTINEL, "name": "Engr", "matched": 212,
                                  "matchedInactive": 0, "unmatched": [], "ambiguous": [],
                                  "conflicting": [], "tooMany": []},
    "cell_lock_taken_over": {"column": SENTINEL, "columnName": "Notes", "view": "v-uuid",
                             "viewName": "INC 3", "rfi": "r-uuid", "rfiNumber": "05221",
                             "from": "Ann Lee", "to": "Pat PM"},
    "highlight_rule_created": {"kind": "rfi", "id": SENTINEL, "name": "Late", "before": None,
                               "after": {"id": SENTINEL, "name": "Late"}},
    "attachments_downloaded": {"rfiId": "r-uuid", "kind": "zip", "files": 3,
                               "names": ["a.pdf"]},
    "rfis_exported": {"kind": "excel", "view": SENTINEL, "group": "1", "rows": 12},
    "item_kinds_set": {"before": ["rfi"], "after": ["rfi", "submittal"]},
    "log_review_days_set": {"before": {"inc3-submittals": 21}, "after": {"inc3-submittals": 14},
                            "itemKind": "submittal"},
    "submittal_scope_updated": {"before": None,
                                "after": {"v": 1, "kind": "submittal", "root": {"all": []}}},
    "nya_parties_updated": {"before": [["company", SENTINEL]],
                            "after": [["company", SENTINEL], ["role", SENTINEL + "2"]],
                            "addedNames": ["NYA Engineering"], "removedNames": [],
                            "marked": 3, "unmarked": 0},
}


class _Recording(dict):
    def __init__(self, data, log):
        super().__init__(data)
        self._log = log

    def get(self, key, default=None):
        self._log.append(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self._log.append(key)
        return super().__getitem__(key)

    def __contains__(self, key):
        self._log.append(key)
        return super().__contains__(key)


def test_audit_ref_keys_cover_summary():
    looked_up: list = []
    names = ap.AuditNames(
        projects=_Recording(NAMES.projects, looked_up), rfis=_Recording(NAMES.rfis, looked_up),
        views=_Recording(NAMES.views, looked_up), fields=_Recording(NAMES.fields, looked_up),
        options=_Recording(NAMES.options, looked_up))
    for action, detail in SAMPLES.items():
        ref_values = {str(detail[k]) for k in ap.AUDIT_REF_KEYS if k in detail}
        looked_up.clear()
        text = ap.audit_summary(_e(action, detail, project=None), names)
        assert SENTINEL not in text, action
        assert "uuid" not in text and "o-id" not in text and "f-key" not in text, (action, text)
        assert text != "Details are in the export", action
        assert "view a private view" not in text, text
        # every id looked up in a name map came from a ref key of the detail
        assert set(map(str, looked_up)) <= ref_values, (action, looked_up)


def test_audit_ids_full_entries_and_refs():
    entries = [
        _e("decision_set", SAMPLES["decision_set"]),
        _e("option_updated", SAMPLES["option_updated"], project="p2"),
        {"id": 3, "at": "x", "projectId": "p1", "action": "attachments_downloaded",
         "refs": {"rfiId": "r-2"}},
        _e("member_added", SAMPLES["member_added"], project=None),
    ]
    out = ap.audit_ids(entries)
    assert out["p1"] == {"rfis": {"r-uuid", "r-2"}, "views": {"v-uuid"}, "fields": set(),
                         "options": set()}
    assert out["p2"] == {"rfis": set(), "views": set(), "fields": {"f-key"},
                         "options": {"o-id"}}
    assert None not in out


def test_resolve_names_scoped_per_project(monkeypatch):
    """Ids are project-scoped: two projects with view "inc-3" (and the same RFI / field /
    option ids) each get their own names."""
    from types import SimpleNamespace

    from backend import app_admin

    data = {"p1": {"views": {"inc-3": ("INC 3 east", "shared")}, "rfis": {"r1": "001"},
                   "label": "Trade", "opt": "Steel"},
            "p2": {"views": {"inc-3": ("INC 3 west", "shared")}, "rfis": {"r1": "999"},
                   "label": "Vendor", "opt": "Glass"}}

    class Store:
        def rfi_numbers(self, pid, ids):
            return {k: v for k, v in data[pid]["rfis"].items() if k in ids}

        def view_names(self, pid, ids):
            return {k: v for k, v in data[pid]["views"].items() if k in ids}

    def catalog(store, pid):
        opt = SimpleNamespace(id="o1", label=data[pid]["opt"])
        other = SimpleNamespace(key="f2", label="Other", options=[
            SimpleNamespace(id="o1", label="Other option")])
        return SimpleNamespace(fields=[
            SimpleNamespace(key="f1", label=data[pid]["label"], options=[opt]), other])

    monkeypatch.setattr(app_admin.CATALOGS, "get", catalog)
    entries = [_e(a, d, project=p) for p in ("p1", "p2") for a, d in (
        ("decision_set", {"view": "inc-3", "rfi": "r1", "from": None, "to": "accepted"}),
        ("option_updated", {"key": "f1", "option": "o1", "before": {"hidden": False},
                            "after": {"hidden": True}}))]
    names = app_admin.resolve_names(Store(), ap.audit_ids(entries),
                                    {"p1": {"name": "East"}, "p2": {"name": "West"}})
    out = [ap.audit_summary(e, names) for e in entries]
    assert out[0] == "Accepted RFI 001 in INC 3 east"
    assert out[2] == "Accepted RFI 999 in INC 3 west"
    assert '"Steel"' in out[1] and '"Trade"' in out[1]
    assert '"Glass"' in out[3] and '"Vendor"' in out[3]
    rows = list(ap.audit_csv_rows(entries, names))
    assert [r[3] for r in rows] == ["East", "East", "West", "West"]


# ------------------------------------------------------------------ CSV


@pytest.mark.parametrize("raw", ["=1+1", "+x", "-x", "@x", "\tx", "\rx"])
def test_csv_cell_guards_formulas(raw):
    assert ap.csv_cell(raw) == "'" + raw


def test_csv_cell_plain_and_none():
    assert ap.csv_cell("hello") == "hello"
    assert ap.csv_cell(None) == ""
    assert ap.csv_cell(5) == "5"


def test_audit_csv_rows_has_raw_detail_json():
    detail = {"view": "v-uuid", "rfi": "r-uuid", "from": None, "to": "accepted"}
    rows = list(ap.audit_csv_rows([_e("decision_set", detail)], NAMES))
    assert len(rows) == 1
    row = dict(zip(ap.CSV_HEADER, rows[0]))
    assert ap.CSV_HEADER == ("at_utc", "at_pt", "by", "project", "action", "label",
                             "summary", "detail_json")
    assert row["at_utc"] == "2026-12-05T18:00:00+00:00"
    assert row["at_pt"] == "2026-12-05 10:00 PT"
    assert row["project"] == "UCSF"
    assert row["label"] == ap.audit_label("decision_set")
    assert row["summary"] == "Accepted RFI 05221 in INC 3"
    assert json.loads(row["detail_json"]) == detail
    firm = dict(zip(ap.CSV_HEADER, next(ap.audit_csv_rows(
        [_e("audit_exported", {"rows": 3}, project=None)], NAMES))))
    assert firm["project"] == "Firm-wide"
    # formula guard applies to every cell
    evil = dict(zip(ap.CSV_HEADER, next(ap.audit_csv_rows(
        [{**_e("member_added", {"email": "=cmd@x.com", "role": "pm"}), "by": "=evil"}],
        NAMES))))
    assert evil["by"] == "'=evil"
    assert not evil["summary"].startswith("=")


def test_pt_text():
    assert ap.pt_text("2026-12-05T18:00:00Z") == "2026-12-05 10:00 PT"
    assert ap.pt_text(datetime(2026, 7, 1, 19, 30, tzinfo=UTC)) == "2026-07-01 12:30 PT"
    assert ap.pt_text(None) == ""
    assert ap.utc_iso("2026-12-05T10:00:00-08:00") == "2026-12-05T18:00:00+00:00"


# ------------------------------------------------------------------ submittals (Task 2)

def test_submittal_audit_actions_labelled():
    groups = [g for g, acts in ap.AUDIT_GROUPS.items()
              for a in acts if a in ("item_kinds_set", "submittal_scope_updated",
                                     "nya_parties_updated")]
    assert len(groups) == 3
    for action in ("item_kinds_set", "submittal_scope_updated", "nya_parties_updated"):
        assert ap.AUDIT_LABELS[action]
        assert sum(action in acts for acts in ap.AUDIT_GROUPS.values()) == 1
    on = ap.audit_summary(_e("item_kinds_set", SAMPLES["item_kinds_set"]), NAMES)
    off = ap.audit_summary(_e("item_kinds_set", {"before": ["rfi", "submittal"],
                                                 "after": ["rfi"]}), NAMES)
    assert (on, off) == ("Turned on Submittals", "Turned off Submittals")
    assert ap.audit_summary(_e("submittal_scope_updated", {}), NAMES) ==         "Changed the submittal scope"


def test_nya_parties_summary_names_without_ids():
    text = ap.audit_summary(_e("nya_parties_updated", SAMPLES["nya_parties_updated"]), NAMES)
    assert text == "Changed NYA's submittal parties: added NYA Engineering; 3 marked, 0 unmarked"
    assert SENTINEL not in text
    bare = ap.audit_summary(_e("nya_parties_updated", {
        "before": [["company", SENTINEL]], "after": [["role", SENTINEL + "2"]]}), NAMES)
    assert bare == "Changed NYA's submittal parties: 1 parties added, 1 removed"
    assert SENTINEL not in bare


def test_submittal_decision_summary():
    names = ap.AuditNames(views={"v-uuid": ("All submittals", "shared")},
                          rfis={"s-uuid": "RFI-LOOKALIKE"},
                          submittal_numbers={"s-uuid": "00280"})
    detail = {"view": "v-uuid", "rfi": "s-uuid", "from": None, "to": "accepted",
              "itemKind": "submittal"}
    assert ap.audit_summary(_e("decision_set", detail), names) ==         "Accepted Submittal 00280 in All submittals"
    gone = ap.audit_summary(_e("decision_set", {**detail, "rfi": "s-gone"}), names)
    assert gone == "Accepted a submittal no longer stored in All submittals"
    rfi = ap.audit_summary(_e("decision_set", {"view": "v-uuid", "rfi": "r-uuid", "from": None,
                                               "to": "accepted"}), NAMES)
    assert rfi == "Accepted RFI 05221 in INC 3"
    ids = ap.audit_ids([_e("decision_set", detail), _e("decision_set", SAMPLES["decision_set"])])
    assert ids["p1"]["submittals"] == {"s-uuid"} and ids["p1"]["rfis"] == {"r-uuid"}


def test_resolve_names_submittal_numbers():
    from backend import app_admin

    class Store:
        def submittal_numbers(self, pid, ids):
            return {"s1": "00280", "s2": None}

        def view_names(self, pid, ids):
            return {}

    entries = [_e("decision_set", {"view": "v", "rfi": "s1", "from": None, "to": "rejected",
                                   "itemKind": "submittal"})]
    names = app_admin.resolve_names(Store(), ap.audit_ids(entries), {"p1": {"name": "P"}})
    assert ap.audit_summary(entries[0], names) == "Rejected Submittal 00280 in a deleted view"


# ------------------------------------------------------------------ submittals (Task 10)

def test_submittal_download_and_value_summaries():
    names = ap.AuditNames(views={"v-uuid": ("All submittals", "shared")},
                          rfis={"s-uuid": "RFI-LOOKALIKE"},
                          submittal_numbers={"s-uuid": "00280"})
    download = {"itemKind": "submittal", "itemId": "s-uuid", "kind": "file", "files": 1,
                "names": ["Shop.pdf"]}
    assert ap.audit_summary(_e("attachments_downloaded", download), names) == \
        "Downloaded 1 attachments of Submittal 00280"
    gone = ap.audit_summary(_e("attachments_downloaded", {**download, "itemId": "x"}), names)
    assert gone == "Downloaded 1 attachments of a submittal no longer stored"
    value = {"column": "engr", "columnName": "Engr", "view": "v-uuid", "viewName": "All",
             "rfi": "s-uuid", "itemKind": "submittal", "itemNumber": "00280",
             "before": None, "after": "AB", "version": 1}
    assert ap.audit_summary(_e("internal_value_set", value), names) == \
        'Set NYA column "Engr" on Submittal 00280 in All submittals'
    stale = ap.audit_summary(_e("internal_value_set", {**value, "rfi": "s-gone"}), names)
    assert stale == 'Set NYA column "Engr" on Submittal 00280 in All submittals'
    ids = ap.audit_ids([_e("attachments_downloaded", download)])
    assert ids["p1"]["submittals"] == {"s-uuid"} and ids["p1"]["rfis"] == set()
    # RFI rows are worded as before
    assert ap.audit_summary(_e("attachments_downloaded", SAMPLES["attachments_downloaded"]),
                            NAMES) == "Downloaded 3 attachments of RFI 05221"


def test_cell_lock_taken_over_summary():
    """Cell locks (migration 24): a take-over between two people reads like a value write."""
    text = ap.audit_summary(_e("cell_lock_taken_over", SAMPLES["cell_lock_taken_over"]), NAMES)
    assert text.startswith('Took over editing NYA column "Notes" on RFI 05221')
    assert text.endswith(" from Ann Lee")
    assert ap.audit_label("cell_lock_taken_over") == "NYA cell edit taken over"
    no_view = {k: v for k, v in SAMPLES["cell_lock_taken_over"].items()
               if k not in ("view", "viewName", "from")}
    assert ap.audit_summary(_e("cell_lock_taken_over", no_view), NAMES) ==         'Took over editing NYA column "Notes" on RFI 05221'


def test_internal_column_converted_summary():
    """Text -> Person (people-directory Task 5b): names, counts, never an id."""
    text = ap.audit_summary(_e("internal_column_converted",
                               SAMPLES["internal_column_converted"]), NAMES)
    assert text == 'Converted 2 Text columns "Engr" into a Person column (212 teams)'
    assert ap.audit_label("internal_column_converted") == "NYA Text columns converted to Person"
