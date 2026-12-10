""""What counts as NYA": read / preview / confirm (plan
`docs/superpowers/plans/2026-12-09-shared-nya-parties.md`, D3), shared by the routes
(`app_conditions`, `/settings/nya`) and `conditions_cli nya-parties`.

- `current`: the saved document (or, while none is saved, today's setting as a document: the
  old submittal picks `nya_parties:submittal`, companies without their people, so a first
  confirm of it changes nothing), the resolved people and the names.
- `preview`: what a proposed document would change, writing nothing: RFIs from a dry-run
  re-derivation of "Received by NYA" over the stored activity logs with the received rule's
  `{"ref": "connection"}` people values switched to `{"ref": "nya"}`; submittals from the
  rule pass's dry run. `previewHash` pins the result.
- `apply`: under the RFI sync lock, then the submittal sync lock (one wait budget; busy ->
  `sync_running`, nothing written); recomputes the preview (a different hash ->
  `preview_stale`), writes the document (`stale_settings` on another version) and, on the
  first confirm, the received rule's switch in one transaction with one `nya_parties_updated`
  audit row, then applies the enabled kinds' rules. Removed picks wait in the document's
  `pendingRemovals` until a submittal pass undid their marks.

Marks stay: an RFI or submittal that starts counting stays listed even if the setting changes
later (only a removed pick undoes submittal marks it alone made, as before).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import time
from datetime import datetime

from backend import item_kinds, nya_parties, submittal_parties, sync_core
from backend.conditions import project as cproject
from backend.conditions.history import nya_ref_rule

logger = logging.getLogger(__name__)

RECEIVED_KEY = "received:rfi"
LOCK_WAIT = 45.0  # both locks together (the browser gives up at 120 s)
LOCK_RETRY = 1.0
EXAMPLES = 10
CANT_SEE = ("ACC doesn't let this app read a company's full member list. People are added "
            "here once they show up in an RFI or submittal, or in an imported Submittals "
            "export. Add anyone missing by hand.")
HOW_WORDS = {"pick": "Picked", "added": "Added by hand"}


class Refused(Exception):
    """A preview / confirm that can't go ahead: `code` (API error code), `status`."""

    def __init__(self, code: str, status: int = 409, message: str = ""):
        super().__init__(message or code)
        self.code, self.status, self.message = code, status, message or code


def _connection(store, pid: str) -> tuple[str | None, str]:
    ident = store.get_acc_identity(pid) or {}
    return ident.get("user_id") or None, ident.get("name") or ""


def seeded_doc(store, pid: str) -> dict:
    """Today's setting as a document: the old submittal picks (companies without their
    people, as they count today)."""
    old = store.get_settings_doc(pid, submittal_parties.CONFIG_KEY).get("value")
    picks = []
    for kind, pid_ in sorted(submittal_parties.normalize_setup(old)):
        if kind not in nya_parties.PICK_KINDS:
            continue
        pick = {"kind": kind, "id": pid_}
        if kind == "company":
            pick["members"] = False
        picks.append(pick)
    return {"v": nya_parties.DOC_VERSION, "picks": picks,
            "people": {"added": [], "removed": []}, "names": {}}


def current(store, pid: str) -> dict:
    """`{version, saved, doc, connection, picks, people, note}` for setup (names, never shown
    ids; keys are for the browser to send back)."""
    stored = nya_parties.stored_doc(store, pid)
    doc = stored.get("value")
    saved = doc is not None
    doc = nya_parties.check_doc(doc if saved else seeded_doc(store, pid))
    conn, conn_name = _connection(store, pid)
    nya = nya_parties.load(store, pid, doc=doc, connection_id=conn, identity_read=False)
    return {"version": stored["version"], "saved": saved, "doc": doc,
            "answersByPeople": bool(doc.get("answersByPeople")),
            "connection": conn_name or "This project's ACC login",
            **_resolved(store, pid, doc, nya), "options": _options(store, pid),
            "note": CANT_SEE}


def _options(store, pid: str) -> dict:
    """What setup can pick: named companies / roles (RFI activity and submittal lookups) and
    the stored ACC people with their company (names only; keys for the browser to send back;
    unnamed ones are left out)."""
    groups = [{"key": k, "kind": k.split(":", 1)[0], "name": n}
              for k, n in nya_parties.lookup_names(store, pid).items()]
    companies = store.get_companies(pid)
    people = [{"key": u, "name": n, "company": companies.get(u) or ""}
              for u, n in store.get_people(pid).items() if n]
    key = lambda o: o["name"].casefold()  # noqa: E731
    return {"groups": sorted(groups, key=key), "people": sorted(people, key=key)[:3000]}


