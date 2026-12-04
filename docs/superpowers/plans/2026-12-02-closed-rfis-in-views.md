# Closed RFIs in the views — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every conditions-mode view lists every RFI NYA took part in (sticky per-RFI mark), split into four groups (With NYA now / Open, with others / Closed / All), with coverage notices and a gated rollout.

**Architecture:** Per-RFI sticky involvement columns + stored `view_group` + `detail_stale` on `rfi_derived` (migration 12), written by the sync upsert (current data, received rule), by `set_received_v2` (history) and by a DB-only `refresh_involvement` pass on rule-hash change. View list = `in_scope AND marked AND live`, read per group; counts via one GROUP BY. ACC search stays narrow (R4).

**Tech Stack:** Python 3.11, FastAPI, psycopg 3 / Postgres, pytest; React/Vite, vitest, AG Grid, ExcelJS.

**Spec:** `docs/superpowers/specs/2026-12-02-closed-rfis-in-views-design.md` ("Revision 1" R1–R10 overrides §1–§7).

## Global Constraints

- Branch `feat/closed-rfis` off `v2`. Never commit to `v2`/`main` directly. No push until rollout (memory: no dormant pushes).
- Test cmd (bash): `export PG_TEST_DB=cadocmgr_test; PY="C:/Users/abindal/AppData/Local/pypoetry/Cache/virtualenvs/ca-document-manager-UreN34eP-py3.11/Scripts/python.exe"; "$PY" -m pytest <args>`. Never two Postgres suites at once; never switch branches while a suite runs. `PG_TEST_DB` never `cadocmgr`.
- Frontend tests: `cd frontend && npm test` ; lint `npm run lint`.
- Every store change: `Store` protocol docstring in `backend/store.py` + `tests/fakes.py:InMemoryStore` + `backend/pg_store.py:PostgresStore` + test in `tests/test_store_contract.py` (fixture `store`, both backends).
- Migration 12 appended to `backend/db.py:MIGRATIONS` (append-only; never edit 1–11). Additive only (no DROP/RENAME/DELETE/TRUNCATE/ALTER TYPE).
- `TERMINAL_STATUSES = ("closed", "void", "rejected")` in `backend/store.py` next to `OPEN_STATUSES`. `conditions/fields.CLOSED_STATUSES` unchanged.
- Groups: 1 = `with_nya`, 2 = `open_other`, 3 = `closed`, `all` = 1+2+3. UI names: "With NYA now", "Open, with others", "Closed", "All". Default `with_nya`. URL param `show`.
- Mark is sticky: nothing ever clears `nya_first_seen_at` (rule change, rollback, reconnect).
- History half uses `received_at_v2` from history only, never the `fallback` dates.
- Legacy-mode projects unchanged (legacy view path untouched; `became_candidate_at` keeps the legacy open+assigned transition whenever an upsert gets `scope=None`). `shadow` mode: groups not supported (legacy answer served, as today).
- No IDs in UI; loud notices, never silent drops (memory: loud failures, no IDs in UI).
- Frontend tasks: invoke `impeccable` and `taste` skills before writing UI.
- Builders never run against the live DB (`cadocmgr`) and never perform the rule switch; the runbook (Task 14) is for the operator. Any branch CLI run migrates the DB it opens (`pg_store.open_store` -> `db.migrate`).
- Dark deploy must not change any project's received rule: migration 12 pins `LEGACY_RECEIVED` for every existing project without a stored `received:rfi` (Task 2). `DEFAULT_RECEIVED` widening then affects only projects created after deploy.

## Review Focus

1. RFI reopened from `rejected`/`closed` → must leave group 3, get `detail_stale`, and return to group 1 only if NYA is assignee/co-reviewer now. Test: Task 3 `test_upsert_reopened_terminal_regroups_and_flags_detail`.
2. NYA left as assignee on an `answered` RFI → group 2, never group 1. Test: Task 3 `test_view_group_answered_with_nya_is_group_2`.
3. Rule widened at switch → no "new" badge flood (became_candidate_at untouched by `refresh_involvement`/`rescope`). Test: Task 4 `test_refresh_involvement_never_touches_became_candidate_at`; Task 9 `test_rule_switch_marks_no_rows_new`.
4. Deleted-in-ACC RFI that NYA took part in → not listed, counted in `gone_from_acc`. Test: Task 5 `test_view_health_counts_gone_marked_rows`.
5. Received rule unusable (CompileError) → upserts fall back to legacy "assigned to identity user" for group/mark, no crash, warning. Test: Task 7 `test_unusable_received_rule_falls_back_to_assignee`.
6. Rule save racing a sync → save waits for / refuses on the sync lock; never interleaves. Test: Task 8 `test_put_settings_waits_for_running_sync`.
7. Unmarked RFI never decidable/returned in conditions mode. Test: Task 9 `test_decide_unmarked_rfi_refused`.

---

### Task 1: R10 — old-format activity logs count as not current

**Files:**
- Modify: `backend/history.py` (add `log_is_current`)
- Modify: `backend/store.py` (`get_history_signatures` docstring), `tests/fakes.py`, `backend/pg_store.py:1353-1366`
- Test: `tests/test_history.py`, `tests/test_store_contract.py`, `tests/test_backfill_history.py`

**Interfaces:**
- Produces: `backend.history.log_is_current(entries: list | None) -> bool` — True iff `entries` is a list and every dict entry has key `"model"` (empty list = True; None = False). `Store.get_history_signatures` returns activity signature None when stored entries fail `log_is_current` (comments part unaffected). Same predicate used by Task 5 `view_health`.

