"""Snapshot what every view returns, so a later change can prove a project is unchanged.

CLI:
  python -m backend.snapshot_cli take --project <id> --out backups/snapshot-<label>.json
                                      [--catalog-source legacy|catalog]
                                      [--conditions-mode legacy|conditions]
                                      [--highlight-source legacy|rules]
  python -m backend.snapshot_cli compare <a.json> <b.json>   (exit 0 identical, 1 different)
  python -m backend.snapshot_cli prove --project <id> --axis catalog|conditions|highlights
                                      (exit 0 identical, 1 different, 2 unknown axis/project)
  python -m backend.snapshot_cli gate <before.json> <after.json>   (exit 0 passed, 1 failed)
  python -m backend.snapshot_cli moves <before.json> <after.json> [--allow FROM->TO ...]
                                      (exit 0 only allowed moves, 1 other moves, 2 bad --allow
                                       or a snapshot without per-group buckets)

Format 2 (`{"format": 2, <section>: ...}`) holds one entry per section:
- `views`: per view, the sorted RFI ids in each bucket, each row's flag keys and the stable
  counts. Timestamps, durations, sync/warnings and the per-user new/updated counts are left out
  so two snapshots of unchanged data are identical.
- `values`: per view, per listed RFI (all buckets), the flattened cell text of every custom
  attribute in the stored RFI's `customAttributes` ({attr id: cell text}).
- `fields`: the catalog's visible fields per category, `[key, name, type, [[option id, name],
  ...]]` (named, non-hidden options), sorted by key: field *order* is compared as a set per
  category (spec decision 13).
- `scope`: `{"ids": sorted RFI ids}` the views draw from -- legacy: the open candidates
  assigned to the connection (`candidate_ids`); conditions: the stored `in_scope` rows
  (`scope_ids`), or `{"stale": true}` when the stored scope hash is not current (re-scoped at
  the next sync) / `{"broken": true}` when the scope can't be applied.
- `received`: `{rfi id: iso | None}` "Received by NYA" over the section's scope ids, by the
  mode's rule (conditions: the v2 value when derived with the current definition, else legacy).
- `highlights`: per view, `{"defs": [[key, label, color, active], ...]}` (the view's `flagDefs`
  in response order) and `{"rows": {rfi id: [flag keys in row order]}}` for every listed row
  with at least one key. Unlike `views.flags` (sorted) the order is compared: priority is the
  order. An older file without the section reports `highlights: only in <the other>`.
A file without `"format"` is format 1 (just the `views` mapping); `compare` reads either.
A later piece adds a section by adding its differ to `SECTIONS`.

`take --catalog-source` / `--conditions-mode` / `--highlight-source` build the views from that catalog source /
conditions mode for this run only (never written to the DB or the environment). `take` reads
the store through `MemoStore` too (each read once, the stored RFIs in one bulk read; output
identical to building on the store directly) and prints its elapsed time.
`prove --axis catalog|conditions` reads the store once (through `MemoStore`: memoized,
read-only), builds the snapshot for each value of the axis (`AXES`) side
by side at one fixed time and diffs every section; its output names RFIs by number and fields
and options by name, never by id. A deliberate difference that is not compared (the detail
panel's custom-field order, which follows the catalog's name order under `catalog`, Task 8) is
printed as `note:` lines and never fails the proof. Piece 4 adds axes to `AXES` (and notes to
`NOTES`).

Axis `conditions` (piece 3; the gate before a project is switched to conditions mode): views by
name; the legacy side uses each view's saved search term as `q`, the conditions side `q=""` (the
migrated view's own `query` applies, so a wrong migrated query shows). One difference is
intended and never counted (spec "stale stays stale"): a decision already stale at migration
(its view decision has no v2 signature) whose RFI was edited back is fresh in legacy (items /
rejected) but stays stale (review) with conditions. The snapshot records per view the decided
rows (`decisions`: {id: [decision, stale]}) and, with conditions, the stale rows whose view
decision has no v2 signature (`staleAtMigration`: {id: [decided at, RFI updated in ACC]}), only
when non-empty. Decisions are compared per RFI (value and staleness, so a decision lost or
changed while the row stays in one bucket is a difference), after the exemption; the
`staleAtMigration` marks are not compared themselves. A row is exempt only when the RFI was changed in
ACC after the decision (an untouched RFI with no v2 signature is a migration fault and is
reported), and every exempt row is printed as a `note:` line. With conditions a view whose
review rules or filter could not be applied records `degraded` (always a difference), and
`receivedPending` lists every in-scope RFI whose "Received by NYA" is not derived with the
current definition (`underived`: history stored, a sync derives it; `unread`: no activity
history stored yet) -- they fall back to the legacy value; always a difference. Axis
`highlights` (piece 4; the gate before a project is switched to highlight rules): the legacy
flags against the project's rules (`highlight_source`), the other axes as the project has them.
A snapshot never writes: the views are built with the shadow comparison switched off.

Groups (closed RFIs in the views, R8/R9). A conditions-mode snapshot's bucket keys hold the
default group ("With NYA now"; legacy: today's list) and each view also records `groupIds`
(`{"open_other": [ids], "closed": [ids]}`: the ids listed in those groups), `expectedCoreviewer`
(the open RFIs where the connected ACC user is a co-reviewer and not an assignee that the view's
scope, filter, review rules and saved query place -- computed from the stored RFIs, never from
the NYA marks or stored groups) and `readsReceived` (its filter reads "Received by NYA"); top
level `involvement` (`{id: "assignee" | "coreviewer" | "both" | "neither"}` on current data for
every RFI in any view's default group), `coverage` (`store.view_health`) and `numbers` (`{id:
RFI number}` of every RFI a view names, so `gate` prints numbers) and `firstSeen` (`{id: when
NYA first had it | None}` for the default-group RFIs; never compared), `accUpdated` (`{id: ACC
update time | None}` of every RFI in a view's other groups; never compared) and `ignored`
(sorted ids of the live draft / void / private RFIs, in no group; never compared). Every snapshot records
`takenAt` (UTC; never compared). `arrivalEvidence` records history-derived arrival, first
sync observation and first storage times; `gate` uses only these proven times to excuse an
unexpected default-group addition after the before snapshot (a note). A key on one side only (an
older snapshot, or the legacy side) is a `note:` (`one_sided_notes`), never a difference;
`groupIds`, `involvement` and `coverage` are compared when both sides have them;
`expectedCoreviewer`, `readsReceived` and `numbers` never (expectations, not results).
A conditions snapshot view also records `groupBuckets` (`{group: {"review": [ids], "rejected":
[ids]}}` for each other group; items = its `groupIds` minus these; never compared by `compare`).
`moves` (`moves()`) lists per view the RFIs whose bucket differs between two snapshots over
every group, by number (`INC 4, Closed: review -> items (2): RFI 05221, RFI 05461`; a group
change in the same bucket is no move): the before/after check of an increment rule change
(`conditions_cli inc-rule`); a move other than the allowed ones (default `review->items`; an
included RFI to review / rejected / not listed) fails; a snapshot without `groupBuckets`
(older, or legacy mode) is not comparable (NotComparable, exit 2).
`prove --axis conditions` explains the rule switch's intended differences as `note:` lines
(`_explain_conditions`): conditions-only default-group ids the view expects as co-reviewers,
the extra scope ids when the scope has no extra condition, and "Received by NYA" moves equal to
the widened received rule's value on the stored history. Anything else (an expected co-reviewer
not listed, a removed id, any other bucket / flag / count / decision / received difference)
stays a difference. `gate` (`gate()`) is the rollout check between the snapshot before the
switch and the one after it.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.auth import User
from backend.conditions import project as cproject
from backend.conditions.fields import RECEIVED_KEY
from backend.conditions.history import (LEGACY_RECEIVED, compile_received, received_at,
                                        received_value)
from backend.conditions.model import CompileError
from backend.errors import NotFound
from backend.fields import matches_query, parse_query
from backend.history import trim_activity
from backend.store import OPEN_STATUSES, legacy_involved
from backend.views import WARN_BASE_SKIPPED, WARN_FILTER_SKIPPED, ViewService

FORMAT = 2
VIEWS = tuple(f"INC {n}" for n in range(1, 7))
BUCKETS = ("items", "review", "rejected")
STABLE_COUNTS = ("items", "review", "rejected")
SNAPSHOT_USER = User("snapshot", "snapshot@localhost", "Snapshot", True)
# the groups a conditions snapshot records besides the default one (the bucket keys)
OTHER_GROUPS = ("open_other", "closed")
GROUP_WORDS = {"open_other": "Open, with others", "closed": "Closed"}
DEFAULT_GROUP_WORDS = "With NYA now"
# per-view keys only a conditions snapshot carries: `groupIds` compared when both sides have
# it; `groupBuckets` (read by `moves`) and the expectations never; one side only -> a note
_GROUP_VIEW_KEYS = ("groupIds", "groupBuckets", "expectedCoreviewer", "readsReceived")


def _custom_attr_ids(data: dict | None) -> list[str]:
    out: list[str] = []
    for attr in (data or {}).get("customAttributes") or []:
        if isinstance(attr, dict) and attr.get("id") and attr["id"] not in out:
            out.append(attr["id"])
    return out


def fields_section(catalog) -> dict:
    """Visible fields per category: `[key, label, type, sorted [[option id, label], ...]]`,
    sorted by key (order is compared as a set). Options: not hidden (what pickers show; a
    hidden option's label still reaches cells, which the `values` section compares). Unnamed
    fields and options by their neutral "Unnamed ..." label."""
    out: dict[str, list] = {}
    for f in catalog.visible_fields():
        options = sorted([o.id, o.label] for o in f.options if not o.hidden)
        out.setdefault(f.category, []).append([f.key, f.label, f.type, options])
    return {cat: sorted(entries, key=lambda e: e[0]) for cat, entries in out.items()}


def _never() -> bool:
    return False


def _scope_section(views_service, mode: str
                   ) -> tuple[dict, set[str], tuple[dict, str] | None]:
    """(scope section, the ids `received` covers, the received spec of the mode)."""
    store, pid = views_service.store, views_service.project_id
    if mode != "conditions":
        identity = store.get_acc_identity(pid)
        user_id = identity.get("user_id") if identity else None
        ids = set(store.candidate_ids(pid, user_id)) if user_id else set()
        return {"ids": sorted(ids)}, ids, None
    cctx = views_service._conditions_context()
    spec = views_service._received_spec(cctx)
    scope = cproject.scope_predicate(store, pid, cctx)
    if isinstance(scope, CompileError):
        return {"broken": True}, set(store.scope_ids(pid)), spec
    rows, stale = cproject.live_scope_rows(store, pid, cctx, scope=scope)
    ids = {r.data["id"] for r in rows}
    # stale: the views use the in-process scope; `received` covers it too
    return ({"stale": True} if stale else {"ids": sorted(ids)}), ids, spec


# a backlog read of every RFI not derived with the current definition (no paging)
_ALL = 10_000_000


def _received_pending(views_service, ids: set[str], spec) -> dict:
    """Conditions only: EVERY in-scope RFI whose "Received by NYA" was not derived with the
    current definition (it shows the legacy value, so `received` would match by construction):
    `underived` = its activity history is stored (the next sync derives it); `unread` = no
    activity history stored yet (the activity crawl reads it first)."""
    out: dict[str, list[str]] = {"underived": [], "unread": []}
    if spec is None or not ids:
        return out
    store, pid = views_service.store, views_service.project_id
    current = spec[1]
    derived = store.get_rfi_derived(pid, sorted(ids))
    with_history = set(store.received_backlog(pid, current, _ALL))
    for rid in sorted(ids):
        if (derived.get(rid) or {}).get("receivedDefHash") == current:
            continue
        out["underived" if rid in with_history else "unread"].append(rid)
    return out


def _received_section(views_service, ids: set[str], spec) -> dict:
    store, pid = views_service.store, views_service.project_id
    ordered = sorted(ids)
    derived = store.get_rfi_derived(pid, ordered) if ordered else {}
    out: dict[str, str | None] = {}
    for rid in ordered:
        stored = store.get_rfi(pid, rid)
        if stored is None:
            continue
        got = ViewService._received(stored.data, derived.get(rid) or {}, spec)
        out[rid] = got.isoformat() if got else None
    return out


def _people(value) -> set[str]:
    return {p["id"] for p in value or [] if isinstance(p, dict) and p.get("id")}


def _listed(entry: dict) -> set[str]:
    """The ids in a snapshot view entry's buckets."""
    return {i for b in BUCKETS for i in entry.get(b) or []}


def _row_ids(res: dict) -> list[str]:
    """The sorted ids of a view response's rows (every bucket)."""
    return sorted(r["id"] for b in BUCKETS for r in res[b])


def _reads_received(node) -> bool:
    """A stored condition (any shape) with a leaf on "Received by NYA"."""
    if isinstance(node, dict):
        if node.get("field") == RECEIVED_KEY:
            return True
        return any(_reads_received(v) for v in node.values())
    if isinstance(node, list):
        return any(_reads_received(v) for v in node)
    return False


class _Groups:
    """The conditions-only parts of a snapshot: the co-reviewer expectation per view (from the
    stored RFIs and the view's own plan, never from marks / `view_rows` / `view_group`) and the
    involvement of the listed RFIs on current data."""

    def __init__(self, views_service):
        self.svc = views_service
        self.store, self.pid = views_service.store, views_service.project_id
        identity = self.store.get_acc_identity(self.pid)
        uid = identity.get("user_id") if identity else None
        self.user_id = uid
        self.cctx = views_service._conditions_context()
        self.in_scope = views_service._scope_test(self.cctx)
        self.candidates = sorted(
            d["id"] for d in self.store.list_rfis(self.pid)
            if d.get("status") in OPEN_STATUSES and uid in _people(d.get("coReviewers"))
            and not legacy_involved(d, uid)) if uid else []

    def expected_coreviewers(self, view: dict) -> list[str]:
        """Open RFIs with the connected user as co-reviewer (not assignee) that `view` places:
        scope, filter, review rules (decision-first) and saved query."""
        plan = self.svc._plan(view, self.cctx, [])
        decisions = (self.store.get_view_decisions(self.pid, view["id"])
                     if plan.base is not None and self.candidates else {})
        query = parse_query(view.get("query"))
        out = []
        for rid in self.candidates:
            rfi = self.store.get_rfi(self.pid, rid)
            if (rfi is None or rfi.deleted_at is not None or rfi.ignored
                    or not self.in_scope(rfi.data)):
                continue
            if plan.filter is not None and not plan.filter.matches(rfi.data):
                continue
            bucket, _ = self.svc._place(rfi, plan, decisions)
            if bucket is not None and matches_query(rfi.data, query):
                out.append(rid)
        return out

    def involvement(self, rid: str) -> str:
        stored = self.store.get_rfi(self.pid, rid)
        data = stored.data if stored is not None else {}
        assignee = legacy_involved(data, self.user_id)
        co = self.user_id in _people(data.get("coReviewers"))
        return ("both" if assignee and co else "assignee" if assignee
                else "coreviewer" if co else "neither")

    def number(self, rid: str) -> str:
        stored = self.store.get_rfi(self.pid, rid)
        return str((stored.data if stored is not None else {}).get("customIdentifier")
                   or "").strip()


def snapshot(views_service, user, project_id: str | None = None) -> dict:
    """Format-2 snapshot of every view. Legacy: each view's saved increment search term as
    `q`; conditions mode: `q=""` (the view's own saved `query` applies). A view the mode does
    not have (not migrated) is left out, so a diff reports it."""
    store = views_service.store
    project_id = project_id or views_service.project_id
    mode = views_service.effective_mode()
    saved = store.get_config(project_id, "increments") or {}
    raw_attrs: dict[str, list[str]] = {}  # rfi id -> custom attribute ids of the stored RFI

    def attr_ids(rid: str) -> list[str]:
        if rid not in raw_attrs:
            stored = store.get_rfi(project_id, rid)
            raw_attrs[rid] = _custom_attr_ids(stored.data if stored is not None else None)
        return raw_attrs[rid]

    views: dict[str, dict] = {}
    values: dict[str, dict] = {}
    highlight_section: dict[str, dict] = {}
    groups = _Groups(views_service) if mode == "conditions" else None
    for view in VIEWS:
        cfg = saved.get(view) if isinstance(saved, dict) else None
        q = (cfg.get("searchTerm") or "") if isinstance(cfg, dict) else ""
        if mode == "conditions":
            q = ""
        try:
            res = views_service.get_view(view, user, q=q, fields="*")
        except NotFound:
            continue
        flags: dict[str, list] = {}
        marks: dict[str, list] = {}
        cells: dict[str, dict] = {}
        decided: dict[str, list] = {}
        for bucket in BUCKETS:
            for row in res[bucket]:
                flags[row["id"]] = sorted(row.get("flags") or [])
                if row.get("flags"):
                    marks[row["id"]] = list(row["flags"])  # row order = priority order
                # an empty attribute has no cell (flatten skips it), so it is left out here too
                cells[row["id"]] = {a: row[a] for a in attr_ids(row["id"]) if a in row}
                if row.get("decision") is not None:
                    decided[row["id"]] = [row["decision"], bool(row.get("decisionStale"))]
        entry = {
            **{b: sorted(r["id"] for r in res[b]) for b in BUCKETS},
            "flags": flags,
            "counts": {k: v for k, v in res["counts"].items() if k in STABLE_COUNTS},
        }
        if decided:
            entry["decisions"] = decided
        if mode == "conditions" and res.get("viewId"):
            stale = [r["id"] for r in res["review"] if r.get("decisionStale")]
            vd = store.get_view_decisions(project_id, res["viewId"]) if stale else {}
            migrated: dict[str, list] = {}
            for rid in sorted(stale):
                d = vd.get(rid)
                if d is None or d.signature is not None:
                    continue
                stored = store.get_rfi(project_id, rid)
                updated = stored.acc_updated_at if stored is not None else None
                migrated[rid] = [d.decided_at.isoformat() if d.decided_at else None,
                                 updated.isoformat() if updated else None]
            if migrated:
                entry["staleAtMigration"] = migrated
            degraded = [word for warn, word in ((WARN_BASE_SKIPPED, "review rules"),
                                                (WARN_FILTER_SKIPPED, "filter"))
                        if warn in (res.get("warnings") or [])]
            if degraded:
                entry["degraded"] = degraded
        if groups is not None:
            entry["groupIds"], entry["groupBuckets"] = {}, {}
            for g in OTHER_GROUPS:
                gres = views_service.get_view(view, user, q=q, group=g)
                entry["groupIds"][g] = _row_ids(gres)
                # ids only; items = groupIds minus these (keeps the file small)
                entry["groupBuckets"][g] = {b: sorted(r["id"] for r in gres[b])
                                            for b in ("review", "rejected")}
            saved_view = views_service._alias(view)
            entry["expectedCoreviewer"] = groups.expected_coreviewers(saved_view)
            entry["readsReceived"] = (_reads_received(saved_view.get("filter"))
                                      or _reads_received(saved_view.get("base_filter")))
        views[view] = entry
        values[view] = cells
        highlight_section[view] = {
            "defs": [[d.get("key"), d.get("label"), d.get("color"), bool(d.get("active"))]
                     for d in res.get("flagDefs") or []],
            "rows": marks}
    scope, scope_ids, spec = _scope_section(views_service, mode)
    out = {"format": FORMAT, "views": views, "values": values,
           "fields": fields_section(views_service._catalog()),
           "scope": scope, "received": _received_section(views_service, scope_ids, spec),
           "receivedPending": _received_pending(views_service, scope_ids, spec),
           "highlights": highlight_section,
           "takenAt": _now(store).astimezone(timezone.utc).isoformat()}
    if groups is not None:
        default = set().union(*(_listed(v) for v in views.values()))
        named = set(default)
        for v in views.values():
            named |= set(v["expectedCoreviewer"])
            for ids in v["groupIds"].values():
                named |= set(ids)
        out["involvement"] = {rid: groups.involvement(rid) for rid in sorted(default)}
        out["coverage"] = dict(store.view_health(project_id))
        # live RFIs in no group because draft, void or private (Revision 2): `gate` notes removals
        out["ignored"] = sorted(m["id"] for m in store.rfi_marks(project_id)
                                if m.get("ignored") and not m["deleted"])
        out["numbers"] = {rid: groups.number(rid) for rid in sorted(named)}
        # ACC update time of every RFI listed in another group: `gate` excuses a group-1
        # removal the RFI moved to another group for after an ACC change past `takenAt`
        grouped = sorted(set().union(*(set(ids) for v in views.values()
                                       for ids in v["groupIds"].values())))
        rows = store.get_rfis(project_id, grouped) if grouped else {}
        out["accUpdated"] = {
            rid: (at.isoformat() if (r := rows.get(rid)) is not None
                  and (at := r.acc_updated_at) else None)
            for rid in grouped}
        # when NYA first had each listed RFI: `gate` excuses an addition that arrived after
        # the before snapshot was taken
        derived = store.get_rfi_derived(project_id, sorted(default)) if default else {}
        out["firstSeen"] = {
            rid: (at.isoformat() if (at := (derived.get(rid) or {}).get("nyaFirstSeenAt"))
                  else None)
            for rid in sorted(default)}
        stored = store.get_rfis(project_id, sorted(default)) if default else {}
        # Raw firstSeen stamps may come from a rule refresh. Only history or an actual
        # sync observation on a newly stored row proves an arrival inside the window.
        out["arrivalEvidence"] = {}
        for rid in sorted(default):
            d = derived.get(rid) or {}
            r = stored.get(rid)
            history_at = (d.get("nyaFirstSeenAt") if d.get("nyaSeenSource") == "history"
                          else d.get("receivedAtV2"))
            evidence = {"historyAt": history_at,
                        "observedAt": r.nya_observed_at if r else None,
                        "firstStoredAt": r.first_seen_at if r else None}
            out["arrivalEvidence"][rid] = {
                key: at.isoformat() if at else None for key, at in evidence.items()}
    return out


def normalize(snap: dict) -> dict:
    """The snapshot in format 2; a file without "format" is format 1 (the bare views mapping)."""
    if "format" not in snap:
        return {"format": FORMAT, "views": snap}
    return snap


def _same(value: str) -> str:
    return value


@dataclass(frozen=True)
class Labels:
    """How a diff names its two sides, RFIs and custom attributes. `compare` (files only) prints
    ids; `prove` passes RFI numbers and field names, so its output carries no ids."""
    first: str = "first snapshot"
    second: str = "second snapshot"
    rfi: Callable[[str], str] = _same
    field: Callable[[str], str] = _same

    def side(self, in_first: bool) -> str:
        return self.first if in_first else self.second


ID_LABELS = Labels()


def _rfi_order(labels: Labels) -> Callable[[str], tuple[str, str]]:
    """Sort key for RFI ids: by shown label, then id."""
    return lambda rid: (labels.rfi(rid), rid)


# per-view keys compared by `_decision_lines` (decisions, after the exemption) or only
# supporting the "stale stays stale" exemption (staleAtMigration); not compared as raw values
_DECISION_KEYS = ("decisions", "staleAtMigration")
_NOT_RAW = _DECISION_KEYS + _GROUP_VIEW_KEYS


def _bucket_of(v: dict, rid: str) -> str | None:
    return next((b for b in BUCKETS if rid in v.get(b, [])), None)


def _changed_after(entry) -> bool:
    """`[decided at, RFI updated in ACC]`: the RFI was changed in ACC after the decision."""
    try:
        decided, updated = (datetime.fromisoformat(t) for t in entry)
    except (TypeError, ValueError):
        return False
    return updated > decided


def _stale_at_migration(fresh: dict, stale: dict) -> set[str]:
    """Rows `fresh` shows decided and current (items / rejected) that `stale` shows with the
    same decision, stale (review), because that decision was already stale at migration (no
    v2 signature) and the RFI changed in ACC after it: intended (spec "stale stays stale"),
    not a difference. A row with no v2 signature on an RFI untouched since the decision is not
    exempt (the migration or a mirror failed to sign a fresh decision)."""
    out: set[str] = set()
    marked = stale.get("staleAtMigration") or {}
    if not isinstance(marked, dict):  # an older file: no timestamps, nothing exempt
        return out
    for rid, when in marked.items():
        if not _changed_after(when):
            continue
        da = (fresh.get("decisions") or {}).get(rid)
        db = (stale.get("decisions") or {}).get(rid)
        if (da is None or db is None or da[0] != db[0] or da[1] or not db[1]
                or _bucket_of(stale, rid) != "review"):
            continue
        if _bucket_of(fresh, rid) == ("items" if da[0] == "accepted" else "rejected"):
            out.add(rid)
    return out


def _excused(v: dict, rids: set[str]) -> dict:
    """`v` with the exempt rows moved to review, their decisions marked stale (and its counts
    to match)."""
    if not rids:
        return v
    decisions = dict(v.get("decisions") or {})
    for rid in rids:
        if rid in decisions:
            decisions[rid] = [decisions[rid][0], True]
    out = {b: [i for i in v.get(b, []) if i not in rids] for b in BUCKETS}
    out["decisions"] = decisions
    out["review"] = sorted(out["review"] + sorted(rids))
    counts = dict(v.get("counts") or {})
    for rid in rids:
        bucket = _bucket_of(v, rid)
        if bucket in counts and "review" in counts:
            counts[bucket] -= 1
            counts["review"] += 1
    return {**v, **out, "counts": counts}


DEGRADED = "  {side}: {what} could not be applied (not comparable)"


def _decision_text(d) -> str:
    if not d:
        return "no decision"
    return f"{d[0]} (stale)" if len(d) > 1 and d[1] else str(d[0])


def _decision_lines(va: dict, vb: dict, labels: Labels) -> list[str]:
    """Decision value / staleness differences per RFI (a decision lost, changed or freshened
    in one side shows even when the row's bucket is the same)."""
    da, db = va.get("decisions") or {}, vb.get("decisions") or {}
    lines = []
    for rid in sorted(set(da) | set(db), key=_rfi_order(labels)):
        a, b = da.get(rid), db.get(rid)
        if (list(a) if a else None) != (list(b) if b else None):
            lines.append(f"  decision {labels.rfi(rid)}: {_decision_text(a)} -> "
                         f"{_decision_text(b)}")
    return lines


def diff_views(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Bucket, flag and count differences per view (the stale-at-migration rows exempt); a
    degraded view (review rules / filter skipped) is always a difference."""
    lines: list[str] = []
    for view in sorted(set(a) | set(b)):
        va, vb = a.get(view), b.get(view)
        degraded = [DEGRADED.format(side=labels.side(first), what=what)
                    for first, v in ((True, va), (False, vb))
                    for what in ((v or {}).get("degraded") or [])]
        if degraded:
            lines += [view, *degraded]
            if va is not None and vb is not None:
                continue
        if va == vb:
            continue
        if va is None or vb is None:
            if not degraded:
                lines.append(view)
            lines.append(f"  view only in {labels.side(vb is None)}")
            continue
        # either side may hold the stale-at-migration rows (`compare` takes files either way)
        exempt_a, exempt_b = _stale_at_migration(va, vb), _stale_at_migration(vb, va)
        va, vb = _excused(va, exempt_a), _excused(vb, exempt_b)
        own: list[str] = []
        for bucket in BUCKETS:
            sa, sb = set(va.get(bucket, [])), set(vb.get(bucket, []))
            for sign, ids in (("-", sa - sb), ("+", sb - sa)):
                if ids:
                    named = sorted(labels.rfi(i) for i in ids)
                    own.append(f"  {bucket}: " + ", ".join(f"{sign}{n}" for n in named))
        fa, fb = va.get("flags", {}), vb.get("flags", {})
        for rid in sorted(set(fa) | set(fb), key=_rfi_order(labels)):
            if rid in fa and rid in fb and fa[rid] != fb[rid]:
                own.append(f"  flags {labels.rfi(rid)}: {fa[rid]} -> {fb[rid]}")
        if va.get("counts") != vb.get("counts"):
            own.append(f"  counts: {va.get('counts')} -> {vb.get('counts')}")
        own += _decision_lines(va, vb, labels)
        if "groupIds" in va and "groupIds" in vb:
            ga, gb = va["groupIds"] or {}, vb["groupIds"] or {}
            for g in sorted(set(ga) | set(gb)):
                sa, sb = set(ga.get(g) or []), set(gb.get(g) or [])
                for sign, ids in (("-", sa - sb), ("+", sb - sa)):
                    if ids:
                        named = sorted(labels.rfi(i) for i in ids)
                        own.append(f"  group {g}: " + ", ".join(f"{sign}{n}" for n in named))
        compared_a = {k: v for k, v in va.items() if k not in _NOT_RAW}
        compared_b = {k: v for k, v in vb.items() if k not in _NOT_RAW}
        if own or compared_a != compared_b:
            lines += [view, *own]
    return lines


def diff_values(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Custom-attribute cell text differences per view and RFI."""
    lines: list[str] = []
    for view in sorted(set(a) | set(b)):
        va, vb = a.get(view), b.get(view)
        if va == vb:
            continue
        if va is None or vb is None:
            lines.append(f"  {view}: view only in {labels.side(vb is None)}")
            continue
        for rid in sorted(set(va) | set(vb), key=_rfi_order(labels)):
            ra, rb = va.get(rid), vb.get(rid)
            if ra == rb:
                continue
            where = f"  {view} | {labels.rfi(rid)}"
            if ra is None or rb is None:
                lines.append(f"{where}: row only in {labels.side(rb is None)}")
                continue
            for attr in sorted(set(ra) | set(rb), key=lambda k: (labels.field(k), k)):
                if ra.get(attr) != rb.get(attr):
                    lines.append(f"{where} | {labels.field(attr)}: "
                                 f"{ra.get(attr)!r} -> {rb.get(attr)!r}")
    return ["values", *lines] if lines else []


def diff_fields(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Visible-field differences per category, compared as sets (membership, name, type and
    named options). Lines name fields and options, never their ids."""
    lines: list[str] = []
    for cat in sorted(set(a) | set(b)):
        ea = {e[0]: e for e in a.get(cat) or []}
        eb = {e[0]: e for e in b.get(cat) or []}
        for key in sorted(set(ea) | set(eb), key=lambda k: ((ea.get(k) or eb[k])[1], k)):
            fa, fb = ea.get(key), eb.get(key)
            if fa == fb:
                continue
            if fa is None or fb is None:
                lines.append(f"  {cat}: field {(fa or fb)[1]!r} only in "
                             f"{labels.side(fb is None)}")
                continue
            where = f"  {cat} | {fa[1]}"
            if fa[1] != fb[1]:
                lines.append(f"{where}: name {fa[1]!r} -> {fb[1]!r}")
            if fa[2] != fb[2]:
                lines.append(f"{where}: type {fa[2]!r} -> {fb[2]!r}")
            oa = {o[0]: o[1] for o in fa[3]}
            ob = {o[0]: o[1] for o in fb[3]}
            for oid in sorted(set(oa) | set(ob), key=lambda o: (oa.get(o) or ob[o], o)):
                if oid in oa and oid in ob:
                    if oa[oid] != ob[oid]:
                        lines.append(f"{where}: option {oa[oid]!r} -> {ob[oid]!r}")
                else:
                    lines.append(f"{where}: option {(oa.get(oid) or ob[oid])!r} only in "
                                 f"{labels.side(oid in oa)}")
    return ["fields", *lines] if lines else []


SCOPE_STALE = "scope: stored scope is out of date (run a sync)"
SCOPE_BROKEN = "scope: the scope can't be applied (fix it in project setup)"


def diff_scope(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """The RFIs in scope: `-` only in the first, `+` only in the second (each newest number
    first); a side whose stored scope is out of date or can't be applied is a difference."""
    lines: list[str] = []
    if a.get("stale") or b.get("stale"):
        lines.append(SCOPE_STALE)
    if a.get("broken") or b.get("broken"):
        lines.append(SCOPE_BROKEN)
    if lines:
        return lines
    sa, sb = set(a.get("ids") or []), set(b.get("ids") or [])
    out = []
    for sign, ids in (("-", sa - sb), ("+", sb - sa)):
        out += [f"{sign}{n}" for n in sorted((labels.rfi(i) for i in ids), reverse=True)]
    return ["scope", "  " + ", ".join(out)] if out else []


def diff_received(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """"Received by NYA" per RFI both sides cover (an RFI in one scope only is the `scope`
    section's difference)."""
    lines = [f"  {labels.rfi(rid)}: {a[rid]} -> {b[rid]}"
             for rid in sorted(set(a) & set(b), key=_rfi_order(labels))
             if a[rid] != b[rid]]
    return ["received", *lines] if lines else []


PENDING_WORDS = {
    "underived": "not yet derived with the current definition (run a sync)",
    "unread": "whose activity history has not been read yet (wait for the activity crawl)",
}


def diff_received_pending(a, b, labels: Labels = ID_LABELS) -> list[str]:
    """In-scope RFIs whose "Received by NYA" is not derived with the current definition: they
    fall back to the legacy value, so `received` could match by construction; always a
    difference, each kind on its own line."""
    def kinds(side) -> dict:
        return {"underived": side} if isinstance(side, list) else (side or {})

    ka, kb = kinds(a), kinds(b)
    lines: list[str] = []
    for kind, words in PENDING_WORDS.items():
        ids = set(ka.get(kind) or []) | set(kb.get(kind) or [])
        if ids:
            named = ", ".join(sorted((labels.rfi(i) for i in ids), reverse=True))
            lines.append(f"received: {len(ids)} RFIs {words}: {named}")
    return lines


def _rule_text(keys: list, names: dict) -> str:
    """Rule labels in order; a rule without a label shows neutrally, never its key."""
    return "[" + ", ".join(repr(names.get(k) or "unnamed rule") for k in keys) + "]"


def diff_highlights(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Highlight differences per view: the rule list (a rule only on one side, order, name,
    color, active) and each row's keys in order (a missing, extra or reordered rule). Rules are
    named by label and RFIs by number, never by id. Anything else that differs is still
    reported, so a difference never passes silently."""
    lines: list[str] = []
    for view in sorted(set(a) | set(b)):
        va, vb = a.get(view), b.get(view)
        if va == vb:
            continue
        if va is None or vb is None:
            lines += [view, f"  view only in {labels.side(vb is None)}"]
            continue
        own: list[str] = []
        da, db = va.get("defs") or [], vb.get("defs") or []
        ma = {d[0]: d for d in da}
        mb = {d[0]: d for d in db}
        names = {k: d[1] for k, d in {**mb, **ma}.items()}
        for key in [d[0] for d in da if d[0] not in mb] + [d[0] for d in db if d[0] not in ma]:
            own.append(f"  rule {(names.get(key) or 'unnamed rule')!r} only in "
                       f"{labels.side(key in ma)}")
        order_a = [d[0] for d in da if d[0] in mb]
        order_b = [d[0] for d in db if d[0] in ma]
        if order_a != order_b:
            own.append(f"  rule order: {_rule_text(order_a, names)} -> "
                       f"{_rule_text(order_b, names)}")
        for key in order_a:
            ea, eb = ma[key], mb[key]
            for i, what in ((1, "name"), (2, "color"), (3, "active")):
                if ea[i] != eb[i]:
                    own.append(f"  rule {(ea[1] or 'unnamed rule')!r} {what}: "
                               f"{ea[i]!r} -> {eb[i]!r}")
        ra, rb = va.get("rows") or {}, vb.get("rows") or {}
        for rid in sorted(set(ra) | set(rb), key=_rfi_order(labels)):
            ka, kb = ra.get(rid), rb.get(rid)
            if ka == kb:
                continue
            ta = _rule_text(ka, names) if ka is not None else "no highlights"
            tb = _rule_text(kb, names) if kb is not None else "no highlights"
            if ta == tb:  # same names, different rules (duplicate names)
                tb += " (different rules with the same names)"
            own.append(f"  {labels.rfi(rid)}: {ta} -> {tb}")
        if not own:  # a difference no rule above names (malformed or extra data): never silent
            own.append("  highlights differ (not comparable by name)")
        lines += [view, *own]
    return ["highlights", *lines] if lines else []


def stale_at_migration_notes(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """One `note:` line per exempt stale-at-migration row (never silent, never a failure)."""
    a, b = normalize(a), normalize(b)
    notes: list[str] = []
    views_a, views_b = a.get("views") or {}, b.get("views") or {}
    for view in sorted(set(views_a) & set(views_b)):
        va, vb = views_a[view], views_b[view]
        if va.get("degraded") or vb.get("degraded"):
            continue
        for fresh, stale, fresh_side, stale_side in ((va, vb, True, False),
                                                     (vb, va, False, True)):
            for rid in sorted(_stale_at_migration(fresh, stale),
                              key=_rfi_order(labels)):
                notes.append(f"note: {view} {labels.rfi(rid)} decision stale at migration and "
                             f"the RFI changed since: current in {labels.side(fresh_side)}, "
                             f"stale in {labels.side(stale_side)} (intended, not a failure)")
    return notes


def diff_involvement(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """How NYA is on each default-group RFI both sides list (assignee / co-reviewer)."""
    lines = [f"  {labels.rfi(rid)}: {a[rid]} -> {b[rid]}"
             for rid in sorted(set(a) & set(b), key=_rfi_order(labels))
             if a[rid] != b[rid]]
    return ["involvement", *lines] if lines else []


def diff_coverage(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    return [f"coverage: {a} -> {b}"] if a != b else []


# sections only a conditions snapshot carries: compared when both files have them (None: never
# compared); one side only -> a note (`one_sided_notes`), never a difference
GROUP_SECTIONS: dict[str, Callable[..., list[str]] | None] = {
    "involvement": diff_involvement,
    "coverage": diff_coverage,
    "numbers": None,
}


def one_sided_notes(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """One `note:` per group key (section or per-view key) only one snapshot has (an older
    snapshot or a legacy one has no groups): not compared, not a failure."""
    a, b = normalize(a), normalize(b)
    notes = [f"note: {name} only in {labels.side(name in a)} (not compared)"
             for name in GROUP_SECTIONS if (name in a) != (name in b)]
    views_a, views_b = a.get("views") or {}, b.get("views") or {}
    for key in _GROUP_VIEW_KEYS:
        for first in (True, False):
            mine, other = (views_a, views_b) if first else (views_b, views_a)
            where = [v for v in sorted(set(mine) & set(other))
                     if key in mine[v] and key not in other[v]]
            if where:
                notes.append(f"note: {key} only in {labels.side(first)} "
                             f"({', '.join(where)}; not compared)")
    return notes


# section name -> differ of that section's content (called when both files have the section)
SECTIONS: dict[str, Callable[..., list[str]]] = {
    "views": diff_views,
    "values": diff_values,
    "fields": diff_fields,
    "scope": diff_scope,
    "received": diff_received,
    "receivedPending": diff_received_pending,
    "highlights": diff_highlights,
}


def diff(a: dict, b: dict, labels: Labels = ID_LABELS) -> list[str]:
    """Human-readable differences between two snapshots, format 1 or 2 (empty when identical)."""
    a, b = normalize(a), normalize(b)
    lines: list[str] = []
    for name, differ in SECTIONS.items():
        if name not in a and name not in b:
            continue
        if name not in a or name not in b:
            lines.append(f"{name}: only in {labels.side(name in a)}")
            continue
        lines.extend(differ(a[name], b[name], labels))
    for name, group_differ in GROUP_SECTIONS.items():
        if group_differ is not None and name in a and name in b:
            lines.extend(group_differ(a[name], b[name], labels))
    return lines


READ_PREFIXES = ("get_", "list_", "open_", "sync_", "all_", "candidate_", "scope_",
                 "received_backlog", "view_", "detail_", "rfi_marks", "rfi_versions",
                 "rfi_rows_versioned")


def _freeze(value: Any) -> Any:
    """A hashable stand-in for call arguments (lists, sets and dicts included)."""
    if isinstance(value, dict):
        return ("dict", tuple(sorted((repr(k), _freeze(v)) for k, v in value.items())))
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted(repr(_freeze(v)) for v in value)))
    if isinstance(value, (list, tuple)):
        return ("seq", tuple(_freeze(v) for v in value))
    try:
        hash(value)
    except TypeError:
        return ("repr", repr(value))
    return value


class MemoStore:
    """A read-once, read-only wrapper of a store. Calls whose name starts with READ_PREFIXES are
    memoized by (name, args, sorted kwargs) and return the same object on repeat; every other
    method raises RuntimeError, so nothing built on it can write. Stored RFIs (`get_rfi` /
    `get_rfis`) come from ONE bulk read of the project's live RFIs (`all_ids` + `get_rfis`),
    not a round trip per RFI; an id outside it (a deleted RFI) is read on its own, once."""

    def __init__(self, store):
        self._store = store
        self._memo: dict[tuple, Any] = {}
        self._rfis: dict[str, dict] = {}  # project id -> {rfi id: StoredRfi} (live RFIs)

    def now(self) -> datetime:
        """The wrapped store's clock (not memoized; writes nothing)."""
        return _now(self._store)

    def _read(self, name: str, *args, **kwargs):
        key = (name, _freeze(args), _freeze(sorted(kwargs.items())))
        if key not in self._memo:
            self._memo[key] = getattr(self._store, name)(*args, **kwargs)
        return self._memo[key]

    def _live_rfis(self, project_id: str) -> dict:
        if project_id not in self._rfis:
            ids = self._read("all_ids", project_id)
            self._rfis[project_id] = self._store.get_rfis(project_id, ids) if ids else {}
        return self._rfis[project_id]

    def get_rfi(self, project_id: str, rfi_id: str):
        rows = self._live_rfis(project_id)
        if rfi_id in rows:
            return rows[rfi_id]
        return self._read("get_rfi", project_id, rfi_id)

    def get_rfis(self, project_id: str, ids) -> dict:
        rows = self._live_rfis(project_id)
        wanted = sorted({str(i) for i in ids})
        out = {i: rows[i] for i in wanted if i in rows}
        missing = [i for i in wanted if i not in rows]
        if missing:
            out.update(self._read("get_rfis", project_id, missing))
        return out

    def __getattr__(self, name: str):
        attr = getattr(self._store, name)
        if not callable(attr):
            return attr
        if not name.startswith(READ_PREFIXES):
            def refused(*args, **kwargs):
                raise RuntimeError("read-only snapshot store")
            return refused

        def read(*args, **kwargs):
            return self._read(name, *args, **kwargs)
        return read


# ---------------------------------------------------------------- axes and prove

# axis -> the two values `prove` builds side by side (first, second); pieces 3/4 add entries
AXES: dict[str, tuple[str, str]] = {"catalog": ("legacy", "catalog"),
                                    "conditions": ("legacy", "conditions"),
                                    "highlights": ("legacy", "rules")}


def _rebuild(views_service, store=None, **changes) -> ViewService:
    """The same project's views with `catalog_source` / `conditions_mode` / `highlight_source`
    (and, given, the store it reads) replaced; both shadow comparisons are always off (the
    conditions one would write, the highlight one would count and log every differing row; a
    snapshot does neither)."""
    kw = {"catalog_source": views_service.catalog_source,
          "conditions_mode": views_service.conditions_mode,
          "highlight_source": views_service.highlight_source, **changes}
    return ViewService(views_service.store if store is None else store,
                       views_service.project_id, now=views_service.now,
                       shadow_sample=_never, highlight_shadow=False, **kw)


def build_for_axis(views_service, axis: str, value: str) -> ViewService:
    """The same project's views with one axis set to `value` (in-process only, never stored);
    the other axes as `views_service` has them. Unknown axis -> KeyError; a value the axis does
    not have -> ValueError."""
    if value not in AXES[axis]:
        raise ValueError(f"axis {axis!r} has no value {value!r}")
    if axis == "conditions":
        return _rebuild(views_service, conditions_mode=value)
    if axis == "highlights":
        return _rebuild(views_service, highlight_source=value)
    return _rebuild(views_service, catalog_source=value)  # axis "catalog": the catalog source


def _detail_order_notes(first: ViewService, second: ViewService, labels: Labels) -> list[str]:
    """Under `catalog` the detail panel lists custom fields in the catalog's name order, under
    `legacy` in today's field-list order (Task 8, deliberate). Membership and names are compared
    strictly by the `fields` section (the detail panel shows exactly the visible custom fields
    an RFI carries); the order of the fields both sides show is only reported, never failed."""
    cat_a, cat_b = first._catalog(), second._catalog()
    order_a, order_b = ViewService._detail_order(cat_a), ViewService._detail_order(cat_b)
    common_a = [k for k in order_a if k in order_b]
    common_b = [k for k in order_b if k in order_a]
    if common_a == common_b:
        return []
    width = max(len(labels.first), len(labels.second)) + 1

    def order_line(side: str, catalog, keys: list[str]) -> str:
        names = catalog.attribute_labels()
        return f"  {(side + ':').ljust(width)} " + " | ".join(names[k] for k in keys)

    return [
        "note: detail panel custom-field order differs (deliberate: the catalog orders by name;"
        " not compared, not a failure)",
        order_line(labels.first, cat_a, common_a),
        order_line(labels.second, cat_b, common_b),
    ]


# axis -> extra, non-failing notes about the two builds
NOTES: dict[str, Callable[[ViewService, ViewService, Labels], list[str]]] = {
    "catalog": _detail_order_notes,
}


def prove_labels(store, project_id: str, builds: list[ViewService], first: str,
                 second: str) -> Labels:
    """Labels naming RFIs by number and custom attributes by the first build's name (else the
    next build's); anything without one gets a numbered neutral name, never its id."""
    neutral: dict[tuple[str, str], str] = {}

    def unnamed(kind: str, ident: str) -> str:
        if (kind, ident) not in neutral:
            n = sum(1 for k, _ in neutral if k == kind) + 1
            neutral[(kind, ident)] = f"{kind} ({n})"
        return neutral[(kind, ident)]

    def rfi(rid: str) -> str:
        stored = store.get_rfi(project_id, rid)
        data = stored.data if stored is not None else {}
        number = str(data.get("customIdentifier") or "").strip()
        return f"RFI {number}" if number else unnamed("RFI without a number", rid)

    names = [b._catalog().attribute_names() for b in builds]

    def field(key: str) -> str:
        for n in names:
            if n.get(key):
                return n[key]
        return unnamed("unnamed field", key)

    return Labels(first=first, second=second, rfi=rfi, field=field)


def _now(store) -> datetime:
    clock = getattr(store, "now", None)
    return clock() if callable(clock) else datetime.now(timezone.utc)


def _strip_rows(snap: dict, view: str, rids: set[str]) -> None:
    """Drop `rids` from one view of `snap` (buckets, flags, decisions, counts, values,
    highlight rows), in place."""
    if not rids:
        return
    v = snap["views"][view]
    for b in BUCKETS:
        gone = sum(1 for i in v.get(b, []) if i in rids)
        v[b] = [i for i in v.get(b, []) if i not in rids]
        if b in (v.get("counts") or {}):
            v["counts"][b] -= gone
    for key in ("flags", "decisions"):
        if isinstance(v.get(key), dict):
            v[key] = {k: x for k, x in v[key].items() if k not in rids}
    if isinstance((snap.get("values") or {}).get(view), dict):
        snap["values"][view] = {k: x for k, x in snap["values"][view].items() if k not in rids}
    hl = (snap.get("highlights") or {}).get(view)
    if isinstance(hl, dict) and isinstance(hl.get("rows"), dict):
        hl["rows"] = {k: x for k, x in hl["rows"].items() if k not in rids}


_UNREAD = object()


def _widened_received(memo, project_id: str, svc: ViewService
                      ) -> Callable[[str], Any] | None:
    """`rid -> iso | None` of "Received by NYA" by the project's received rule recomputed from
    the stored activity history (as `received-check`; `_UNREAD` without a stored log), or None
    when the rule is today's assignee-only one (nothing to explain) or can't be used."""
    defn = cproject.received_definition(memo, project_id)
    if defn.get("condition") == LEGACY_RECEIVED["condition"]:
        return None
    compiled = compile_received(defn, svc._conditions_context())
    if isinstance(compiled, CompileError):
        return None
    logs = memo.received_backlog(project_id, "", _ALL)  # "" matches no stored hash

    def value(rid: str):
        stored = memo.get_rfi(project_id, rid)
        if stored is None or rid not in logs:
            return _UNREAD
        got = received_value(stored.data, received_at(trim_activity(logs[rid]), compiled),
                             defn)
        return got.isoformat() if got else None
    return value


def _explain_conditions(memo, project_id: str, legacy: dict, cond: dict, labels: Labels,
                        svc: ViewService) -> tuple[dict, list[str], list[str]]:
    """The rule switch's intended differences between the legacy and the conditions snapshot:
    (a copy of the conditions snapshot with them removed, difference lines, note lines).
    Intended: a conditions-only default-group id the view expects as co-reviewer; the extra
    scope ids when the scope has no extra condition; a received date equal to the widened
    rule's value on the stored history. An expected co-reviewer not listed is a difference."""
    cond = json.loads(json.dumps(cond))
    notes: list[str] = []
    missing: list[str] = []

    order = _rfi_order(labels)

    va, vb = legacy.get("views") or {}, cond.get("views") or {}
    for view in sorted(set(va) & set(vb)):
        if "expectedCoreviewer" not in vb[view]:
            continue
        expected = set(vb[view]["expectedCoreviewer"])
        shown = _listed(vb[view])
        added = (shown - _listed(va[view])) & expected
        notes += [f"note: {view}: +{labels.rfi(r)} (co-reviewer, expected addition)"
                  for r in sorted(added, key=order)]
        _strip_rows(cond, view, added)
        missing += [f"  {view}: -{labels.rfi(r)} (co-reviewer expected, not listed)"
                    for r in sorted(expected - shown, key=order)]
    sa, sb = legacy.get("scope") or {}, cond.get("scope") or {}
    root = cproject.scope_condition(memo.get_project(project_id) or {}).get("root")
    if "ids" in sa and "ids" in sb and root == cproject.NYA_SCOPE["root"]:
        extra = set(sb["ids"]) - set(sa["ids"])
        if extra:
            named = ", ".join(sorted((labels.rfi(i) for i in extra), reverse=True))
            notes.append(f"note: scope: +{len(extra)} RFIs NYA took part in (the scope has no "
                         f"extra condition): {named}")
            sb["ids"] = [i for i in sb["ids"] if i not in extra]
    ra, rb = legacy.get("received") or {}, cond.get("received") or {}
    moved = sorted((r for r in set(ra) & set(rb) if ra[r] != rb[r]), key=order)
    value = _widened_received(memo, project_id, svc) if moved else None
    for rid in moved if value is not None else ():
        if value(rid) == rb[rid]:
            notes.append(f"note: received {labels.rfi(rid)}: {ra[rid]} -> {rb[rid]} (the "
                         "widened received rule, matches the stored history)")
            rb[rid] = ra[rid]
    return cond, (["co-reviewers", *missing] if missing else []), notes


def prove(store, project_id: str, axis: str) -> tuple[list[str], list[str]]:
    """(differences, notes) between the project's snapshots built for each value of `axis`,
    from ONE read of `store` (wrapped in `MemoStore`: memoized, read-only) at one fixed time.
    Unknown axis -> KeyError. No ACC calls."""
    first, second = AXES[axis]
    memo = MemoStore(store)
    at = _now(store)
    base = ViewService(memo, project_id, now=lambda: at, shadow_sample=_never,
                       highlight_shadow=False)
    a, b = build_for_axis(base, axis, first), build_for_axis(base, axis, second)
    labels = prove_labels(memo, project_id, [a, b], first, second)
    snap_a, snap_b = snapshot(a, SNAPSHOT_USER), snapshot(b, SNAPSHOT_USER)
    extra: list[str] = []
    explained: list[str] = []
    if axis == "conditions":
        snap_b, extra, explained = _explain_conditions(memo, project_id, snap_a, snap_b,
                                                       labels, b)
    lines = diff(snap_a, snap_b, labels) + extra
    notes = NOTES[axis](a, b, labels) if axis in NOTES else []
    notes += stale_at_migration_notes(snap_a, snap_b, labels)
    return lines, notes + explained


# ---------------------------------------------------------------- rollout gate (R8)

def file_labels(*snaps: dict) -> Labels:
    """Labels naming RFIs by the snapshots' `numbers` (a later snapshot wins), else the id."""
    numbers: dict[str, str] = {}
    for snap in snaps:
        numbers.update({k: v for k, v in (snap.get("numbers") or {}).items() if v})

    def rfi(rid: str) -> str:
        return f"RFI {numbers[rid]}" if numbers.get(rid) else rid
    return Labels(first="before snapshot", second="after snapshot", rfi=rfi)


# ---------------------------------------------------------------- bucket moves (INC rule)

# the moves the "doubt only on a mismatch" increment rule makes (Needs review -> Included)
RULE_MOVES: tuple[tuple[str, str], ...] = (("review", "items"),)
_NOT_LISTED = "not listed"


def parse_move(text: str) -> tuple[str, str]:
    """'review->items' -> ("review", "items"); buckets: items, review, rejected, not listed."""
    a, sep, b = str(text).partition("->")
    move = (a.strip(), b.strip())
    known = (*BUCKETS, _NOT_LISTED)
    if not sep or move[0] not in known or move[1] not in known or move[0] == move[1]:
        raise ValueError(f"a move is FROM->TO with FROM/TO one of {', '.join(known)}")
    return move


class NotComparable(ValueError):
    """A snapshot without per-group buckets (taken before they were recorded, or in legacy
    mode): `moves` can't see moves outside the default group (exit 2), never a silent pass."""


def _placements(entry: dict) -> dict[str, tuple[str, str]]:
    """{rfi id: (group words, bucket)} over every group of a conditions snapshot view entry;
    NotComparable without `groupIds` + `groupBuckets` for every other group."""
    gids, gbuckets = entry.get("groupIds"), entry.get("groupBuckets")
    if not isinstance(gids, dict) or not isinstance(gbuckets, dict) or any(
            g not in gids or not isinstance(gbuckets.get(g), dict) for g in OTHER_GROUPS):
        raise NotComparable("no per-group buckets")
    out = {rid: (DEFAULT_GROUP_WORDS, b) for b in BUCKETS for rid in entry.get(b) or []}
    for g in OTHER_GROUPS:
        marked = {rid: b for b in ("review", "rejected") for rid in gbuckets[g].get(b) or []}
        for rid in gids[g] or []:
            out.setdefault(rid, (GROUP_WORDS[g], marked.get(rid, "items")))
    return out


def moves(before: dict, after: dict, labels: Labels | None = None,
          allowed: tuple[tuple[str, str], ...] = RULE_MOVES) -> tuple[list[str], list[str]]:
    """(failures, lines) of the RFIs whose bucket differs between two snapshots, over every
    group of each view (`INC 4, Closed: review -> items (2): RFI 05221, RFI 05461`; the group
    is the after one, else the before one), named by number. A move between groups in the same
    bucket is no move. A move in `allowed` is a line; any other move (an included RFI to
    review / rejected / not listed, or a view on one side only) is a failure. A snapshot
    without per-group buckets (older, or legacy mode) -> NotComparable."""
    a, b = normalize(before), normalize(after)
    labels = labels or file_labels(a, b)
    va, vb = a.get("views") or {}, b.get("views") or {}
    for side, views in ((labels.first, va), (labels.second, vb)):
        for view in sorted(views):
            try:
                _placements(views[view])
            except NotComparable:
                raise NotComparable(f"{view} in the {side} has no per-group buckets; take "
                                    "both snapshots in conditions mode with this version"
                                    ) from None
    failures: list[str] = []
    lines: list[str] = []
    for view in sorted(set(va) | set(vb)):
        if view not in va or view not in vb:
            failures.append(f"{view}: view only in {labels.side(view in va)}")
            continue
        pa, pb = _placements(va[view]), _placements(vb[view])
        found: dict[tuple[str, tuple[str, str]], list[str]] = {}
        for rid in set(pa) | set(pb):
            ga, ba = pa.get(rid, (None, _NOT_LISTED))
            gb, bb = pb.get(rid, (None, _NOT_LISTED))
            if ba != bb:
                found.setdefault((gb or ga, (ba, bb)), []).append(labels.rfi(rid))
        for group, move in sorted(found):
            names = sorted(found[(group, move)])
            line = (f"{view}, {group}: {move[0]} -> {move[1]} ({len(names)}): "
                    f"{', '.join(names)}")
            (lines if move in allowed else failures).append(line)
    return failures, lines


def _when(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _arrived_after(rid: str, before: dict, after: dict) -> bool:
    """Proven history arrival, or sync observation on a row first stored in the window.
    A rule-refresh stamp alone (including in older snapshots) proves nothing."""
    taken = _when(before.get("takenAt"))
    if taken is None:
        return False
    first = _when((after.get("firstSeen") or {}).get(rid))
    if first is not None and first <= taken:
        return False
    evidence = (after.get("arrivalEvidence") or {}).get(rid) or {}
    history_at = _when(evidence.get("historyAt"))
    if history_at is not None:
        return history_at > taken
    observed = _when(evidence.get("observedAt"))
    stored = _when(evidence.get("firstStoredAt"))
    return observed is not None and stored is not None and observed > taken and stored > taken


def _moved_after_change(rid: str, view_after: dict, before: dict, after: dict) -> str | None:
    """The words of the other group the after snapshot lists `rid` in (same view), when its
    ACC update time (`accUpdated`) is later than the before snapshot's `takenAt`; else None
    (no time on either side: not excused)."""
    taken = _when(before.get("takenAt"))
    changed = _when((after.get("accUpdated") or {}).get(rid))
    if taken is None or changed is None or changed <= taken:
        return None
    for group in OTHER_GROUPS:
        if rid in ((view_after.get("groupIds") or {}).get(group) or ()):
            return GROUP_WORDS[group]
    return None


def gate(before: dict, after: dict, labels: Labels | None = None
         ) -> tuple[list[str], list[str]]:
    """(failures, notes) of the rule switch between the snapshot before it and the one after
    it (taken in conditions mode). Per INC view in both: the after default group must be the
    before list plus the after `expectedCoreviewer` -- an extra id, an expected co-reviewer not
    listed, or a before id removed fails (a removal is a note when the view's filter reads
    "Received by NYA" and the RFI's received date moved); co-reviewer additions are notes, and
    so is an unexpected addition with proven arrival evidence after the before snapshot's
    `takenAt` (history, or sync observing a newly stored row). A removal is also a note when
    the after snapshot lists the RFI in another group of the view and its ACC update time
    (`accUpdated`) is after `takenAt` (changed in ACC between the snapshots). A before id the
    after snapshot lists as `ignored` (draft, void or private, Revision 2) is a removal note. The
    after coverage must show no unread history and no ungrouped RFI (both leave ignored RFIs
    out; RFIs NYA's ACC account can't see are a note); a view in one snapshot only fails."""
    before, after = normalize(before), normalize(after)
    labels = labels or file_labels(before, after)
    failures: list[str] = []
    notes: list[str] = []
    cov = after.get("coverage")
    if not isinstance(cov, dict):
        failures.append("coverage: not in the after snapshot (take it in conditions mode)")
    else:
        if int(cov.get("history_unread") or 0) != 0:
            failures.append(f"coverage: {int(cov['history_unread'])} RFIs whose activity "
                            "history is unread (run the history backfill)")
        if int(cov.get("ungrouped") or 0) != 0:
            failures.append(f"coverage: {int(cov['ungrouped'])} RFIs in no group (written by "
                            "older code; run a full sync)")
        if int(cov.get("history_inaccessible") or 0) != 0:
            notes.append(f"note: coverage: {int(cov['history_inaccessible'])} RFIs NYA's ACC "
                         "account can't see (ignored)")
    ignored = set(after.get("ignored") or ())
    vb, va = before.get("views") or {}, after.get("views") or {}
    rb, ra = before.get("received") or {}, after.get("received") or {}

    order = _rfi_order(labels)

    for view in sorted(set(vb) | set(va)):
        if view not in vb or view not in va:
            failures.append(f"{view}: only in the {labels.side(view in vb)}")
            continue
        b, a = vb[view], va[view]
        failures += [f"{view}: {what} could not be applied" for what in a.get("degraded") or []]
        if "expectedCoreviewer" not in a:
            failures.append(f"{view}: no co-reviewer expectation in the after snapshot (take "
                            "it in conditions mode)")
            continue
        was, now, expected = _listed(b), _listed(a), set(a["expectedCoreviewer"])
        for r in sorted(now - was - expected, key=order):
            if _arrived_after(r, before, after):
                notes.append(f"note: {view}: + {labels.rfi(r)} (arrived after the "
                             "before-snapshot)")
            else:
                failures.append(f"{view}: + {labels.rfi(r)} (not expected)")
        failures += [f"{view}: - {labels.rfi(r)} (co-reviewer expected)"
                     for r in sorted(expected - now, key=order)]
        notes += [f"note: {view}: + {labels.rfi(r)} (co-reviewer)"
                  for r in sorted((now & expected) - was, key=order)]
        for r in sorted(was - now, key=order):
            if r in ignored:
                notes.append(f"note: {view}: - {labels.rfi(r)} (draft, void or private: ignored)")
            elif a.get("readsReceived") and r in rb and r in ra and rb[r] != ra[r]:
                notes.append(f"note: {view}: - {labels.rfi(r)} (received date moved: "
                             f"{rb[r]} -> {ra[r]})")
            elif (moved := _moved_after_change(r, a, before, after)) is not None:
                notes.append(f"note: {view}: - {labels.rfi(r)} (changed in ACC after the "
                             f"before-snapshot; now {moved})")
            else:
                failures.append(f"{view}: - {labels.rfi(r)} (removed)")
    return failures, notes


# ---------------------------------------------------------------- CLI

def _store_from_env():
    from backend.pg_store import open_from_env

    return open_from_env()


def _take(out_path: str, project_id: str, catalog_source: str | None = None,
          conditions_mode: str | None = None, highlight_source: str | None = None) -> int:
    from backend.projects import ProjectRegistry

    pool = None
    started = time.monotonic()
    try:
        store, pool = _store_from_env()
        # every view x group reads the store through one MemoStore: each read runs once (the
        # stored RFIs in one bulk read), so a remote database costs a few dozen round trips,
        # not thousands; read-only, so a snapshot can't write
        store = MemoStore(store)
        # the project's views exactly as the API builds them; a snapshot never calls ACC
        registry = ProjectRegistry(None, store, store, client_factory=lambda *a: None)
        try:
            views = registry.get(project_id).views
        except NotFound:
            print(f"project {project_id!r} not found", file=sys.stderr)
            return 2
        # this run only: nothing is written (and the shadow comparison is off)
        changes = {k: v for k, v in (("catalog_source", catalog_source),
                                     ("conditions_mode", conditions_mode),
                                     ("highlight_source", highlight_source))
                   if v is not None}
        snap = snapshot(_rebuild(views, **changes), SNAPSHOT_USER)
    finally:
        if pool is not None:
            pool.close()
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snap, indent=2, sort_keys=True), encoding="utf-8")
    for view, v in snap["views"].items():
        print(f"{view}: {v['counts']}")
    print(f"wrote {path}")
    print(f"took {time.monotonic() - started:.1f} s")
    return 0


def _load_json(path: str):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _compare(a_path: str, b_path: str) -> int:
    a, b = _load_json(a_path), _load_json(b_path)
    lines = diff(a, b)
    notes = stale_at_migration_notes(a, b) + one_sided_notes(a, b)
    print("\n".join(lines) if lines else "identical")
    if notes:
        print("\n".join(notes))
    return 1 if lines else 0


def _gate(before_path: str, after_path: str) -> int:
    before, after = _load_json(before_path), _load_json(after_path)
    failures, notes = gate(before, after)
    print("\n".join(failures) if failures else "gate passed")
    if notes:
        print("\n".join(notes))
    return 1 if failures else 0


def _moves(before_path: str, after_path: str, allow: list[str] | None) -> int:
    try:
        allowed = tuple(parse_move(m) for m in allow) if allow else RULE_MOVES
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    try:
        failures, lines = moves(_load_json(before_path), _load_json(after_path),
                                allowed=allowed)
    except NotComparable as e:
        print(f"not comparable: {e}", file=sys.stderr)
        return 2
    print("\n".join(lines) if lines else "no RFI changed bucket")
    if failures:
        print("unexpected:\n" + "\n".join(failures))
    return 1 if failures else 0


def _prove(project_id: str, axis: str) -> int:
    if axis not in AXES:
        print(f"unknown axis {axis!r} (known: {', '.join(sorted(AXES))})", file=sys.stderr)
        return 2
    pool = None
    try:
        store, pool = _store_from_env()
        if store.get_project(project_id) is None:
            print(f"project {project_id!r} not found", file=sys.stderr)
            return 2
        lines, notes = prove(store, project_id, axis)
    finally:
        if pool is not None:
            pool.close()
    first, second = AXES[axis]
    if lines:
        print(f"different ({first} -> {second}):")
        print("\n".join(lines))
    else:
        print("identical")
    if notes:
        print("\n".join(notes))
    return 1 if lines else 0


def _reconcile_log(project_id: str, xlsx: str, sheet: str) -> int:
    from backend import log_reconcile

    path = Path(xlsx)
    if not path.is_file():
        print(f"no file {xlsx!r}", file=sys.stderr)
        return 2
    try:
        numbers = log_reconcile.read_log_numbers(path, sheet)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    pool = None
    try:
        store, pool = _store_from_env()
        if store.get_project(project_id) is None:
            print(f"project {project_id!r} not found", file=sys.stderr)
            return 2
        got = log_reconcile.reconcile(store, project_id, numbers)
    finally:
        if pool is not None:
            pool.close()
    print(f"log numbers: {len(numbers)}")
    for cls in log_reconcile.CLASSES:
        print(f"{log_reconcile.WORDS[cls]}: {len(got[cls])}")
    for cls in log_reconcile.CLASSES:
        if cls != "in_all" and got[cls]:
            print(f"{log_reconcile.WORDS[cls]}: {', '.join(got[cls])}")
    return 1 if got["unexplained"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.snapshot_cli",
        description="Snapshot every view of the project and compare snapshots.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    take = sub.add_parser("take", help="write a format-2 snapshot of every view")
    take.add_argument("--project", required=True, help="the project id")
    take.add_argument("--out", required=True, help="output JSON, e.g. backups/snapshot-x.json")
    take.add_argument("--catalog-source", choices=AXES["catalog"],
                      help="build the views from this field catalog source (this run only)")
    take.add_argument("--conditions-mode", choices=AXES["conditions"],
                      help="build the views in this conditions mode (this run only)")
    take.add_argument("--highlight-source", choices=AXES["highlights"],
                      help="build the highlights from this source (this run only)")
    cmp_ = sub.add_parser("compare", help="diff two snapshots, format 1 or 2 (exit 1 if different)")
    cmp_.add_argument("a")
    cmp_.add_argument("b")
    prove_ = sub.add_parser("prove", help="build the views for each value of an axis from one "
                                          "read of the store and diff them (exit 1 if different)")
    prove_.add_argument("--project", required=True, help="the project id")
    prove_.add_argument("--axis", required=True, help=f"one of: {', '.join(sorted(AXES))}")
    gate_ = sub.add_parser("gate", help="rollout gate between the snapshot before the rule "
                                        "switch and the one after it (exit 1 on a failure)")
    gate_.add_argument("before")
    gate_.add_argument("after")
    mv = sub.add_parser("moves", help="list the RFIs that changed bucket between two snapshots "
                                      "(exit 1 on a move not allowed, 2 not comparable)")
    mv.add_argument("before")
    mv.add_argument("after")
    mv.add_argument("--allow", action="append", metavar="FROM->TO",
                    help="an expected move (repeatable; default review->items)")
    rec = sub.add_parser("reconcile-log", help="check every RFI number of NYA's Excel log "
                                               "against the All group (exit 1 if unexplained)")
    rec.add_argument("--project", required=True, help="the project id")
    rec.add_argument("--xlsx", required=True, help="the Excel log")
    rec.add_argument("--sheet", default="RFIs", help="the RFI sheet (default RFIs)")
    args = parser.parse_args(argv)
    if args.cmd == "reconcile-log":
        return _reconcile_log(args.project, args.xlsx, args.sheet)
    if args.cmd == "gate":
        return _gate(args.before, args.after)
    if args.cmd == "moves":
        return _moves(args.before, args.after, args.allow)
    if args.cmd == "take":
        return _take(args.out, args.project, args.catalog_source, args.conditions_mode,
                     args.highlight_source)
    if args.cmd == "prove":
        return _prove(args.project, args.axis)
    return _compare(args.a, args.b)


if __name__ == "__main__":
    sys.exit(main())
