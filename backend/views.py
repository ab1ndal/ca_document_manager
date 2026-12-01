"""View service: builds increment views from the store only (never calls ACC).

Rows are classified at read time; shared Accept/Reject decisions are applied first
("decision-first bucketing"), then the query filter, newState, field picking and sorting.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from backend import flags as flag_rules
from backend import inc3_log
from backend.attachments import file_refs
from backend.activity import received_fallback
from backend.catalog import Catalog, load_catalog
from backend.catalog_legacy import LEGACY_VERSION
from backend.classify import classify, collect_evidence, evidence_signature, parse_view_increment
from backend.errors import Conflict, NotFound
from backend.history import activity_timeline, comment_list
from backend.fields import (
    ROW_META,
    custom_field_order,
    flatten_custom_attributes,
    increment_options,
    matches_query,
    parse_query,
    pick_fields,
    strip_increment_terms,
)
from backend.rfi_columns import extract_columns, parse_ts
from backend.store import STALE_INCREMENTAL_SECONDS, Decision, StoredRfi, is_candidate

log = logging.getLogger(__name__)

BUCKETS = ("items", "review", "rejected")

WARN_DISCONNECTED = "ACC disconnected — ask an admin"
WARN_NO_TYPES = "RFI types not synced yet"
WARN_STALE = "Sync is stale — data may be out of date"


NEW_WINDOW = timedelta(hours=24)

# Derived fields computed only when requested (`fields`); they need per-RFI derived data.
RECEIVED_FIELD = "receivedByNyaAt"
INC3_LOG_FIELD = "inc3Log"


class ViewService:
    def __init__(self, store, project_id: str, now: Callable[[], datetime] | None = None, *,
                 catalog_source: str | None = None):
        self.store = store
        self.project_id = project_id
        self.now = now or getattr(store, "now", None) or (lambda: datetime.now(timezone.utc))
        # None = `FIELD_CATALOG_SOURCE`, read per request (switching needs no rebuild)
        self.catalog_source = catalog_source

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _resolve(view) -> tuple[str, int]:
        """Canonical view name and increment; NotFound for anything but INC 1-6 (the retired
        "Custom Search" view included)."""
        n = parse_view_increment(view)
        if n is None:
            raise NotFound()
        return f"INC {n}", n

    def _catalog(self) -> Catalog:
        """The project's field catalog; built once per request (`_context` / `rfi_detail`),
        never per RFI."""
        return load_catalog(self.store, self.project_id, source=self.catalog_source)

    @staticmethod
    def _detail_order(catalog: Catalog) -> list[str]:
        """Visible custom field keys in detail-panel order: the catalog's order, except that the
        legacy source keeps today's order (field-list fields in file order, then learned names
        by `norm_attr_name`), so UCSF is unchanged until the switch (removed in Task 17)."""
        keys = [f.key for f in catalog.fields if f.origin == "custom" and f.visible]
        if catalog.version == LEGACY_VERSION:
            rank = {k: i for i, k in enumerate(
                custom_field_order({"attributes": catalog.attribute_names()}))}
            keys.sort(key=lambda k: rank.get(k, len(rank)))
        return keys

    def _context(self) -> dict:
        identity = self.store.get_acc_identity(self.project_id)
        types = self.store.get_config(self.project_id, "rfi_types") or {}
        catalog = self._catalog()
        option_map = catalog.option_labels()
        return {
            "identity": identity,
            "user_id": identity.get("user_id") if identity else None,
            "types": types,
            # user decision: Increment options stay field-list-only until piece 3, so a catalog
            # name can never move an RFI between INC buckets
            "options": increment_options(),
            "locations": self.store.get_locations(self.project_id),
            "option_map": option_map,
            "flags": flag_rules.resolve(flag_rules.load_rules(), catalog.attribute_names(),
                                        option_map),
            "catalog": catalog,
        }

    @staticmethod
    def _wants(fields, key: str, star: bool = True) -> bool:
        if fields == "*":
            return star
        return fields is not None and key in fields

    def _derived(self, rfis: list[StoredRfi], fields) -> dict[str, dict] | None:
        """Per-RFI derived data (one query), only when a derived field is requested."""
        if not (self._wants(fields, RECEIVED_FIELD)
                or self._wants(fields, INC3_LOG_FIELD, star=False)):
            return None
        ids = [r.data.get("id") for r in rfis if r.data.get("id")]
        return self.store.get_rfi_derived(self.project_id, ids) if ids else {}

    def _new_state(self, rfi: StoredRfi, last: datetime | None) -> str | None:
        """User rule 2026-11-25: flag ACC activity from the last 24 h. "new" = created in ACC, or
        assigned to NYA after our first import, within the window; "updated" = changed in ACC
        within the window. The user's "mark all seen" cutoff narrows the window."""
        cutoff = self.now() - NEW_WINDOW
        if last is not None and last > cutoff:
            cutoff = last
        created = parse_ts(rfi.data.get("createdAt"))
        if created is not None and created > cutoff:
            return "new"
        joined = rfi.became_candidate_at
        if joined is not None and joined > cutoff and joined > rfi.first_seen_at:
            return "new"
        if rfi.acc_updated_at is not None and rfi.acc_updated_at > cutoff:
            return "updated"
        return None

    def _bucket(self, rfi: StoredRfi, n: int, ctx: dict,
                decisions: dict[str, Decision]) -> tuple[str | None, dict]:
        """Decision-first bucketing. Returns (bucket or None = not shown, meta)."""
        data = rfi.data
        ev = collect_evidence(data, ctx["types"], ctx["options"])
        sig = evidence_signature(ev)
        meta = {"signature": sig, "decision": None, "decisionVersion": None,
                "decisionStale": False}
        cls = classify(ev, n)
        meta["matchedBy"] = cls.matched_by if cls else ""
        meta["reason"] = cls.reason if cls else ""
        d = decisions.get(data.get("id"))
        if d is not None:
            meta["decisionVersion"] = d.version  # tombstones too: the next expectedVersion
        if d is not None and d.decision is not None:
            meta["decision"] = d.decision
            if d.signature == sig and cls is not None:
                return ("items" if d.decision == "accepted" else "rejected"), meta
            meta["decisionStale"] = True
            suffix = "signals removed" if cls is None else "signals changed"
            meta["reason"] = f"{meta['reason']}; {suffix}" if meta["reason"] else suffix
            return "review", meta
        if cls is None:
            return None, meta
        return ("items" if cls.tier == "high" else "review"), meta

    def _row(self, rfi: StoredRfi, meta: dict, new_state: str | None, fields, ctx: dict,
             derived: dict[str, dict] | None = None) -> dict:
        row = flatten_custom_attributes(rfi.data, ctx["locations"], options=ctx["option_map"])
        row.update(meta)
        row["newState"] = new_state
        row["flags"] = flag_rules.row_flags(rfi.data, ctx["flags"])
        if derived is not None:
            extra = derived.get(rfi.data.get("id")) or {}
            received = received_fallback(rfi.data, extra.get("receivedAt"))
            if self._wants(fields, RECEIVED_FIELD):
                row[RECEIVED_FIELD] = received.isoformat() if received else None
            if self._wants(fields, INC3_LOG_FIELD, star=False):
                row[INC3_LOG_FIELD] = inc3_log.log_row(
                    row, user_id=ctx["user_id"], received=received,
                    attachment_names=extra.get("attachmentNames"))
        if fields is None:
            return pick_fields(row, None)
        if fields == "*":
            out = dict(row)
            for k in ROW_META:
                out.setdefault(k, None)
            return out
        return pick_fields(row, fields)

    @staticmethod
    def _parse_fields(fields):
        if fields is None or fields == "*":
            return fields
        if isinstance(fields, str):
            return [f.strip() for f in fields.split(",") if f.strip()]
        return list(fields)

    # ------------------------------------------------------------------ views

    def get_view(self, view, user, q: str = "", fields=None) -> dict:
        t0 = time.perf_counter()
        name, n = self._resolve(view)
        fields = self._parse_fields(fields)
        ctx = self._context()
        warnings: list[str] = []
        identity = ctx["identity"]
        if not identity or not identity.get("connected"):
            warnings.append(WARN_DISCONNECTED)
        if not ctx["types"]:
            warnings.append(WARN_NO_TYPES)

        rfis = (self.store.open_candidates(self.project_id, ctx["user_id"])
                if ctx["user_id"] else [])
        decisions = self.store.get_decisions(self.project_id, n)
        terms = strip_increment_terms(parse_query(q), n)
        last = self.store.get_last_seen(self.project_id, user.oid, name)

        out: dict[str, list[dict]] = {b: [] for b in BUCKETS}
        new = updated = pending = 0
        shown: list[tuple[StoredRfi, str, dict, str | None]] = []
        for rfi in rfis:
            if not rfi.has_detail:
                pending += 1
            bucket, meta = self._bucket(rfi, n, ctx, decisions)
            if bucket is None or not matches_query(rfi.data, terms):
                continue
            state = self._new_state(rfi, last)
            new += state == "new"
            updated += state == "updated"
            shown.append((rfi, bucket, meta, state))
        derived = self._derived([s[0] for s in shown], fields)
        for rfi, bucket, meta, state in shown:
            out[bucket].append(self._row(rfi, meta, state, fields, ctx, derived))
        for rows in out.values():
            rows.sort(key=lambda r: str(r.get("customIdentifier") or ""), reverse=True)

        sync = self.store.sync_health(self.project_id)
        # Users are warned only when the changes-only sync is behind (that is what they see);
        # an overdue full sync stays visible to monitoring via sync.stale.
        inc_ok = parse_ts(sync.get("lastIncrementalSuccessAt"))
        if inc_ok is None or self.now() - inc_ok > timedelta(seconds=STALE_INCREMENTAL_SECONDS):
            warnings.append(WARN_STALE)
        if pending:
            warnings.append(f"details pending for {pending} RFIs")
        if getattr(user, "is_admin", False) and any(not f.active for f in ctx["flags"]):
            # only an admin can fix this (import an ACC export), so only admins see it
            warnings.append(flag_rules.WARN_FLAGS_INACTIVE)

        duration_ms = (time.perf_counter() - t0) * 1000.0
        log.info("view %s: %d candidates, %.1f ms", name, len(rfis), duration_ms)
        return {
            "view": name,
            "increment": n,
            "generatedAt": self.now().isoformat(),
            **out,
            "warnings": warnings,
            "sync": sync,
            "counts": {"items": len(out["items"]), "review": len(out["review"]),
                       "rejected": len(out["rejected"]), "new": new, "updated": updated},
            "flagDefs": [f.definition() for f in ctx["flags"]],
            "durationMs": duration_ms,  # for Server-Timing; not part of the view contract
        }

    def _current(self, name: str, n: int, rfi_id: str, user, ctx: dict
                 ) -> tuple[dict | None, str | None]:
        """The current full row (all fields) and bucket for one RFI, or (None, None) if hidden."""
        rfi = self.store.get_rfi(self.project_id, rfi_id)
        if rfi is None or not is_candidate(extract_columns(rfi.data), rfi.deleted_at is not None,
                                           ctx["user_id"]):
            return None, None
        decisions = self.store.get_decisions(self.project_id, n)
        bucket, meta = self._bucket(rfi, n, ctx, decisions)
        if bucket is None:
            return None, None
        last = self.store.get_last_seen(self.project_id, user.oid, name)
        derived = self._derived([rfi], "*")
        return self._row(rfi, meta, self._new_state(rfi, last), "*", ctx, derived), bucket

    # ------------------------------------------------------------------ one RFI (detail panel)

    def rfi_detail(self, rfi_id: str) -> dict:
        """One stored RFI of this project for the detail panel; the store only (never ACC).
        Any non-deleted RFI of the project (the table scope is a filter, not a permission);
        unknown, other-project or deleted -> NotFound. Custom attributes come back only as
        labelled `customFields` (unnamed ones hidden, no ids); people stay ACC user ids for the
        frontend's lookup names, like the table. `activity` / `comments` (synced ACC activity
        log and comments, None until a sync read them) are id-free: their people, locations,
        type and custom attributes are resolved here (`backend.history`)."""
        rfi = self.store.get_rfi(self.project_id, rfi_id) if rfi_id else None
        if rfi is None or rfi.deleted_at is not None:
            raise NotFound()
        data = rfi.data
        catalog = self._catalog()
        option_map = catalog.option_labels()
        flat = flatten_custom_attributes(data, self.store.get_locations(self.project_id),
                                         options=option_map)
        attr_ids = [a.get("id") for a in data.get("customAttributes") or []
                    if isinstance(a, dict) and a.get("id")]
        values = {aid: flat.pop(aid) for aid in attr_ids if aid in flat}
        labels = catalog.attribute_names()
        shown = [key for key in self._detail_order(catalog) if key in values]
        types = self.store.get_config(self.project_id, "rfi_types") or {}
        type_name = str(types.get(data.get("rfiTypeId")) or "").strip() or None
        extra = self.store.get_rfi_derived(self.project_id, [rfi_id]).get(rfi_id) or {}
        received = received_fallback(data, extra.get("receivedAt"))
        names = extra.get("attachmentNames")
        history = self.store.get_rfi_history(self.project_id, rfi_id)
        people = self.store.get_people(self.project_id)
        timeline_ctx = {"people": people, "locations": self.store.get_locations(self.project_id),
                        "types": types, "attr_labels": labels, "option_map": option_map}
        return {
            # None = not read by a sync yet; names resolved here (no ids in the payload)
            "activity": activity_timeline(history.get("activity"), timeline_ctx),
            "comments": comment_list(history.get("comments"), people),
            "rfi": flat,
            "typeName": type_name,
            "customFields": [{"label": labels[aid], "value": values[aid]} for aid in shown],
            "receivedByNyaAt": received.isoformat() if received else None,
            # None = no file names stored (folder not read by a sync yet, or no attachments;
            # the frontend tells them apart with `attachmentsCount`)
            "attachmentNames": list(names) if names else None,
            # the same names with the opaque ref the per-file download takes
            "attachments": ([{"name": n, "ref": r} for n, r in zip(names, file_refs(names))]
                            if names else None),
            "hasDetail": rfi.has_detail,
        }

    # ------------------------------------------------------------------ mutations

    def decide(self, view, rfi_id: str, decision: str | None, expected_version: int | None,
               signature: str, user) -> dict:
        name, n = self._resolve(view)
        ctx = self._context()

        def evaluate(rfi: StoredRfi | None) -> tuple[str | None, bool]:
            if rfi is None:
                return None, decision is None
            ev = collect_evidence(rfi.data, ctx["types"], ctx["options"])
            candidate = is_candidate(extract_columns(rfi.data), rfi.deleted_at is not None,
                                     ctx["user_id"])
            eligible = (candidate and classify(ev, n) is not None) or decision is None
            return evidence_signature(ev), eligible

        try:
            self.store.decide_atomic(self.project_id, n, rfi_id, decision, expected_version,
                                     signature, evaluate, f"{user.oid}|{user.upn}")
        except Conflict:
            row, bucket = self._current(name, n, rfi_id, user, ctx)
            raise Conflict(row, bucket) from None
        row, bucket = self._current(name, n, rfi_id, user, ctx)
        return {"row": row, "bucket": bucket}

    def mark_seen(self, view, user, cutoff: Any) -> None:
        name, _ = self._resolve(view)
        cutoff = parse_ts(cutoff)
        if cutoff is None:
            raise ValueError("cutoff required")
        self.store.set_last_seen(self.project_id, user.oid, name, min(cutoff, self.now()))