def _resolved(store, pid: str, doc: dict, nya) -> dict:
    names = {**nya_parties.lookup_names(store, pid), **doc.get("names", {})}
    people_names = store.get_people(pid)
    companies = store.get_companies(pid)
    picks = [{"key": f"{p['kind']}:{p['id']}", "kind": p["kind"],
              "name": names.get(f"{p['kind']}:{p['id']}")
              or (people_names.get(p["id"]) if p["kind"] == "user" else None)
              or {"company": "Unnamed company", "role": "Unnamed role"}.get(
                  p["kind"], "Unnamed person"),
              **({"members": p.get("members", True)} if p["kind"] == "company" else {})}
             for p in doc["picks"]]
    people = []
    removed = {r["id"]: r["at"] for r in doc["people"]["removed"]}
    for uid in sorted(set(nya.users) | set(removed),
                      key=lambda u: (people_names.get(u) or "~").casefold()):
        how = nya.how.get(uid, "")
        if how.startswith("company:"):
            words = f"Company in ACC: {companies.get(uid) or names.get(how) or 'unnamed'}"
        else:
            words = HOW_WORDS.get(how, "Taken out")
        until = nya.users.get(uid)
        people.append({"key": uid, "name": people_names.get(uid) or "Unnamed person",
                       "how": words, "takenOutOn": removed.get(uid),
                       "until": until.isoformat() if until else None})
    return {"picks": picks, "people": people}


def _rfi_examples(store, pid: str, ids: list[str]) -> list[dict]:
    rows = store.get_rfis(pid, ids[:EXAMPLES]) if ids else {}
    out = []
    for rid in ids[:EXAMPLES]:
        r = rows.get(rid)
        data = getattr(r, "data", None) or {}
        out.append({"number": data.get("customIdentifier") or "", "title": data.get("title")
                    or ""})
    return out


def preview(store, pid: str, doc, *, version: int | None = None) -> dict:
    """What `doc` would change (nothing written). Raises `Refused("bad_settings", 422)` for a
    document that can't be used."""
    try:
        doc = nya_parties.check_doc(doc)
    except nya_parties.BadDoc as e:
        raise Refused("bad_settings", 422, str(e)) from None
    conn, _ = _connection(store, pid)
    nya = nya_parties.load(store, pid, doc=doc, connection_id=conn, identity_read=False)
    stored = nya_parties.stored_doc(store, pid)
    version = stored["version"] if version is None else version
    kinds = item_kinds.enabled_kinds(store.get_project(pid) or {})
    out: dict = {"kinds": {}}
    rfi_ids: list = []
    if item_kinds.RFI in kinds:
        defn = cproject.received_definition(store, pid)
        new_defn, switched = nya_ref_rule(defn)
        uses = switched or nya_parties.uses_nya_ref(defn.get("condition"))
        ctx = cproject.context(store, pid, nya=nya)
        got = cproject.preview_marks(store, pid, ctx, defn=new_defn)
        if not isinstance(got, tuple):
            raise Refused("received_rule_invalid", 409)
        newly, moved = got
        rfi_ids = [newly, moved]
        out["kinds"]["rfi"] = {
            "newlyMarked": len(newly), "receivedChanged": len(moved),
            "ruleUsesNya": bool(uses), "ruleSwitched": bool(switched),
            "examples": _rfi_examples(store, pid, newly),
            "receivedExamples": _rfi_examples(store, pid, moved)}
    sub_counts = None
    if item_kinds.SUBMITTAL in kinds:
        before = {(p["kind"], p["id"]) for p in nya_parties.check_doc(
            stored.get("value") or seeded_doc(store, pid))["picks"]}
        after = {(p["kind"], p["id"]) for p in doc["picks"]}
        sub_counts = cproject.preview_submittal_parties(store, pid, doc,
                                                        removed_picks=frozenset(before - after))
        out["kinds"]["submittal"] = {k: int(v) for k, v in (sub_counts or {}).items()
                                     if isinstance(v, (int, bool))}
    out.update(_resolved(store, pid, doc, nya))
    out["note"] = CANT_SEE
    raw = json.dumps({"n": nya.hash(nya_parties.today_pt()), "r": rfi_ids, "s": out["kinds"].get("submittal"),
                      "v": version}, sort_keys=True, default=str)
    out["previewHash"] = hashlib.sha256(raw.encode()).hexdigest()
    out["version"] = version
    return out


