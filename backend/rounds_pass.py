"""The review-rounds pass (plan `docs/superpowers/plans/2026-12-09-rfi-review-rounds.md`,
Task 3): DB only, never ACC. For a set of stored RFIs it plans their rounds from the stored
activity log (`rfi_rounds.plan_rounds`: the reopen entries; a log not read or in the old format
leaves the stored rounds as they are) and the rounds the sync saw reopen (written by the
stores' upserts), derives each round's Received by NYA and sticky NYA mark
(`rfi_rounds.derive_values`) and writes only what changed (`Store.upsert_rfi_rounds`, guarded:
a quiet pass writes nothing, so no view cache moves).

Run by the sync at the end of every run (the RFIs whose rows or logs it wrote), after the rule
pass, and by `rounds_cli backfill` for every stored RFI. Stored rounds never renumber; an RFI the
backfill has not split yet has none stored, so it is numbered straight from its log.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable

from backend import rfi_rounds
from backend.rfi_rules import fallback_involved

log = logging.getLogger(__name__)

BATCH = 200


@dataclass
class PassResult:
    """Counts of one pass (RFIs read, RFIs with two or more rounds, rounds added / moved /
    written) and the warnings: RFI labels (numbers, never ids) per warning code."""
    read: int = 0
    multi: int = 0
    added: int = 0
    moved: int = 0
    written: int = 0
    unsplit: int = 0  # stored sync rounds whose log is not read / not current yet
    regrouped: int = 0  # RFIs whose group / round start moved after their rounds
    warnings: dict[str, list[str]] = field(default_factory=dict)
    # RFI id -> round 2's planned start, of every RFI with two or more rounds (written or not:
    # the backfill's dry run lists late values from it)
    round2: dict[str, datetime] = field(default_factory=dict)

    def merge(self, other: "PassResult") -> None:
        for k in ("read", "multi", "added", "moved", "written", "unsplit", "regrouped"):
            setattr(self, k, getattr(self, k) + getattr(other, k))
        self.round2.update(other.round2)
        for code, labels in other.warnings.items():
            self.warnings.setdefault(code, []).extend(labels)

    def counts(self) -> dict[str, int]:
        return {"rounds_rfis": self.multi, "rounds_added": self.added,
                "rounds_moved": self.moved, "rounds_written": self.written,
                "rounds_regrouped": self.regrouped}

    def warning_lines(self) -> list[str]:
        """Plain-words run warnings (`sync_runs.warnings`), with the codes for searching."""
        out = []
        late = self.warnings.get(rfi_rounds.ROUND_INSERTED_LATE) or []
        if late:
            out.append(f"review rounds: {len(late)} RFI(s) show a reopen between rounds already "
                       f"listed; folded into the round it falls in ({rfi_rounds.ROUND_INSERTED_LATE})")
        vanished = [lab for code, labs in self.warnings.items()
                    if code.startswith(rfi_rounds.ROUND_VANISHED) for lab in labs]
        if vanished:
            out.append(f"review rounds: {len(set(vanished))} RFI(s) have a round their activity "
                       f"log no longer shows; kept ({rfi_rounds.ROUND_VANISHED})")
        return out


def first_round_state(store, project_id: str, ids: list[str]) -> set[str]:
    """The RFIs of `ids` whose round-1 row (the bare id, today's single row) holds a stored NYA
    value or an Accept / Reject decision: their round 1 stays listed (`derive_values`
    `keep_first`), so nothing typed or decided before the split is ever hidden."""
    if not ids:
        return set()
    out: set[str] = set()
    cols = [c["id"] for c in store.list_internal_columns(project_id, kind="rfi")]
    if cols:
        out |= {rid for (_c, rid) in store.get_internal_value_times(project_id, cols, ids)}
    want = set(ids)
    for v in store.list_all_views(project_id, "rfi"):
        out |= want & set(store.get_view_decisions(project_id, v["id"]))
    return out


def _renumberable(store, project_id: str, rid: str, stored) -> bool:
    """Whether `rid`'s later rounds may still be renumbered from its log: every one only the
    sync's (`sync`) and none holding a stored NYA value (decisions are per RFI, so never in
    the way). Read only for such RFIs (rare: a reopen seen before the log was read)."""
    later = [r for r in stored if r.round_no > 1]
    if not later or any(r.start_source != "sync" for r in later):
        return False
    cols = [c["id"] for c in store.list_internal_columns(project_id, include_archived=True,
                                                          kind="rfi")]
    if not cols:
        return True
    keys = [rfi_rounds.row_key(rid, r.round_no) for r in later]
    return not store.get_internal_value_times(project_id, cols, keys)


def _label(data: dict) -> str:
    return str((data or {}).get("customIdentifier") or "(no number)")


def plan_rfis(store, project_id: str, ids: Iterable[str], *,
              received_rule: Callable[[list], datetime | None] | None,
              involved: Callable[[dict], bool] | None, user_id: str | None,
              now: datetime, batch: int = BATCH, write: bool = True) -> PassResult:
    """Plan and (with `write`) store the rounds of `ids`, `batch` RFIs per read / write.
    `received_rule(entries) -> time`: the project's received rule over activity entries (None:
    no history-based dates, the round start counts); `involved(data)`: the received rule on
    current data (None: the fallback, assigned to `user_id`)."""
    ids = sorted({str(i) for i in ids}, key=lambda x: x.encode("utf-8"))
    out = PassResult()
    accounts = {user_id} if user_id else set()
    try:
        accounts |= {a for a in store.nya_seen_accounts(project_id) if a}
    except Exception:  # noqa: BLE001 - earlier accounts only widen the response match
        log.warning("project %s: earlier NYA accounts not read (rounds pass)", project_id)
    for i in range(0, len(ids), max(1, batch)):
        inputs = store.rfi_round_inputs(project_id, ids[i:i + batch])
        plans: dict[str, list[rfi_rounds.RfiRound]] = {}
        kept: set[str] | None = None  # read once per batch, only when an RFI splits
        multi: list[str] = []  # the batch's RFIs with two or more rounds
        for rid, inp in inputs.items():
            if rfi_rounds.SEP in rid:
                continue  # never an ACC id; a row key never names a stored RFI
            out.read += 1
            data = inp.get("data") or {}
            log_entries = inp.get("log") if inp.get("logCurrent") else None
            starts = rfi_rounds.reopen_starts(log_entries) if log_entries is not None else None
            stored = list(inp.get("rounds") or ())
            plan = rfi_rounds.plan_rounds(stored, starts, first_seen=now,
                                          renumber=_renumberable(store, project_id, rid, stored))
            for code in plan.warnings or ():
                out.warnings.setdefault(code, []).append(_label(data))
            if len(plan.rounds) < 2:
                continue
            out.multi += 1
            multi.append(rid)
            if starts is None and any(r.start_source == "sync" for r in plan.rounds):
                out.unsplit += 1
            try:
                now_inv = (bool(involved(data)) if involved is not None
                           else fallback_involved(data, user_id))
            except Exception:  # noqa: BLE001 - a rule that raises counts as not involved
                now_inv = False
            if kept is None:
                kept = first_round_state(store, project_id, list(inputs))
            values = rfi_rounds.derive_values(
                plan.rounds, data=data, log=log_entries, received_rule=received_rule,
                involved_now=now_inv, accounts=accounts, rfi_received=inp.get("receivedAt"),
                rfi_mark=inp.get("nyaFirstSeenAt"), now=now, keep_first=rid in kept)
            two = next((r.started_at for r in values if r.round_no == 2), None)
            if two is not None:
                out.round2[rid] = two
            have = {r.round_no: r for r in stored}
            changed = [r for r in values
                       if r.round_no not in have or not have[r.round_no].same_values(r)]
            if changed:
                plans[rid] = changed
                out.added += sum(1 for r in changed if r.round_no not in have)
                out.moved += sum(1 for r in changed if r.round_no in have
                                 and have[r.round_no].started_at != r.started_at)
        if write and (plans or multi):
            # the rounds and the groups that follow them in one transaction (a failed regroup
            # writes no round either, so the RFIs stay pending and the next pass retries): a
            # round the log confirmed moves `open_round_at` to its start, a round only the sync
            # saw counts as not answered (every multi-round RFI of the batch, written or not,
            # so rows stored before this rule heal too; guarded: a quiet pass writes nothing)
            wrote, regrouped = store.write_rounds_and_regroup(project_id, plans, multi,
                                                              involved=involved)
            out.written += wrote
            out.regrouped += regrouped
        elif plans:
            out.written += sum(len(v) for v in plans.values())
    return out
