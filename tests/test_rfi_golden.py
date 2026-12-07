"""Golden RFI route responses (submittals plan, Task 1 Step 0; late hardening, harden-5 #9).

One InMemoryStore project (RFIs in every group, conditions-mode INC views with a decision, a
highlight rule, an internal column with a value) and the JSON of the RFI routes through the
app, compared with `tests/golden/rfi_routes.json`. Every later submittals task keeps that file
byte-identical with this test unedited: a difference means an RFI response changed.

Rewrite the file only on purpose: `UPDATE_RFI_GOLDEN=1 poetry run pytest tests/test_rfi_golden.py`.
"""
from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

from backend.conditions import project as cp
from tests import fixtures as fx
from tests.test_app import ADMIN_AUTH, AUTH, BASE, PM_AUTH, P, make
from tests.test_app_conditions import conditions

GOLDEN = Path(__file__).parent / "golden" / "rfi_routes.json"
R1 = fx.RFI_05887["id"]

# Values that differ run to run (wall-clock timings, generated ids); replaced by a marker.
VOLATILE_KEYS = {"generatedAt", "durationMs"}
# random uuid4 ids and highlight-rule ids ("hr_" + 6 hex)
_UUID4 = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b"
                    r"|\bhr_[0-9a-f]{6}\b")


def _extra(n: int, number: str, **changes) -> dict:
    return {**copy.deepcopy(fx.RFI_05887), "id": f"00000000-0000-0000-0000-00000901d00{n}",
            "customIdentifier": number, **changes}


CLOSED = _extra(1, "08001", status="closed", title="INC 3 - Closed slab edge question")
ANSWERED = _extra(2, "08002", status="answered", title="INC 3 - Answered rebar question")
VOID = _extra(3, "08003", status="void", title="INC 3 - Void")


def _scrub(obj, ids: dict[str, str]):
    if isinstance(obj, dict):
        return {k: ("<volatile>" if k in VOLATILE_KEYS else _scrub(v, ids)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v, ids) for v in obj]
    if isinstance(obj, str):
        return _UUID4.sub(lambda m: ids.setdefault(m.group(0), f"<id{len(ids) + 1}>"), obj)
    return obj


def _get(env, path, headers=AUTH):
    r = env.http.get(f"{BASE}{path}", headers=headers)
    return {"status": r.status_code, "body": r.json()}


def capture(clock, before=None) -> dict:
    env = conditions(make(clock, views=False,
                          rfis=[*fx.real_rfis(), CLOSED, ANSWERED, VOID]))
    # scope: assigned to the connected account, any status, so every group has rows
    v = env.store.get_settings_doc(P, "scope")["version"]
    env.store.put_settings_doc(P, "scope", {"rfi": {"v": 1, "kind": "rfi", "root": {
        "field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}}}, v,
        "admin@nya.com")
    cp.apply_rules(env.store, P, rederive_limit=None)
    if before is not None:
        before(env)
    http = env.http
    out: dict[str, dict] = {}
    # a highlight rule and an internal column (listed on INC 3) with one value
    r = http.post(f"{BASE}/highlight-rules", headers=PM_AUTH, json={
        "kind": "rfi", "name": "Slab", "color": "orange",
        "condition": {"v": 1, "kind": "rfi",
                      "root": {"field": "title", "op": "contains", "values": ["slab"]}}})
    assert r.status_code == 201, r.text
    r = http.post(f"{BASE}/internal-columns", headers=PM_AUTH, json={
        "name": "Hot", "type": "text", "scope": "project"})
    assert r.status_code == 201, r.text
    col = r.json()["column"]
    v = env.store.get_view_def(P, "inc-3")
    env.store.update_view(P, "inc-3", {"columns": [*v["columns"],
                                                   {"key": col["key"], "enabled": True}]},
                          v["version"], "admin@nya.com")
    r = http.put(f"{BASE}/views/inc-3/internal-values", headers=AUTH, json={
        "rfiId": R1, "columnId": col["id"], "value": "Glen", "expectedVersion": None})
    assert r.status_code == 200, r.text
    out["put internal value"] = {"status": r.status_code, "body": r.json()}

    out["views list"] = _get(env, "/views?kind=rfi")
    fields = "title,status,customIdentifier,receivedByNyaAt,respondedByNyaAt,nya:hot"
    for group in ("with_nya", "open_other", "closed", "all"):
        out[f"rows inc-3 {group}"] = _get(
            env, f"/views/inc-3/rows?group={group}&fields={fields}", PM_AUTH)
    out["rows inc-3 all staff"] = _get(env, f"/views/inc-3/rows?group=all&fields={fields}")
    out["rows inc-2 all *"] = _get(env, "/views/inc-2/rows?group=all&fields=*", PM_AUTH)
    out["inc3 log rows"] = _get(env, "/views/inc-3/rows?group=all&fields=inc3Log", PM_AUTH)
    out["coverage unlisted"] = _get(env, "/coverage/unlisted", PM_AUTH)
    out["find 5887"] = _get(env, "/rfis/find?number=5887")
    out["find 080"] = _get(env, "/rfis/find?number=080")
    out["detail"] = _get(env, f"/rfis/{R1}")
    out["internal overlay"] = _get(env, f"/views/inc-3/internal-values?rfiId={R1}")
    out["internal columns"] = _get(env, "/internal-columns?all=1", PM_AUTH)
    out["highlight rules"] = _get(env, "/highlight-rules")
    out["fields"] = _get(env, "/fields?kind=rfi")
    out["fields all"] = _get(env, "/fields?kind=rfi&all=1", ADMIN_AUTH)
    out["conditions schema"] = _get(env, "/conditions/schema?kind=rfi")

    rows = http.get(f"{BASE}/views/inc-3/rows?group=all&fields=title", headers=AUTH).json()
    row = next(x for b in ("review", "items") for x in rows[b])
    out["decide signature"] = {"id": row["id"], "signature": row["signature"]}
    r = http.post(f"{BASE}/views/inc-3/decisions", headers=AUTH, json={
        "rfiId": row["id"], "decision": "accepted",
        "expectedVersion": row["decisionVersion"], "signature": row["signature"]})
    out["decide"] = {"status": r.status_code, "body": r.json()}
    out["rows inc-3 all after decide"] = _get(
        env, f"/views/inc-3/rows?group=all&fields={fields}", PM_AUTH)
    return _scrub(out, {})


def _dump(data: dict) -> str:
    return json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def test_rfi_route_responses_match_golden(clock):
    got = _dump(capture(clock))
    if os.environ.get("UPDATE_RFI_GOLDEN") == "1":
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(got, encoding="utf-8", newline="\n")
    want = GOLDEN.read_text(encoding="utf-8")
    assert got == want, "an RFI route response changed (tests/golden/rfi_routes.json)"


def test_golden_capture_is_deterministic(clock):
    from tests.fakes import FakeClock
    assert _dump(capture(clock)) == _dump(capture(FakeClock()))