@contextlib.contextmanager
def _both_locks(store, pid: str, sleep, wait: float | None):
    """The RFI sync lock, then the submittal one on the same session (a CLI's two-connection
    pool keeps one working connection); one wait budget (`wait`, default `LOCK_WAIT`). Either
    busy -> `Refused("sync_running")`, nothing written."""
    budget = LOCK_WAIT if wait is None else wait
    slept = [0.0]

    def counted(sec: float) -> None:
        slept[0] += sec
        sleep(sec)

    with sync_core.waiting_sync_lock(store, pid, counted, budget, LOCK_RETRY) as rfi_lock:
        if rfi_lock is None:
            raise Refused("sync_running")
        with sync_core.waiting_sync_lock(store, pid, counted, max(0.0, budget - slept[0]),
                                         LOCK_RETRY, kind=item_kinds.SUBMITTAL,
                                         share=rfi_lock) as sub_lock:
            if sub_lock is None:
                raise Refused("sync_running")
            yield


def _apply_kinds(store, pid: str, kinds) -> dict:
    """Each enabled kind's rule pass after a save (submittals: the pass reads the stored
    `pendingRemovals` and clears them); a failing pass leaves the save standing (the next
    sync applies it)."""
    counts = {}
    for kind in kinds:
        try:
            counts[kind] = {k: int(v) for k, v in (cproject.apply_rules(
                store, pid, rederive_limit=None, kind=kind) or {}).items()
                if isinstance(v, (int, bool))}
        except Exception:  # noqa: BLE001 - the save stands; the next sync applies
            logger.warning("project %s: %s rules not applied after the NYA save",
                           pid, kind, exc_info=True)
            counts[kind] = {"warning": "rules_not_applied"}
    return counts


def apply(store, pid: str, doc, *, version: int, preview_hash: str | None, by: str,
          sleep=time.sleep, wait: float | None = None) -> dict:
    """Confirm (see the module doc). `preview_hash` None: no check (the CLI's `--confirm`
    after printing its own preview). The two lock waits share one budget (`wait`, default
    `LOCK_WAIT`), so a confirm answers `sync_running` well inside the browser's 120 s timeout
    instead of saving after it gave up. The document, its `pendingRemovals` and the received
    rule's switch to the NYA people are written in ONE transaction with one audit row
    (whatever kinds are on: the rule never stays on the connection alone once the setting is
    saved). Returns `{version, applied, ruleSwitched, at}`."""
    kinds = item_kinds.enabled_kinds(store.get_project(pid) or {})
    with _both_locks(store, pid, sleep, wait):
        stored = nya_parties.stored_doc(store, pid)
        if stored["version"] != version:
            raise Refused("stale_settings")
        got = preview(store, pid, doc, version=version)
        if preview_hash is not None and got["previewHash"] != preview_hash:
            raise Refused("preview_stale")
        before_doc = stored.get("value")
        old_picks = {(p["kind"], p["id"]) for p in nya_parties.check_doc(
            before_doc or seeded_doc(store, pid))["picks"]}
        clean = {k: v for k, v in nya_parties.check_doc(doc).items()
                 if k != "pendingRemovals"}
        clean["confirmedHash"] = got["previewHash"]
        new_picks = {(p["kind"], p["id"]) for p in clean["picks"]}
        # removed picks wait here until a submittal pass undid their marks (this one, or
        # the next sync's when it fails or submittals are off)
        pending = (nya_parties.pending_removals(before_doc) | (old_picks - new_picks)) \
            - new_picks
        if pending:
            clean["pendingRemovals"] = [{"kind": k, "id": i} for k, i in sorted(pending)]
        rdoc = store.get_settings_doc(pid, RECEIVED_KEY)
        defn = cproject.received_definition(store, pid)
        new_defn, switched = nya_ref_rule(defn)
        writes = [(nya_parties.DOC_KEY, clean, version)]
        if switched:
            writes.append((RECEIVED_KEY, new_defn, rdoc["version"]))
        detail = {
            "shared": True, "before": before_doc, "after": clean,
            "names": [p["name"] for p in got["picks"]],
            "preview": got["kinds"] and {k: {kk: vv for kk, vv in v.items()
                                             if isinstance(vv, int)}
                                         for k, v in got["kinds"].items()},
            "ruleSwitched": switched}
        if switched:
            detail["receivedBefore"], detail["receivedAfter"] = rdoc["value"], new_defn
        try:
            new_version = store.put_settings_docs(
                pid, writes, by, audit=("nya_parties_updated", detail))[0]
        except Exception as e:  # noqa: BLE001 - StaleSettings and friends
            if type(e).__name__ == "StaleSettings":
                raise Refused("stale_settings") from None
            raise
        # the PM just saw the members: remember them, so the rule pass below never audits
        # them as found (`nya_member_found` is for members found later)
        nya_parties.seed_known(store, pid, nya_parties.load(
            store, pid, doc=clean), today=nya_parties.today_pt())
        counts = _apply_kinds(store, pid, kinds)
        new_version = nya_parties.stored_doc(store, pid)["version"]
    logger.info("project %s: NYA parties saved, rules applied %s", pid,
                json.dumps(counts, sort_keys=True))
    return {"version": new_version, "ruleSwitched": switched, "applied": counts,
            "at": datetime.now().isoformat(timespec="seconds")}