- [ ] Step 1: tests
```python
# tests/test_history.py
def test_log_is_current():
    assert log_is_current([]) is True
    assert log_is_current([{"id": "1", "model": "rfi"}]) is True
    assert log_is_current([{"id": "1", "model": "rfi"}, {"id": "2"}]) is False
    assert log_is_current(None) is False

# tests/test_store_contract.py
def test_history_signatures_treat_old_format_log_as_unread(store, clock, rfi_factory):
    # set_activity_log(P, {a: ("sig-a", None, [{"id": "1", "verb": "create"}])}) + comments ("c", [])
    # set_activity_log(P, {b: ("sig-b", None, [{"id": "1", "model": "rfi"}])})
    assert store.get_history_signatures(P, [a, b]) == {a: (None, "c"), b: ("sig-b", None)}

# tests/test_backfill_history.py
def test_backfill_rereads_old_format_logs(...):  # stored log without "model", same updatedAt -> re-read, pending 0 after
```
- [ ] Step 2: run `"$PY" -m pytest tests/test_history.py tests/test_store_contract.py -k "log_is_current or old_format" tests/test_backfill_history.py -v` → FAIL.
- [ ] Step 3: implement `log_is_current`; fake uses it; PG: `CASE WHEN activity_entries IS NOT NULL AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(activity_entries) e WHERE jsonb_typeof(e) = 'object' AND NOT e ? 'model') THEN activity_signature END`; keep row in result when comments part present.
- [ ] Step 4: rerun → PASS; full `tests/test_sync.py tests/test_backfill_history.py` green.
- [ ] Step 5: `git commit -m "fix(history): re-read activity logs stored without model"`

### Task 2: Migration 12 + constants + StoredRfi fields

**Files:**
- Modify: `backend/db.py` (add `_MIGRATION_CLOSED_RFIS`, `(12, _MIGRATION_CLOSED_RFIS)`), `backend/store.py`, `backend/pg_store.py` (`_rfi`, `_RFI_COLS` reads, `get_rfi_derived`), `tests/fakes.py`
- Test: `tests/test_store_contract.py`, `tests/test_view_groups.py` (create)

**Interfaces:**
- Produces (`backend/store.py`):
  - `TERMINAL_STATUSES = ("closed", "void", "rejected")`
  - `NON_TERMINAL_STATUSES = ("draft", "submitted", "open", "openRev1", "openRev2", "answered", "answeredManager", "answeredRev1", "answeredRev2")` (known codes; seed of the R4 filter)
  - `is_terminal(status) -> bool` = status in TERMINAL_STATUSES; every non-terminal test in code uses `not is_terminal(...)` (unknown codes = non-terminal), never membership in `NON_TERMINAL_STATUSES`.
  - `Store.list_live_statuses(project_id) -> set[str]` (protocol + fake + PG `SELECT DISTINCT status ... WHERE deleted_at IS NULL`; contract test). Task 7 R4 filter = `NON_TERMINAL_STATUSES` + (stored live statuses - TERMINAL - {None}); an unknown code → warning `"unknown RFI status <code>"` (once per run).
  - `VIEW_GROUPS = {"with_nya": 1, "open_other": 2, "closed": 3}`; `GROUP_KEYS = ("with_nya", "open_other", "closed", "all")`
  - `view_group(status: str | None, involved_now: bool) -> int` — 3 if status in TERMINAL; 1 if status in OPEN_STATUSES and involved_now; else 2.
  - `legacy_involved(data: dict, user_id: str | None) -> bool` — user_id in `extract_columns(data)["assigned_ids"]` (any status).
  - `StoredRfi` new trailing defaulted fields: `view_group: int | None = None`, `nya_first_seen_at: datetime | None = None`, `nya_seen_source: str | None = None`.
  - `get_rfi_derived` adds keys `nyaFirstSeenAt`, `nyaLastSeenAt`, `nyaSeenSource`, `nyaSeenAccount`, `viewGroup`, `detailStale`.