def check_backup(data, pid: str) -> dict:
    """A `conditions_cli nya-parties save` / apply backup of `pid`: `{projectId, saved, doc,
    receivedRule}`. Anything else -> ValueError (the CLI's exit 2)."""
    if not isinstance(data, dict) or data.get("projectId") != pid:
        raise ValueError("not a backup of this project (projectId differs)")
    if not isinstance(data.get("saved"), bool):
        raise ValueError("not a backup (no saved flag)")
    if not isinstance(data.get("receivedRule"), dict):
        raise ValueError("not a backup (no receivedRule)")
    if data["saved"]:
        try:
            nya_parties.check_doc(data.get("doc"))
        except nya_parties.BadDoc as e:
            raise ValueError(f"the backup's doc can't be used: {e}") from None
    return data


def rollback(store, pid: str, backup: dict, *, by: str, sleep=time.sleep,
             wait: float | None = None) -> dict:
    """Put a backup back (`check_backup` first): under both sync locks (as `apply`), the
    shared document (`saved: false` -> cleared: value None, version + 1, so the project reads
    "no setting" again and old versions stay stale) and the received rule, in ONE transaction
    with one `nya_parties_updated` audit row (`rollback: true`), then each enabled kind's
    rule pass. Picks the backup lacks wait in `pendingRemovals` (a saved backup only; with
    no setting the old submittal picks count again). Marks stay. Returns `{version,
    docRestored, receivedRuleRestored, applied, at}`."""
    check_backup(backup, pid)
    kinds = item_kinds.enabled_kinds(store.get_project(pid) or {})
    with _both_locks(store, pid, sleep, wait):
        stored = nya_parties.stored_doc(store, pid)
        before_doc = stored.get("value")
        if backup["saved"]:
            target = {k: v for k, v in nya_parties.check_doc(backup["doc"]).items()
                      if k != "pendingRemovals"}
            old_picks = {(p["kind"], p["id"]) for p in nya_parties.check_doc(
                before_doc or seeded_doc(store, pid))["picks"]}
            new_picks = {(p["kind"], p["id"]) for p in target["picks"]}
            pending = (nya_parties.pending_removals(before_doc) | (old_picks - new_picks)) \
                - new_picks
            if pending:
                target["pendingRemovals"] = [{"kind": k, "id": i} for k, i in sorted(pending)]
        else:
            target = None
        rdoc = store.get_settings_doc(pid, RECEIVED_KEY)
        rule_now = cproject.received_definition(store, pid)
        writes = []
        if target != before_doc:
            writes.append((nya_parties.DOC_KEY, target, stored["version"]))
        rule_back = rule_now != backup["receivedRule"]
        if rule_back:
            writes.append((RECEIVED_KEY, backup["receivedRule"], rdoc["version"]))
        counts: dict = {}
        if writes:
            detail = {"shared": True, "rollback": True, "before": before_doc, "after": target}
            if rule_back:
                detail["receivedBefore"], detail["receivedAfter"] = (
                    rdoc["value"], backup["receivedRule"])
            try:
                store.put_settings_docs(pid, writes, by, audit=("nya_parties_updated", detail))
            except Exception as e:  # noqa: BLE001 - StaleSettings and friends
                if type(e).__name__ == "StaleSettings":
                    raise Refused("stale_settings") from None
                raise
            nya_parties.seed_known(store, pid, nya_parties.load(
                store, pid, doc=target if target is not None else seeded_doc(store, pid)),
                today=nya_parties.today_pt())
            counts = _apply_kinds(store, pid, kinds)
        version = nya_parties.stored_doc(store, pid)["version"]
    logger.info("project %s: NYA parties rolled back, rules applied %s", pid,
                json.dumps(counts, sort_keys=True))
    return {"version": version, "docRestored": target != before_doc,
            "receivedRuleRestored": rule_back, "applied": counts,
            "at": datetime.now().isoformat(timespec="seconds")}