- Migration 12 SQL (exact columns):
  - `ALTER TABLE rfi_derived ADD COLUMN nya_first_seen_at timestamptz, ADD COLUMN nya_last_seen_at timestamptz, ADD COLUMN nya_seen_source text CHECK (nya_seen_source IN ('current','history')), ADD COLUMN nya_seen_account text, ADD COLUMN view_group smallint CHECK (view_group IN (1,2,3)), ADD COLUMN detail_stale boolean NOT NULL DEFAULT false;`
  - `ALTER TABLE projects ADD COLUMN involvement_hash text;`
  - `CREATE INDEX rfi_derived_view_group ON rfi_derived (project_id, view_group) WHERE nya_first_seen_at IS NOT NULL;`
  - Pin (data step, same migration): for every existing `projects` row with no `app_config` `received:rfi` row, insert `{"version": 1, "value": <LEGACY_RECEIVED literal>}` (`ON CONFLICT DO NOTHING`) + one `audit_log` row (by `migration-12`, action `SETTINGS_AUDIT_ACTIONS["received:rfi"]`). Builder confirms `app_config`/`audit_log` columns against `pg_store._put_config` / `_audit`; fake mirrors it in its migration-12 backfill helper. Test asserts the literal equals `conditions.history.LEGACY_RECEIVED` (drift guard) and a stored doc is not overwritten.
  - Backfill (exact under today's assignee-only rule, so the list does not change at deploy): insert missing `rfi_derived` rows for every `rfis` row (`ON CONFLICT DO NOTHING`); history half `nya_first_seen_at = received_at_v2, nya_last_seen_at = received_at_v2, nya_seen_source='history'` where `received_at_v2 IS NOT NULL`; current half `COALESCE(nya_first_seen_at, now())`, source `COALESCE(source,'current')`, last seen `now()` where identity `user_id = ANY(r.assigned_ids)`; `nya_seen_account` = identity user_id for marked rows; `view_group` = 3 terminal / 1 open-statuses AND assigned to identity / else 2.
- All StoredRfi reads in PG fill the new fields (LEFT JOIN rfi_derived); fake keeps them in its derived map.

- [ ] Step 1: tests
```python
# tests/test_view_groups.py
@pytest.mark.parametrize("status,inv,g", [("open",True,1),("openRev2",True,1),("open",False,2),
    ("answered",True,2),("draft",True,2),("submitted",False,2),("weirdNew",True,2),
    ("closed",True,3),("void",False,3),("rejected",True,3)])
def test_view_group(status, inv, g): assert view_group(status, inv) == g
def test_legacy_involved_any_status(rfi_factory): ...  # closed + assigned NYA -> True; other user -> False

# tests/test_store_contract.py
def test_migration_12_closed_rfis_is_additive():  # MIGRATIONS[11] == (12, db._MIGRATION_CLOSED_RFIS); 1..12; no DROP/RENAME/TRUNCATE/DELETE/ALTER TYPE
@pytest.mark.db
def test_migration_12_backfill_marks_and_groups(pg_store, ...):
    # apply 1..11, seed: open assigned NYA; closed with received_at_v2; open other; answered NYA; then 12:
    # open-NYA: group 1, source current; closed+v2: group 3, first_seen == received_at_v2, source history;
    # open-other: group 2, unmarked; answered-NYA: group 2, marked current
def test_stored_rfi_exposes_involvement_fields(store, rfi_factory): ...  # defaults None before any write
@pytest.mark.db
def test_migration_12_pins_legacy_received(pg_store, ...)  # no doc -> version 1 == LEGACY_RECEIVED, audited; stored doc untouched
def test_list_live_statuses(store, rfi_factory)  # deleted rows excluded
```
- Update `test_migration_11_attachment_files_is_additive`: `db.MIGRATIONS[10]`, `range(1, 13)`.
- [ ] Step 2: run → FAIL. Step 3: implement. Step 4: `"$PY" -m pytest tests/test_view_groups.py tests/test_store_contract.py -v` → PASS (pg variants run).
- [ ] Step 5: `git commit -m "feat(db): migration 12 involvement, view group, detail stale"`

### Task 3: Store — current-data half in upsert (mark, group, detail_stale, became_candidate_at)

**Files:** `backend/store.py` (protocol), `tests/fakes.py:934-975`, `backend/pg_store.py:1782-1870`; Test: `tests/test_store_contract.py`

**Interfaces:**
- Consumes: Task 2 helpers.
- Produces: `upsert_search_rows(project_id, rows, *, scope: ScopeFn | None = None, involved: ScopeFn | None = None) -> int`; same for `upsert_detail_rows`. Per written row, same transaction:
  - `inv = involved(merged)` (None → `legacy_involved(merged, identity user_id)`).
  - inv → `nya_first_seen_at = COALESCE(old, now)`, `nya_seen_source = COALESCE(old, 'current')`, `nya_seen_account = COALESCE(old, identity user_id)`, `nya_last_seen_at = now`. Not inv → mark columns unchanged.
  - `view_group = view_group(status, inv)`.
  - `detail_stale = true` when stored status (before) and new status differ in TERMINAL membership; `upsert_detail_rows` sets `detail_stale = false` on every successful detail write, payload-identical ones included (a detail read that also flips status leaves false).
  - `became_candidate_at`: `scope is None` (legacy/shadow callers) → today's rule unchanged (transition on `legacy_in_scope`: open + assigned to identity). `scope` given (conditions) → insert: `now` if group 1 else NULL; update: `now` when new group 1 and (old group != 1 or row was deleted), else unchanged; not tied to `in_scope`. `in_scope = scope(merged)` as today.
  - Unchanged-data search rows still skipped (no write). Detail rows: identical payload skips the `rfis` write but still clears `detail_stale` (PG: separate `UPDATE rfi_derived SET detail_stale=false` for all ids in the call, same tx; fake: same).

- [ ] Step 1: contract tests
```python
def test_upsert_marks_current_involvement_and_group(store, clock, rfi_factory)
    # open+NYA assignee -> group 1, first_seen=t0, source "current", account ME; open other -> group 2, first_seen None
def test_upsert_mark_is_sticky_and_advances_last_seen(store, clock, rfi_factory)
    # reassign away at t1 -> first_seen t0 kept, last_seen t0, group 2; back at t2 -> last_seen t2
def test_upsert_involved_predicate_counts_coreviewer(store, clock, rfi_factory)
    # involved=lambda d: ME in ids(assignedTo)+ids(coReviewers); coReviewer only -> group 1
def test_view_group_answered_with_nya_is_group_2(store, rfi_factory)
def test_upsert_reopened_terminal_regroups_and_flags_detail(store, clock, rfi_factory)
    # closed (detail) -> search row status "open" NYA: group 1, detail_stale True; upsert_detail_rows -> False
def test_upsert_open_to_closed_flags_detail_stale(store, rfi_factory)
def test_became_candidate_at_tracks_group_1_entry(store, clock, rfi_factory)
    # insert closed -> None; insert open NYA -> t0 (== first_seen, not "new"); open other -> NYA at t1 -> t1;
    # scope fn excluding row does not change became_candidate_at
def test_identical_detail_clears_detail_stale(store, rfi_factory)
    # detail closed; search row -> open (stale True); upsert_detail_rows with identical payload -> False
def test_legacy_coreviewer_then_assignee_gets_candidate_at(store, clock, rfi_factory)
    # scope=None, involved=widened: open coReviewer NYA at t0 (none); assignee NYA at t1 -> t1
```
- Existing `test_became_candidate_at_on_transition_only` and tests at `tests/test_store_contract.py:510-535` must still pass unchanged (legacy rule == group 1); adjust only tests that pass a custom `scope` and assert `became_candidate_at`, listing them in the commit body.
- [ ] Step 2: FAIL. Step 3: implement (PG: second statement in same tx `INSERT INTO rfi_derived ... ON CONFLICT DO UPDATE` for the written ids, reading old status/group via the existing `FOR UPDATE` select — extend it to fetch `status, deleted_at` and the derived `view_group`). Step 4: `-k "upsert or became or view_group"` + full contract file PASS.
- [ ] Step 5: `git commit -m "feat(store): involvement mark and view group on upsert"`

### Task 4: Store — history half, rule-change pass, rescope stops touching became_candidate_at

**Files:** `backend/store.py`, `tests/fakes.py:997,1352`, `backend/pg_store.py:1446,1892`; Test: `tests/test_store_contract.py`

**Interfaces:**
- Produces:
  - `set_received_v2(project_id, values)` additionally, per rid with `received_at is not None`: `nya_first_seen_at = LEAST(COALESCE(old, at), at)`, source `'history'` when the row was unmarked or `at < old first_seen` (first sighting wins), `nya_last_seen_at = GREATEST(COALESCE(old, at), at)`; account: when the first sighting is replaced (unmarked or `at < old`) → current identity user_id together with time/source, else unchanged. None values never clear.
  - `refresh_involvement(project_id: str, involved: ScopeFn, involvement_hash: str) -> dict` — one tx, project row locked: for every row (deleted too) compute `inv = involved(data)`; marks as Task 3 (sticky); recompute `view_group`; never touches `became_candidate_at`, `in_scope`, `detail_stale`; set `projects.involvement_hash`. Returns `{"marked": newly marked, "regrouped": rows whose group changed}`. Unknown project → KeyError.
  - `rescope(...)`: rows newly in scope keep `became_candidate_at` (docstring updated).
  - `get_project` returns `involvement_hash`.

- [ ] Step 1: tests
```python
def test_set_received_v2_marks_history_first_sighting(store, clock, rfi_factory)
    # unmarked row, v2=Mar 3 -> first_seen Mar 3, source history; later current mark keeps Mar 3
def test_set_received_v2_earlier_history_replaces_later_current(store, clock, rfi_factory)
def test_set_received_v2_none_never_clears_mark(store, rfi_factory)
def test_set_received_v2_earlier_history_replaces_account(store, clock, rfi_factory)  # current mark account A; identity now B; earlier v2 -> account B, source history
def test_refresh_involvement_marks_regroups_sets_hash(store, clock, rfi_factory)
def test_refresh_involvement_narrower_rule_keeps_marks(store, rfi_factory)  # R2 sticky
def test_refresh_involvement_never_touches_became_candidate_at(store, clock, rfi_factory)
def test_rescope_keeps_became_candidate_at(store, clock, rfi_factory)  # replaces assertion at :2711
```
- [ ] Steps 2–4 as above. Step 5: `git commit -m "feat(store): history marks, refresh_involvement"`

### Task 5: Store — group reads, counts, health, detail queue

**Files:** `backend/store.py`, `tests/fakes.py`, `backend/pg_store.py`; Test: `tests/test_store_contract.py`

**Interfaces:**
- Produces:
  - Names: new read methods start with a `snapshot_cli.READ_PREFIXES` entry; Task 10 adds `"view_"`, `"detail_"` (check no write method starts with them).
  - `view_rows(project_id: str, group: int | None) -> list[StoredRfi]` — live, `in_scope`, marked, `view_group = group` (None = all three); ordered by id (byte order).
  - `view_group_counts(project_id: str) -> dict[int, int]` — same filter, one `GROUP BY view_group`; missing groups → 0 (`{1: n, 2: n, 3: n}`).
  - `view_health(project_id: str) -> dict` → `{"history_unread": int, "gone_from_acc": int, "detail_waiting": int}`: history_unread = live rows with no stored activity log or `not log_is_current` (comments ignored; STALE signature with entries stored does not count); gone_from_acc = marked rows with `deleted_at` set; detail_waiting = live marked group-3 rows with `detail_stale` or `NOT has_detail`.
  - `detail_due(project_id: str, limit: int) -> list[str]` — live rows with `detail_stale` (any group, marked or not) first, then live marked group-3 rows with `NOT has_detail`; each part oldest `acc_updated_at` first (NULLS FIRST), then id. Failed fetch leaves the flag → next run retries.
  - `nonterminal_without_detail(project_id: str) -> list[str]` — live `in_scope`, status not in TERMINAL, `NOT has_detail`, id order.

- [ ] Step 1: tests
```python
def test_view_rows_filters_scope_mark_group(store, rfi_factory)
def test_view_group_counts_match_view_rows(store, rfi_factory)  # len(view_rows(g)) == counts[g] for g in 1..3
def test_view_health_counts_unread_and_old_format(store, rfi_factory)
def test_view_health_counts_gone_marked_rows(store, rfi_factory)
def test_detail_due_oldest_first_and_limit(store, rfi_factory)
def test_nonterminal_without_detail_skips_closed(store, rfi_factory)
def test_detail_due_includes_reopened_stale_rows(store, rfi_factory)  # closed->open with has_detail: listed until a detail write
```
- [ ] Steps 2–4. Step 5: `git commit -m "feat(store): group reads, counts, health"`

### Task 6: Conditions — widened default rule, involvement predicate, ordered rule pipeline

**Files:** `backend/conditions/history.py`, `backend/conditions/project.py`, `backend/store.py:47` (`default_scope`); Test: `tests/test_conditions_project.py`, `tests/test_conditions_history.py`

**Interfaces:**
- Produces:
  - `DEFAULT_RECEIVED["condition"] = {"any": [{"field": "assignedTo", "op": "in", "values": [{"ref": "connection"}]}, {"field": "coReviewers", "op": "in", "values": [{"ref": "connection"}]}]}`. `LEGACY_RECEIVED` (old assignee-only definition) kept as a constant in `backend/conditions/history.py` for the rules file / rollback.
  - `NYA_SCOPE = {"v": 1, "kind": "rfi", "root": {"all": []}}` in `project.py`; `store.default_scope()` returns `{"rfi": NYA_SCOPE}` for new projects (stored scopes untouched). Scope compile accepts the empty `all` (matches every row).
  - `involvement_predicate(store, project_id, ctx=None) -> tuple[ScopeFn, str] | CompileError` — `compile_received(defn, ctx).matches` and `received_hash(...)`.
  - `ensure_involvement(store, project_id, ctx=None) -> dict | None` — when `received_hash != projects.involvement_hash`: `store.refresh_involvement`. Caller holds sync lock. Unusable rule → None + warning.
  - `apply_rules(store, project_id, ctx=None, *, rederive_limit: int | None) -> dict` — order (R7): (1) if involvement hash stale: `rederive_received` until backlog empty (uncapped), else capped at `rederive_limit`; (2) `ensure_involvement`; (3) `ensure_scope`. Returns `{"received_rederived", "marked", "regrouped", "rescoped"}`.
  - `rederive_received(..., limit: int | None)` — None = loop in batches of 2000 until empty.
  - `live_scope_rows` filters out unmarked rows (`nya_first_seen_at is None`) and carries `view_group`.
  - `involvement_current(store, project_id, ctx=None) -> bool` — `projects.involvement_hash == received_hash(current defn)`. Read path (Task 9): stale scope OR stale involvement → stored marks/groups with the existing stale warning (`stale: true`); involvement never evaluated in-process (history half needs re-derivation). Unusable received rule → stored rows + warning.

- [ ] Step 1: tests
```python
def test_default_received_matches_assignee_or_coreviewer(...)
def test_empty_scope_matches_everything(...)
def test_apply_rules_order_and_uncapped_rederive_on_rule_change(memory_store, ...)
    # 2500 rows with stored entries, coreviewer-only history; after switch: all marked source history, hashes set
def test_apply_rules_capped_when_rule_unchanged(...)
def test_ensure_involvement_noop_when_hash_current(...)
def test_live_scope_rows_hides_unmarked(...)
def test_received_only_change_involvement_not_current(...)  # scope hash unchanged, received doc changed, no apply -> False
```
- [ ] Steps 2–4: `"$PY" -m pytest tests/test_conditions_project.py tests/test_conditions_history.py tests/test_conditions_legacy.py -v`. Step 5: `git commit -m "feat(conditions): involvement rule pipeline"`

### Task 7: Sync — involved upserts, narrow search (R4), detail queue (R6)

**Files:** `backend/sync.py` (`_Run.load_scope`, `_reconcile_filter`, `_reconcile`, `_open_refresh`, `incremental`, `full`, `refresh_scope`, `crawl_activities` order, all `upsert_*` call sites); Test: `tests/test_sync.py`, `tests/test_sync_open_refresh.py`

**Interfaces:**
- Consumes: Tasks 3–6.
- Produces:
  - `_Run.involved_fn: ScopeFn | None` set in `load_scope` from `cproject.involvement_predicate` (any mode); passed as `involved=` to every upsert. Unusable rule → None (store legacy fallback) + warning `"received rule could not be evaluated"`.
  - `_reconcile_filter(user_id)` → always `{"status": list(OPEN_STATUSES), "assignedTo": [user_id]}`; `_reconcile` stored set = `candidate_ids(pid, user_id)`; scoped runs without identity skip reconcile with the existing warning. `scope_hint` no longer used for search.
  - `_open_refresh` filter `{"status": sorted(NON_TERMINAL_STATUSES + live non-terminal stored statuses)}` (Task 2 `list_live_statuses`).
  - `note_changes` checks every non-terminal row (`not is_terminal`), not only `_is_open`: silent assignedTo/coReviewers/response changes on answered/draft/unknown rows → `silent_changes` → `mark_stale` (history) + detail fetch (capped by `OPEN_CHANGED_MAX`). `_open_detail_slice` and the window `detail_current` set stay OPEN-only.
  - incremental/full scoped detail set: `nonterminal_without_detail` replaces `scope_without_detail`; every run adds `detail_due(pid, DETAIL_DUE_MAX)` with `DETAIL_DUE_MAX = 60`; count `counts["detail_due"]`.
  - `refresh_scope` calls `cproject.apply_rules(..., rederive_limit=self.rederive_limit)`; counts keys `rescoped`, `received_rederived`, `marked`, `regrouped`.
  - `crawl_activities` order: group-1 rows first (`involved_fn`), then scope, then rest.

- [ ] Step 1: tests
```python
def test_upserts_pass_involved_coreviewer_marks(...)
def test_unusable_received_rule_falls_back_to_assignee(...)
def test_reconcile_search_stays_open_and_assigned_with_wide_scope(fake_acc, ...)  # recorded search bodies
def test_open_refresh_covers_non_terminal_statuses(...)  # answered row reassigned silently -> regrouped, history marked stale, detail fetched
def test_unknown_status_silent_reassign_refreshed(...)  # stored status "weirdNew": in search filter, warning, regrouped, history stale
def test_reopened_row_detail_refetched_and_retried(...)  # closed->open (has_detail): fetched; fetch fails -> still stale -> next run fetches
def test_closed_rows_not_detail_fetched_beyond_cap(...)  # 200 closed never-detailed -> 60 per run
def test_sync_end_applies_rule_change_in_order(...)
```
- [ ] Steps 2–4: `"$PY" -m pytest tests/test_sync.py tests/test_sync_open_refresh.py tests/test_backfill_history.py -v`. Step 5: `git commit -m "feat(sync): involvement, narrow search, closed detail queue"`

### Task 8: Rule saves + CLI rule switch under the sync lock (R7)

**Files:** `backend/app_conditions.py:846-860`, `backend/conditions_cli.py`, `frontend/src/lib/setup.js` (`sync_running` words); Test: `tests/test_app_conditions.py`, `tests/test_conditions_cli.py`

**Interfaces:**
- Produces:
  - `put_settings` for `scope`, `received`, `tags`: `store.try_sync_lock(pid, timeout=SETTINGS_LOCK_WAIT)` (20 s); not acquired → 409 `sync_running`, nothing written (frontend settings save maps it via `lib/setup.js` words: "A sync is running — try again in a minute."). Held: `put_settings_doc` → `cproject.apply_rules(..., rederive_limit=None)` → release, all in the request (DB only). Apply error after the write → 200 + `warning` + `start_soon("incremental")` (read path shows stale, Task 6). The post-save `start_soon` for these keys is removed.
  - CLI `python -m backend.conditions_cli rules --project <id> save --out <file>` — writes `{"scope": <scope doc value>, "received:rfi": <effective defn>, "versions": {...}}` (DB only).
  - `rules --project <id> template --out <file>` — `{"scope": {"rfi": NYA_SCOPE}, "received:rfi": DEFAULT_RECEIVED}`.
  - `rules --project <id> switch --from <file> [--confirm] [--by <upn>] [--backup <file>]` — dry run prints the diff without `--confirm`; with it: `try_sync_lock(timeout=1800)` (none → exit 1), backup current to `--backup` (default `backups/rules-<id>-<UTC stamp>.json`), `put_settings_doc` scope then `received:rfi` (audited), `apply_rules(rederive_limit=None)`, print JSON counts, release. Refuses (exit 2) unless mode `conditions`, unknown project, or invalid file. Rollback = `switch --from <backup> --confirm`.
  - No `pin` subcommand: migration 12 pins `LEGACY_RECEIVED` (Task 2). `save` exists only in the new CLI; the runbook runs it after deploy.

- [ ] Step 1: tests
```python
def test_put_received_applies_rules_under_lock(...)  # on return: hashes current, marks/groups updated
def test_put_settings_waits_for_running_sync(...)  # lock held by sync thread: waits; held > wait -> 409 sync_running, version unchanged
def test_put_settings_and_sync_never_interleave(...)  # concurrent save + run_sync: final hashes current, order write->rederive->regroup->rescope
def test_rules_switch_dry_run_writes_nothing(memory_store, ...)
def test_rules_switch_confirm_order_and_backup(memory_store, ...)  # docs versions +1, marks, groups, scope hash
def test_rules_switch_lock_busy_exit_1(...)
def test_rules_switch_rollback_keeps_marks(...)
```
- [ ] Steps 2–4. Step 5: `git commit -m "feat(conditions): rule switch CLI and received save sync"`

### Task 9: ViewService + API — groups, counts, notices, why-here

**Files:** `backend/views.py` (`get_view`, `get_view_rows`, `_view_rows`, `_scope`, `rfi_detail`), `backend/app_conditions.py:717` (route), `backend/app.py` (legacy-named `get_view` route if it exposes `group`); Test: `tests/test_views_conditions.py`, `tests/test_app_conditions.py`, `tests/test_views_groups_perf.py` (create)

**Interfaces:**
- Consumes: Task 5 reads.
- Produces:
  - `get_view_rows(view_id, user, q="", fields=None, group: str = "with_nya", notices: bool = False) -> dict`; `get_view(..., group="with_nya", notices=False)`. Unknown group → `ValueError` → route 400 `invalid_group`.
  - Conditions mode: rows from `store.view_rows(pid, VIEW_GROUPS[group] or None for "all")` when scope AND involvement current (Task 6); else stale path filters `live_scope_rows` by stored `view_group` + stale warning. Classification, decisions, `q`, view filter unchanged.
  - Decisions (`_decide_view.evaluate`, `_current_view`, aliased by-name `decide`): `listed` also requires `rfi.nya_first_seen_at is not None`; `_current_view` → (None, None) for unmarked rows. Clearing (decision None) still allowed.
  - By-name route `GET /api/projects/{pid}/views/{view}` (`app.py:get_view`) takes `group` and passes it (conditions alias); invalid → 400 `invalid_group`.
  - Response adds `"group": key`, `"groupCounts": {"with_nya": n1, "open_other": n2, "closed": n3, "all": n1+n2+n3}` (from `view_group_counts`), `"coverage": {"historyUnread": n} | None` (only for groups other than `with_nya` and n > 0), `"notices": {"goneFromAcc": n, "detailWaiting": n}` only when `notices=True`.
  - Legacy mode: `group` ignored; no `groupCounts` key. Shadow mode: unchanged.
  - Route: `GET /api/projects/{pid}/views/{view}/rows?group=...`; `notices = allowed(ctx.access, "manage_members")`.
  - `rfi_detail` adds `"involvement": {"source": "current"|"history", "since": iso} | None` (no ids).

- [ ] Step 1: tests
```python
def test_view_rows_default_group_equals_old_list_plus_coreviewers(...)
def test_view_rows_closed_group_classified_and_decided(...)  # decisions apply in group 3
def test_group_counts_equal_group_row_totals_before_classification(...)
def test_coverage_only_outside_with_nya(...)
def test_notices_only_for_managers(...)  # route-level: staff no "notices"
def test_invalid_group_400(...)
def test_rule_switch_marks_no_rows_new(...)
def test_legacy_mode_ignores_group(...)
def test_rfi_detail_involvement_source_and_since(...)
def test_decide_unmarked_rfi_refused(...)  # empty scope; unmarked live RFI: decide -> Conflict(None, None)
def test_by_name_route_passes_group(...)  # GET /views/<name>?group=closed -> only group-3 ids
def test_received_only_change_view_stale(...)  # involvement hash stale, scope current -> stale warning, stored groups
# tests/test_views_groups_perf.py: 6500 InMemoryStore rows (300 group 1/2, rest group 3).
# Baseline: second store, SAME rows, today's narrow scope (open + assigned NYA in_scope) via
# today's scope_rows path, same warm-up/cache state. Assert p95 of 20
# get_view_rows(group="with_nya") <= 1.2 x baseline p95, and (spy on _place / row build)
# only group-1 rows classified/hydrated for with_nya.
```
- [ ] Steps 2–4: `"$PY" -m pytest tests/test_views.py tests/test_views_conditions.py tests/test_app_conditions.py tests/test_app.py tests/test_views_groups_perf.py -v`. Step 5: `git commit -m "feat(views): four groups, counts, coverage"`

### Task 10: Snapshot / prove group dimension + rollout gate (R8.1–2, R9)

**Files:** `backend/snapshot_cli.py`; Test: `tests/test_snapshot_cli.py`

**Interfaces:**
- Produces:
  - `snapshot()` per view entry: existing bucket keys = group `with_nya` (legacy: today's list); new `"groupIds": {"open_other": [ids], "closed": [ids]}` (conditions only); top-level `"involvement": {rid: "assignee"|"coreviewer"|"both"}` for every RFI in any view's group 1 (from current data vs identity user); `"coverage": view_health(pid)`.
  - `snapshot()` per view (conditions only) `"expectedCoreviewer": [ids]`, computed independently of marks/`view_rows`/`view_group`: every live row (existing `get_`/`all_` reads) with status in OPEN_STATUSES, identity user in coReviewers and not in assignedTo, that the view's plan places (filter + bucket + saved query).
  - `snapshot_cli.READ_PREFIXES` += `"view_"`, `"detail_"`.
  - `diff_views`: compares `groupIds` when both sides have them; key on one side only (`groupIds`, `involvement`, `coverage`, `expectedCoreviewer`; old-format snapshot or legacy side) → `note:`, not a difference.
  - `prove --axis conditions` expected-difference mode: conditions group-1 ids absent in legacy and in `expectedCoreviewer` → `note:`; received-date moves equal to the widened rule's value (`received-check`) → `note:`; scope difference = the switched scope doc → `note:`. Anything else (missing expected co-reviewer, removed id, unexplained bucket/flag/count/decision/received difference) → difference, exit 1.
  - `gate(before: dict, after: dict, labels) -> tuple[list[str], list[str]]` (failures, notes): per shared INC view, expected group 1 = `before` bucket ids + `after.expectedCoreviewer[view]`; `after` group 1 must equal it: extra id → failure; expected co-reviewer missing → failure (`- <number> (co-reviewer expected)`); before-id removed → failure unless the view's filter reads "Received by NYA" and the RFI's received date moved (→ `note:`); additions → `+ <number> (co-reviewer)` notes; `after.coverage.history_unread != 0` → failure.
  - CLI `snapshot_cli gate <before> <after>` → prints lines, exit 1 on any failure, 0 otherwise.

- [ ] Step 1: tests: `test_snapshot_has_group_ids_and_involvement`, `test_gate_allows_coreviewer_additions_only`, `test_gate_fails_when_expected_coreviewer_missing`, `test_gate_fails_on_extra_non_coreviewer`, `test_gate_fails_on_removed_rfi`, `test_gate_received_move_is_note`, `test_gate_fails_when_history_unread`, `test_prove_through_real_memostore_with_groups` (no stub), `test_prove_conditions_expected_differences_are_notes`, `test_prove_conditions_unexplained_difference_fails`, `test_compare_one_sided_keys_are_notes`.
- [ ] Steps 2–4: `"$PY" -m pytest tests/test_snapshot_cli.py -v`. Step 5: `git commit -m "feat(snapshot): groups and rollout gate"`

### Task 11: Excel log reconcile (R8.3)

**Files:** Create `backend/log_reconcile.py`; Modify `backend/snapshot_cli.py` (subcommand); Test: `tests/test_log_reconcile.py` (builds a tiny xlsx with openpyxl in `tmp_path`)

**Interfaces:**
- Produces:
  - `read_log_numbers(path: Path, sheet: str = "RFIs") -> list[str]` — RFI numbers from the column whose header folds to "rfi #"/"rfi no"/"rfi number" (first match; none → ValueError naming the headers seen); blank rows skipped; normalized with `store.number_key`.
  - `reconcile(store, project_id, numbers) -> dict` → `{"in_all": [...], "not_in_acc": [...], "never_with_nya": [...], "gone_from_acc": [...], "unexplained": [...]}`: in_all = live marked in_scope; not_in_acc = no stored row; never_with_nya = stored, unmarked; gone_from_acc = marked + deleted; unexplained = marked live but not in_scope (scope narrowed it) or anything else.
  - CLI `snapshot_cli reconcile-log --project <id> --xlsx <path> [--sheet RFIs]` → prints counts + numbers per class (numbers only, no ids); exit 1 if `unexplained` non-empty, 2 unknown project/file.
- [ ] Steps 1–5 (tests: `test_read_log_numbers_finds_header`, `test_read_log_numbers_missing_header_errors`, `test_reconcile_classes`, `test_reconcile_cli_exit_codes`). Commit `feat(snapshot): reconcile NYA Excel log`.

### Task 12: Frontend lib — group param, URL, cache, words

**Skills:** invoke `impeccable` and `taste` first.

**Files:** `frontend/src/lib/views.js` (`viewRowsUrl`), create `frontend/src/lib/viewGroups.js`, `frontend/src/lib/viewCache.js` (key includes group), `frontend/src/lib/api.js` if it builds the rows URL; Test: `frontend/src/lib/__tests__/viewGroups.test.js`, `views.test.js`, `viewCache.test.js`, `api.test.js` (viewUrl group)

**Interfaces:**
- Produces (`viewGroups.js`):
  - `GROUPS = [{key:"with_nya",label:"With NYA now"},{key:"open_other",label:"Open, with others"},{key:"closed",label:"Closed"},{key:"all",label:"All"}]`, `DEFAULT_GROUP = "with_nya"`
  - `groupFromUrl(search: string) -> string` (unknown/absent → default), `searchWithGroup(search, key) -> string` (default removes `show`)
  - `groupCountText(n: number) -> string` → `"1,204 RFIs NYA took part in"` (`"1 RFI NYA took part in"`)
  - `coverageText(n)` → `"N RFIs not checked yet — closed RFIs NYA took part in may be missing"`; `goneText(n)` → `"N RFIs NYA took part in are no longer in ACC"`; `detailWaitingText(n)` → `"N closed RFIs waiting for a refresh"`
  - `exportGroupLabel(key) -> string` (label) and `exportGroupSlug(key)` (`With_NYA_now`, `Open_with_others`, `Closed`, `All`)
  - `viewRowsUrl(id, q, fields, group)` and `api.js:viewUrl(view, q, fields, group)` add `group` only when not default; `readView/saveView(projectId, view, q, data, group)` cache key includes group.
- [ ] Steps: tests first (`npm test -- viewGroups views viewCache` → FAIL), implement, PASS, `npm run lint`, commit `feat(web): view group helpers`.

### Task 13: Frontend UI — segmented control, notices, why-here, export

**Skills:** invoke `impeccable` and `taste` first.

**Files:** `frontend/src/pages/MainPage.jsx`, create `frontend/src/components/GroupSwitch.jsx`, `frontend/src/components/RFIDetailPanel.jsx`, `frontend/src/components/ExportButton.jsx`, `frontend/src/lib/exportSheets.js`, `frontend/src/lib/inc3LogExport.js`; Test: `frontend/src/components/__tests__/groupSwitch.render.test.jsx`, `frontend/src/lib/__tests__/exportSheets.test.js`, `inc3LogExport.test.js`

**Interfaces:**
- Consumes: Task 12; API fields `group`, `groupCounts`, `coverage`, `notices`, detail `involvement`.
- Produces:
  - `<GroupSwitch value counts onChange />` — segmented control (radiogroup, keyboard arrows), count under/next to each label via `groupCountText`; `all` shows its count too.
  - MainPage: group state from URL `show` (fresh open → default, not remembered per view, not saved into the view); change → `searchWithGroup` + refetch (show-then-refresh with group-keyed cache); coverage notice (warning style) in groups ≠ with_nya when `coverage`; manager notices when `notices` counts > 0; legacy response (no `groupCounts`) → control hidden.
  - Detail panel: "Why it's here: NYA co-reviewer/assignee since <date>" from `involvement` (source current → "seen with NYA since", history → "with NYA since"; date via `lib/dates.js`); hidden when null.
  - Export: file names `RFI_Export_<view>_<groupSlug>_<stamp>.xlsx`, `INC3_Log_<view>_<groupSlug>_<stamp>.xlsx`; sheet header row includes `Show: <group label>`. `ExportButton` gets a `group` prop; `exportInc3Log` refetch passes it (`viewUrl(view, q, [INC3_LOG_FIELD], group)`, or `viewRowsUrl` for saved views — same endpoint as the shown list).
- [ ] Steps: render test (switch shows four choices + counts, default checked, arrow key moves), export name/header tests, `exportButton.inc3.test.jsx` (mock api; group `closed`/`all` → request URL carries `group`; exported RFI numbers == mocked group rows, not default-group rows) → FAIL; implement; `npm test`, `npm run lint`, `npm run build` PASS; commit `feat(web): four groups in the views`.

### Task 14: Docs + rollout runbook (operator runs; builders do not)

**Files:** `CLAUDE.md` (CLIs: `conditions_cli rules ...`, `snapshot_cli gate`, `snapshot_cli reconcile-log`; Key Concepts: groups, sticky mark), `docs/TODO.md`, create `docs/runbooks/2026-12-02-closed-rfis-rollout.md` with exactly the commands below.

- [ ] Step 1: write runbook:
```bash
PY="C:/Users/abindal/AppData/Local/pypoetry/Cache/virtualenvs/ca-document-manager-UreN34eP-py3.11/Scripts/python.exe"
PID="<ucsf project id>"
# 0. full suite on branch (one Postgres suite at a time)
export PG_TEST_DB=cadocmgr_test
"$PY" -m pytest -q && (cd frontend && npm test && npm run lint && npm run build)
# 1. coverage: history backfill to 0 pending (R10 re-reads old-format logs)
"$PY" -m backend.sync --project "$PID" --backfill-history   # repeat until exit 0
# 2. baseline BEFORE deploy with the deployed v2 code (worktree; branch code would apply migration 12)
git worktree add ../cadoc-v2 v2
ROOT="$PWD"; (cd ../cadoc-v2 && cp "$ROOT/.env" . && "$PY" -m backend.snapshot_cli take --project "$PID" --out "$ROOT/backups/closed-before.json"); rm ../cadoc-v2/.env
# 3. deploy (migration 12 at startup: pins LEGACY_RECEIVED where none stored, backfills marks); after first sync:
"$PY" -m backend.sync --project "$PID" --mode incremental
"$PY" -m backend.conditions_cli rules --project "$PID" save --out backups/rules-$PID-before.json
"$PY" -m backend.snapshot_cli take --project "$PID" --out backups/closed-dark.json
"$PY" -m backend.snapshot_cli compare backups/closed-before.json backups/closed-dark.json   # expect exit 0 (one-sided new keys = note: lines)
# 4. switch (gate inputs)
"$PY" -m backend.conditions_cli rules --project "$PID" template --out backups/rules-$PID-nya.json
"$PY" -m backend.conditions_cli rules --project "$PID" switch --from backups/rules-$PID-nya.json            # dry run
"$PY" -m backend.conditions_cli rules --project "$PID" switch --from backups/rules-$PID-nya.json --confirm --backup backups/rules-$PID-prev.json
"$PY" -m backend.conditions_cli received-check --project "$PID"
"$PY" -m backend.sync --project "$PID" --backfill-history   # until exit 0
"$PY" -m backend.snapshot_cli take --project "$PID" --out backups/closed-after.json
# 5. gates (all must exit 0; prove: feature differences = note: lines, unexplained = exit 1)
"$PY" -m backend.snapshot_cli gate backups/closed-dark.json backups/closed-after.json
"$PY" -m backend.snapshot_cli reconcile-log --project "$PID" --xlsx "backups/nya-logs/INC 3 - RFI & Submittal Log.xlsx" --sheet RFIs
"$PY" -m backend.snapshot_cli prove --project "$PID" --axis conditions
# 6. rollback (any gate fails)
"$PY" -m backend.conditions_cli rules --project "$PID" switch --from backups/rules-$PID-prev.json --confirm
```
- [ ] Step 2: commit `docs: closed RFIs rollout runbook`. No live command is run by the builder.
