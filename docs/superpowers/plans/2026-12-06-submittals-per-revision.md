# Submittals: One Row per Revision (change plan)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

Date: 2026-12-06. Status: built 2026-12-06 on `feat/submittals-rev` (Tasks 0-9; live-probe steps open), see the Build-time entries.
Code read on: `.claude/worktrees/release-next2` (branch `release/next2`, head `b6e44d3`: submittals merge `6902198`, migrations 22-23; cell lock `307a97c`, migration 24). People directory (`feat/people-directory`, commit `b4276c3`) takes migration **25**. This change takes **26** and is built only on an integration branch that already has 25 merged (Task 0 Step 1). Line numbers below are from that tree; re-check them at build time.
Parent plan: `docs/superpowers/plans/2026-12-06-submittals-view.md` (its Global Constraints, Review Focus and "RFI call sites keep today's store calls" rule all still bind).

**Goal:** The Submittals table shows **one row per revision**, the way NYA's Excel log has one row per version. Each revision row has its own NYA internal values, its own Accept/Reject decision, its own group, NYA mark, Received / Responded by NYA dates and NYA review due date. The detail panel still shows the whole submittal history, opened on that row's revision. The NYA review due date is Received + **N business days** (Mon-Fri, no holidays). N is a per-project setting, 21 by default; it replaces the 21 calendar days.

**User decisions (2026-12-06, binding):**
- (a) One row per revision. Each row has its own values, decision, group, mark, dates and due date. The panel shows the whole history.
- (b) Due = received + N business days (Mon-Fri, no holidays). N is a per-project setting and replaces 21 calendar days.
- (c) NYA took part in a revision = NYA held any NYA role in **that** revision: ball in court, manager or reviewer.
- (d) UCSF gets INC views for submittals by title tag (the seeded `sub-inc-N` views). Other projects get "All submittals". Both already exist; this plan keeps them working per revision.

**Facts from NYA's log (`backups/nya-logs/INC 3 - RFI & Submittal Log.xlsx`, sheet `Submittals`, read 2026-12-06):** 675 rows for 416 submittal numbers, and 162 numbers have more than one row. Versions are numbered **from 0**, like ACC (0: 414 rows, 1: 164, 2: 44, 3: 25, 4: 12, 5: 3). Eight rows say "0 (reopened)" / "1 (reopened)", meaning one revision was logged twice. "Due (+21 days)" in the log is Rec'd + 21 **calendar** days (2025-03-04 -> 2025-03-25). Titles change between versions ("SEQ 102 WPS Package B" -> "INC3 - SEQ 102 WPS Package B"), so the log keeps a per-row snapshot of the title, while ACC holds only the current title. Row order: 256 of the 259 repeat rows sit right under the row before them, and 230 of those (vs 29) are in **ascending** version order (version 0 above version 1).

**Architecture (one paragraph):** Submittals keep their item tables (`submittals`, `submittal_derived` with the full `revisions` JSON, `submittal_crawl`). A new table **`submittal_revisions`** (migration 26, expand-only) holds one row per (submittal, revision number). It stores only what is per revision: the sticky NYA mark and its `nya_seen_by` keys, `is_current`, `view_group`, the Received / Responded by NYA dates and the first-seen time. It has a generated `row_key = id || '~' || revision`. The row key is the identity of a table row everywhere the view path, decisions, internal values, cell locks and live events key on an "item id". Those columns are all `text` holding an opaque id, so **none of those tables changes**, but every SQL join from them back to a submittal (e.g. `_LIVE_NOT_IGNORED`) is rewritten to join through `submittal_revisions.row_key` (Task 4). The kind-addressed **table-row** reads (`item_versions`, `item_rows_versioned`, `item_view_rows`, `item_group_counts`, `get_submittal_row`, the decision lock) join `submittal_revisions` and return one `SubmittalRow` per revision, keyed by `row_key`. **Item-level** reads (`item_scope_ids`, `find_items`, `item_health`, Try it's scope, the live value lists and party facts) stay one per submittal through a separate item read. A pure module `backend/submittal_revisions.py` owns the row key, which revisions exist, which one is current, and the per-revision took-part / group / dates / superseded rules; Python computes `is_current` and `view_group` once and the writer stores both. `submittal_rows.engine_data` overlays the revision's own values on the record. RFIs are not touched: every RFI path keeps today's store names (parent plan rule). The golden RFI test proves it (Task 8).

**Tech stack:** FastAPI, psycopg 3 / Postgres, pytest (`tests/fakes.py` InMemoryStore, `tests/test_store_contract.py`), React 19 + AG Grid + ExcelJS, vitest.

---

## Global Constraints

- **Migration 26 is new, expand-only, and never edits 22-25.** Migrations 22-23 ran on test DBs, so it is a new table plus new indexes only, with the 22/23 conventions (`SET LOCAL lock_timeout = '5s';` first line, no `REFERENCES`). `tests/test_migrations_lint.py` must pass. Update every migration-list assert in `tests/test_store_contract.py` in the same commit: **8** asserts of `[*range(1, 21), 22, 23, 24]` (lines 3949, 3977, 3990, 4009, 4033, 6343, 6596, 6814 today; grep count, not this list) and the `db.migrate(pool) == [20, 22, 23, 24]` assert (line 6632). After people-directory merged, they read `[..., 24, 25]` / `[20, 22, 23, 24, 25]`; this change appends `26`. Do **not** touch the `db.py` comment "21: reserved for the people directory" (people-directory rewrites that line).
- **The old per-submittal shape stays.** `submittal_derived.received_at / responded_at / nya_first_seen_at / view_group` keep being written with today's meaning (current revision; mark = any revision). They are used for crawl ordering, `find_items`, `item_health` and the setup-party undo bookkeeping of the item. **No view path reads them for listing, grouping, counts, decisions or involvement after Task 4** (pinned by a grep test whose allow-list is `find_items` and the health functions only). Nothing is dropped or renamed.
- **Old keys are orphaned, not migrated.** Submittals are not live anywhere. On local/test DBs, `view_decisions.rfi_id`, `internal_values.item_id` and `cell_locks.item_id` rows keyed by a bare submittal id stop matching any row and are never read again. They are not deleted (expand-only spirit). The runbook says so. Test DBs are wiped per run anyway.
- **Row key format:** `f"{submittal_id}~{revision}"`, with revision an int >= 0. Only `submittal_revisions.row_key` / `parse_row_key` build or read it, never ad-hoc string handling, and tests build keys with `row_key()`, never string literals. The sync refuses a source id containing `~` (run warning `bad_source_id`, item skipped; Task 3), so a key is never ambiguous. `parse_row_key` raises `ValueError` on a malformed key; every route maps it to **404** (`not_found`). Request fields that carry an item id widen from `max_length=64` to **96**: `app_internal.py:129` (`rfiId` body), `app_internal.py:590-591` (`GET .../internal-values?rfiId=` query), `app_live.py:87` and `:93` (`itemId`). Pure validation, no schema change.
- **Hot files** (`backend/pg_store.py`, `backend/store.py`, `backend/db.py`, `tests/fakes.py`, `tests/test_store_contract.py`; `backend/sync.py` is not touched) are edited by **Task 2a** (writes) and **Task 4** (reads + views, one agent, one commit), strictly in sequence, with Task 3 (no hot file) between them. No other task edits them. A task that finds it needs one stops and reports.
- **Every task commits on a green fast suite.** That is why the store work is split: Task 2a adds the table and the write paths while every read stays item-level; Task 4 switches the reads, `_decide`, `get_submittal_row`, the internal-cell joins and the view path together, and rewrites the existing submittal tests that used bare ids in the same commit.
- **RFI call sites unchanged.** For `kind == "rfi"`, no caller changes a store call. `tests/golden/rfi_routes.json` stays byte-identical after every task. `tests/test_rfi_golden.py` gets exactly one behaviour-neutral edit in Task 8 (`capture(clock, before=None)`, `git diff` limited to that signature and its one call of `before`), nothing else.
- **No ids in the UI.** A revision row reads "03 30 00-12 rev 2" (the number + "rev" + the source's revision number). Never the row key and never a UUID. Every place the UI names a row (number cell, review lists, decision bar, toasts, lock / save errors, find result, zip name, generic export) uses `numberLabel(row, ui)` (Task 7).
- **Loud failures.** A revision number the source omits becomes `0` with run warning `revision_missing`. A stored revision in `submittal_derived.revisions` above the list's revision makes that one current, with warning `revision_ahead`. A stored revision row the source withdrew (above `cur`, or missing from a **read** detail's `revisions`) is kept, never current, group 3, warning `revision_vanished:<n>`; a row below `cur` on an item whose detail is unread is a plain superseded row, never a warning (Definitions). Earlier revisions are missing until the detail read; a coverage notice says so ("N submittals not read in full yet: their earlier revisions are not listed"). Items with no revision row are counted (`revision_rows_missing`) and the sync repairs them (Task 3). Every export blank says why (Task 7). Nothing is dropped quietly.
- **Business days:** one pure helper, `backend/business_days.py` (moved from `dashboard_metrics.py`, re-exported there under the same names so the dashboard and its tests are unedited). No holidays in phase 1.
- **The due-days setting** is the app_config key `review_business_days:submittal` (int 1..90, default 21), read and written through `GET|PUT /api/projects/{pid}/settings/review-days?kind=submittal` in `backend/app_conditions.py` (beside `/settings/nya-parties`; Task 5). The `:submittal` suffix puts it in the submittal **context part** of `view_generation` (`kind_config_key`, `_SUB_GENERATION_SQL` `suffix`), so a change rebuilds submittal rows and never moves the RFI generation. The old `log_review_days` value for layout `inc3-submittals` is no longer read; the key stays.
- **Postgres test DB:** this build uses its own local `PG_TEST_DB=cadocmgr_test_subrev` (Task 0 creates it). Its Postgres runs never overlap with another branch's (the people build uses `cadocmgr_test_people`); never two suites at once.
- Per change, run the Postgres variants of the touched test files (local DB, no `-n`).
- Branch: `feat/submittal-revisions` from the latest integration branch **with migration 25 merged**. It merges only complete. Submittals are switched off, so this rides with the submittals release.
- Every frontend task uses the `impeccable` and `taste` skills.
- Review tier: feature. One Codex review and one Claude review in parallel on the complete branch. The full Postgres suite runs once in the background during the review.
- **Live-data proofs are blocked on the parent plan's Task 0 live probe** (needs the user's ACC login; not done as of 2026-12-06). No local database holds submittals yet. Steps that need real UCSF submittals are marked **[blocked on the live probe]**; CI-level proofs use a FakeSource fixture shaped like NYA's log (Task 8).

## Definitions (binding)

**Current revision.** `cur = max(item.revision or 0, max(revision numbers in submittal_derived.revisions, default 0))`. Only the source counts: stored revision rows **never** feed `cur`. Item revision None -> `revision_missing`; a `revisions` number above `item.revision` -> `revision_ahead`. Exactly one revision row per live item has `is_current = true`: the row `cur`. Computed once, in Python (`submittal_revisions.current_revision`), and written by the same statement that writes `view_group`. Readers read the stored `is_current`; nothing recomputes it.

**Which revision rows exist.** For each stored submittal, the row set is the union of:
1. its current revision `cur`;
2. every revision number in `submittal_derived.revisions` (known after the detail read);
3. every revision row already stored (rows are never deleted). A stored row is a **vanished** revision only when (a) its number is above `cur`, or (b) the item's detail has been read (`has_detail` and the stored `revisions` list is non-empty) and the number is missing from that list. A vanished row is kept, `is_current = false`, group 3, mark kept, warning `revision_vanished:<n>`. A stored row below `cur` on an item whose detail is unread (`revisions` empty or None) is a **plain superseded** row with **no warning**: an ordinary revision bump before the capped detail crawl reached the item (common on a project's first sync). The "not read in full yet" coverage notice already covers it.

Every row is **stored**, whether or not NYA took part. A view **lists** a row only when its own sticky mark `submittal_revisions.nya_first_seen_at` is set. This is today's rule (`_SUB_VIEW_WHERE` reads the mark), applied per revision. So the table shows the revisions NYA took part in, like the Excel log (Open question 1).

**Took part in revision r** (decision c). Party sources are the stored `submittal_derived.parties` (each with `revision`) plus `revisions[r].manager`:
- **ball**: a `ball` party matching NYA when `r == cur`. The source only reports the ball holder now, so it counts for the current revision only. The mark is sticky, so a past revision keeps the mark it got while it was current.
- **manager**: `revisions[r].manager` matches NYA; when revision r has no stored manager, the record's `manager` counts for `r == cur` only.
- **reviewer**: a reviewer party with `revision == r` matching NYA, under today's "started" rule (`submittal_rules._started`): the step started or the task moved on (Open question 2). A reviewer party with `revision` None counts for `cur` only.
- Watchers and subcontractors never count (as today).

Limitation, said in the runbook: on a project's first sync, a past revision where NYA held only the ball (no review task, not manager) cannot be seen in the stored data, so it gets no mark.

**The parties of revision r** (`submittal_revisions.parties_in(r, cur, parties, revisions_stored, record_data, nya)`, one function, the only source of both "took part" and the keys). It returns exactly the party dicts (stored shape `{role, kind, id, revision, ...}`) that make r "took part" under the rules above and match NYA: the `ball` parties if `r == cur`; the manager party of `revisions[r].manager` (built into the stored shape, `role: "manager"`, `revision: r`), or, when revision r has no stored manager and `r == cur`, the record's `manager` party; the reviewer parties with `revision == r` (or `revision` None when `r == cur`) that pass `submittal_rules._started`. `took_part_in(...) = bool(parties_in(...))`. **Revision r's new keys = `submittal_parties.seen_by_keys(parties_in(r, ...), ctx.account, ctx.setup, counts=lambda p: True)`**, tagged `account:` / `setup:` as today. Never `ctx.seen_by(parties)` over the item's whole `parties` list: that list lacks past revisions' managers (`parties_json` adds the record's manager at the current revision only, `sources/submittals.py:361-381`) and holds other revisions' parties, so undo of one revision would depend on unrelated revisions or never happen.

**Mark bookkeeping per revision row** (same as `store.plan_submittal_derivation` per item, store.py:597-598). Took part -> mark kept or set to `now`, `nya_seen_by` = stored keys union revision r's new keys (above). Setup undo (`unmark` = marked and not took part in r and the row's stored keys are non-empty and all removed setup keys; the row's own keys only, as `rederive_submittals` does per item at sync_submittals.py:381-382) -> mark NULL and `nya_seen_by` **replaced** by the new (possibly empty) keys. Otherwise -> unchanged. Python plans each row with `plan_submittal_derivation` (took part, new keys, `unmark`), but **the store keeps the safeguard** (convergence round 2): the revision upsert SQL sets the mark with `COALESCE(stored, excluded)` and `nya_seen_by` as the sorted union of stored and new keys (as `_SUB_MARK_SET` / `_SUB_SEEN_BY_UNION` do for `submittal_derived`, pg_store.py:610-627). A mark is cleared and the keys replaced **only** when the planned row carries `unmark = True` **and** `expected_seen_by` = the stored keys the plan was made from, and the stored `nya_seen_by` still equals them (compare-and-set in the `ON CONFLICT ... DO UPDATE` `CASE`). A stale or empty `stored_rows` snapshot therefore can never clear a mark or drop keys: without `unmark` the SQL only adds; with a stale `expected_seen_by` the CAS fails and the row keeps its mark and keys (the next rederive retries with fresh keys).

**Superseded.** `r < cur` (or vanished). A superseded row's neutral row state is `superseded` (new value in `submittal_rules.STATES`, word "Superseded", in the "Closed" state group, terminal). It is never "With NYA now".

**Group per revision.** Ignore-by-state applies to the row whose state it is (convergence round 2). `submittal_revisions.row_ignored(state, inaccessible, is_current) = inaccessible or state == "void" or (is_current and state in submittal_rules.IGNORED_STATES)`: a **void** or **inaccessible** item blanks every row (`None`); a **draft** item state (ACC may start a new revision in Draft until the manager sends it on) blanks the **current row only**. A superseded or vanished row gets `GROUP_CLOSED` (3) unless the item is void or inaccessible, so the revisions NYA reviewed (with their Accept/Reject, NYA values, Received / Responded) stay listed in "Closed" while the new round is in Draft. `awaiting_submission` is not ignored today: the current row gets its normal group and earlier rows are unaffected. The current row otherwise gets today's `view_group(state, with_nya_now(state, parties, cur, nya), inaccessible=...)`. So at most one row per submittal is in "With NYA now". Every reader that today asks "is the item ignored" asks "is this row ignored" for submittal table rows (`SubmittalRow.rev_ignored`, SQL `_SUB_IGNORED_REV`, Task 4).

**Received / Responded by NYA per revision.** `submittal_rules.received_responded(revisions, r, nya, manager_received=<revision r's receivedFromSubmitter when NYA is revision r's manager>)`. That is today's function with `current=r` (it already takes the revision). A row with no stored revisions (detail not read) uses the record (today's `_manager_received` path) for `r == cur` only.

**Days held per revision.** Calendar days (the log's `=I-F`, Open question 5) from Received to Responded. With no Responded: to today for the current row, and `None` for a superseded row (it can't still be held; the export says why, Task 7).

**NYA review due** (decision b; new derived field `nyaReviewDue`, type `date`, label "NYA review due (business days)", category `nya` next to `nyaDueDate`): `add_business_days(pt_date(received), N)`, or None without Received. It is computed in `engine_data` from the context's N, never stored, so a settings change re-evaluates rows through the generation and never rewrites a table. The existing `nyaDueDate` (ACC's task due date) is relabelled "NYA due (ACC)" (key unchanged).

**Overdue** (export only, as today): the row is not superseded, has no Responded, and today > due. A superseded row is never "OVERDUE".

**Per-revision engine data** (what filters, highlights, search and decision signatures read). `engine_data(row, names)` = today's dict, then these keys are overlaid from revision r:

| key | current row | superseded row |
|---|---|---|
| `revision` | r | r |
| `state` | item state | `superseded` |
| `response`, `receivedFromSubmitter`, `returnedAt` | revision r's value when the detail read stored it, else the record's | revision r's value, else None (never the current revision's) |
| `responseComment`, `sentToReviewAt` | the record's (the stored revision JSON has no such keys: `sources/submittals.py:275-281` stores `number`, `receivedFromSubmitter`, `returnedAt`, `response`, `manager`, `steps`) | None |
| `statusLabel` ("Source status", ACC's own status word of the open round) | the record's | None (the Status column says "Superseded"; ACC keeps no per-revision status word) |
| `respondedAt` ("Responded at", ACC's response time of the open round), `dueDate`, `managerDueDate`, `submitterDueDate` (ACC's due dates of the open round; ACC resets them per revision) | the record's | None (ACC keeps no per-revision value; never the current round's) |
| `reviewers` | r's tasks | r's tasks |
| `ballInCourt` | record | `[]` |
| `receivedByNyaAt`, `respondedByNyaAt`, `daysHeld`, `nyaDueDate`, `nyaReviewDue` | revision r's | revision r's |

Every key the overlay blanks on a superseded row (`responseComment`, `sentToReviewAt`, `statusLabel`, `respondedAt`, `dueDate`, `managerDueDate`, `submitterDueDate`, and `response` / `receivedFromSubmitter` / `returnedAt` when revision r has none) is listed in one constant `submittal_rows.SUPERSEDED_BLANK_KEYS`, and the built row carries `_blank: {key: "earlier revision: ACC keeps this only for the current review round"}` for each such key that is blank on that row (row meta, Task 4 Step 3), so the table tooltip, the log export and the generic export can say why (Task 7). Rule: a past row never carries the current round's per-round value.

`id` is **not** overlaid: `data["id"]` stays the record's submittal id (search, examples and highlights keep the record). Every place that keys on a **table row** uses `ITEM_ACCESS[kind].id(row)` (the row key), never `data["id"]` (Task 4). Every other key (title, description, spec, package, type, priority, manager, subcontractor, watchers, `requiredOnSiteDate`, `requiredApprovalDate`, `leadTimeDays`, `createdAt`, `publishedAt`, `updatedAt`) is the **record's current value** on every row: they describe the submittal, not a review round, and the source keeps no per-revision history of them (Open question 4). `isCurrentRevision` / `currentRevision` are **row meta** (Task 4 Step 2), not engine data and not catalog fields; filter on Status = "Superseded" instead.

**Decision signature per row.** `base.signature(engine_data(row)) + submittal_rules.signature_suffix(r)`. The suffix is the row's own revision, so it never changes for a row. A new revision is a **new row with no decision**. **Limit (stated, tested):** superseding changes the old row's `state` (-> `superseded`), `ballInCourt` (-> `[]`) and the revision fields above, so a decision whose view base filter reads `state`, `response`, `ballInCourt`, `returnedAt`, `reviewers` or the Received / Responded dates **goes stale** when its row is superseded. The seeded `sub-inc-N` bases read only title, description and spec title (`presets.submittal_increment_base_filter`), so their decisions stay fresh across a bump; a user-written base on those fields does not. A decision also goes stale when its other signature inputs change (the title gains an INC tag), as for RFIs. Accept/Reject is allowed on superseded rows (the log records them).

**Scope** stays per submittal: `submittals.in_scope`, from the record JSON, unchanged. All revision rows of an item share it (Open question 8). `item_scope_ids` keeps returning submittal ids.

**Counts** count revision rows: tab counts, `item_group_counts` and "All".

**Row order (default, table).** Within a bucket: numbered rows first, number in natural order descending (today's `_sub_order`), then the **submittal id** (only there to keep one submittal's rows together, e.g. two unnumbered submittals), then **revision descending**: `order = (numbered, numberSort, item.id, revision_no)`, a **positive** revision, because the group build sorts every non-RFI bucket with `placed.sort(key=lambda p: p.order, reverse=True)` (views.py:2662), so the whole tuple is descending: rev 1 above rev 0 (`test_row_order_revision_desc`: `B~1, B~0, A~1, A~0`). A negated revision would put rev 0 first. The **export** regroups each submittal's rows ascending (Task 7), as NYA's log does.

**`newState` per row (`ItemAccess.when`).** `created` = revision r's `receivedFromSubmitter` (r > 0), else the record `createdAt`. `joined` = the row's `nya_first_seen_at`. `first_seen` = the row's `first_seen_at` (always written from the same Python `now` as the mark, never `DEFAULT now()`). `updated` = `item.source_updated_at` for the current row, `None` for a superseded row, so history rows never flash "updated".

---

## File structure

| File | New/Mod | Task | Responsibility |
|---|---|---|---|
| `backend/business_days.py` | new | 1 | `business_days(start, end)`, `add_business_days(d, n)` (moved, pure, lru_cache kept). |
| `backend/dashboard_metrics.py` | mod | 1 | `from backend.business_days import business_days, add_business_days` (names unchanged). |
| `backend/submittal_revisions.py` | new | 1 | Pure: `row_key`, `parse_row_key`, `submittal_revision_label`, `current_revision`, `revision_numbers`, `parties_in`, `took_part_in`, `revision_seen_by`, `revision_group`, `revision_dates`, `RevisionDerivation`, `derive_revisions`, `REVIEW_DAYS_KEY`, `review_days(value)`. |
| `backend/submittal_rules.py` | mod | 1 | `superseded` state (STATES, STATE_WORDS, STATE_GROUPS "Closed", TERMINAL_STATES). |
| `backend/db.py` (hot) | mod | 2a | Migration 26 `_MIGRATION_SUBMITTAL_REVISIONS`; `DATA_TABLES += ("submittal_revisions",)`. |
| `backend/store.py` (hot) | mod | 2a, 4 | 2a: `SUBMITTAL_DATA_TABLES += ("submittal_revisions",)`, `SubmittalUpsert.revisions`, `SubmittalDerivation.revisions`, `set_submittal_detail(revision_rows=)`, `set_submittal_detail_error(revision_rows=)`, `submittal_revision_marks`, health key. 4: `SubmittalRow` revision fields (no defaults) + item-level constructor. |
| `backend/pg_store.py` (hot) | mod | 2a, 4 | 2a: revision writes in the same transactions. 4: revision join in the table-row reads, row version, decision lock by row key (`FOR UPDATE OF s, r`), bare-id refusal, `_LIVE_NOT_IGNORED` through `row_key`, `submittal_heads` / `submittal_numbers` by row key. |
| `tests/fakes.py` (hot) | mod | 2a, 4 | The same in InMemoryStore. |
| `tests/test_store_contract.py` (hot) | mod | 2a, 4 | Contract tests (below), migration lists, bare-id tests rewritten to row keys. |
| `backend/sync_submittals.py` | mod | 3 | `derive_revisions` beside `derive`; upsert / detail / void / error / rederive pass revision rows; repair of missing rows; `~` id refusal; warnings. |
| `backend/conditions/project.py` | mod | 3 | `apply_submittal_rules` keeps `revisionRows` (project.py:524). |
| `backend/submittal_rows.py` | mod | 4 | Revision overlay in `engine_data`; `build_row` takes revision/state/response/responseComment/ball from the overlay, `id` = row key, row meta; `days_held` / `nyaReviewDue`; `detail(focus=r)`. |
| `backend/submittal_fields.py` | mod | 4 | `nyaReviewDue` ("NYA review due (business days)", `date`, category `nya`); `nyaDueDate` relabelled "NYA due (ACC)"; `DEFAULT_SHOWN` adds `nyaReviewDue`. No boolean field. |
| `backend/views.py` | mod | 4 | `_SubmittalItem.id` = row key; `ItemAccess` id/order/when; `_place` / `_listed` / snapshot / fallback / current-view / listed-in-view / evaluate / involvement per revision; `find_items`; `item_detail(row_key|id)`; party facts and live items item-level; pending per item; context carries N and returns `meta.reviewBusinessDays`; coverage words. |
| `backend/app_conditions.py` | mod | 3, 4, 5 | 3: `_rederive_counts` keeps `revisionRows`. 4: Try it per revision (`_kind_rows`, `_try_kind`, examples). 5: `GET|PUT /settings/review-days?kind=submittal`. |
| `backend/app_submittals.py` | mod | 4 | Detail / attachments accept a row key or an id (malformed key -> 404); `focusRevision`, `currentRevision`, `revisionRows` in the detail. |
| `backend/app_internal.py` | mod | 4, 5, 6 | 4: `max_length=96` (body and query); `_item_number` returns the revision label. 5: `view_layouts` returns `reviewBusinessDays` for submittal layouts. 6: carry-forward. |
| `backend/app_live.py` | mod | 4 | `max_length=96` for `itemId`. |
| `backend/admin_portal.py` | mod | 4, 5 | Audit label for `review_business_days_set`; "Submittal 03 30 00-12 rev 2" in decision summaries (row key parsed; internal-value entries already carry the label). |
| `backend/log_layouts.py` | mod | 5 | `SUBMITTAL_LOG.review_days_default = None`; header `Due (+N business days)`. |
| `backend/log_reconcile.py` | mod | 8a | New submittal half (the RFI half unchanged): `read_log_pairs(path, sheet)` ((Submittal No., version) pairs, "(reopened)" folded), `reconcile_submittals(store, pid, pairs)`, `SUB_CLASSES`, `SUB_WORDS`. |
| `backend/snapshot_cli.py` | mod | 8a | **New** `reconcile-log --kind rfi|submittal` (default `rfi`, RFI output and exit codes byte-identical; `--sheet` default by kind: `RFIs` / `Submittals`). This command has no `--kind` today (snapshot_cli.py:1208-1266); `take --kind` stays in the parent plan's Task 14. |
| `tests/test_log_reconcile.py`, `tests/test_snapshot_cli.py`, `tests/fixtures/submittal_log_sample.py` | mod/new | 8a | Submittal reader, classes, exit codes; RFI byte-identical output. |
| `frontend/src/lib/itemKinds.js` | mod | 7 | `numberLabel(row, ui)`, `statusTint.superseded`, legend word, counts tooltip by kind. |
| `frontend/src/components/RFITable.jsx` | mod | 7 | Number cell via `numberLabel` (+ "Superseded by rev N" line); record cells muted on superseded rows; zip name. |
| `frontend/src/components/SubmittalDetailPanel.jsx`, `frontend/src/lib/submittalDetail.js` | mod | 7 | Focus + "This row" marker, current marker from `currentRevision`, revision switcher, earlier-revision ball text, carry-forward button. |
| `frontend/src/components/ReviewPanel.jsx`, `components/detail/ItemDetailShell.jsx`, `hooks/useView.js`, `lib/internalEditing.js`, `pages/MainPage.jsx`, `components/GroupSwitch.jsx` | mod | 7 | Every row name via `numberLabel`; `?submittal=&rev=` link; counts tooltip. |
| `frontend/src/lib/submittalLogExport.js`, `lib/exportWorkbook*` | mod | 7 | Due from the server's `nyaReviewDue`; header N from the rows' `meta.reviewBusinessDays`; ascending regroup; blanks explained; generic export number column = `numberLabel`. |
| `frontend/src/lib/internalColumnsPanel.js` | mod | 7 | Carry-forward words. |
| `frontend/src/components/setup/DocumentTypesSection.jsx`, `setup/LogLayoutsSection.jsx`, `lib/logLayouts.js`, `lib/setup.js` | mod | 5 | "NYA review time: [21] business days" under the NYA parties picker; the old submittal layout input replaced by a note. |
| `tests/test_rfi_golden.py` | mod | 8 | `capture(clock, before=None)` only. |
| `docs/runbooks/...submittals...md`, `CLAUDE.md`, `docs/TODO.md` | mod | 9 | Per-revision rows, setting, orphaned keys, limitation. |

---

## Task 0: Baseline and numbers

**Files:** none (read only), plus this plan's Hardening log.

- [ ] **Step 1: Branch.** Require an integration branch with people-directory (migration 25) **already merged**; if it is not merged yet, stop and report (this plan is "rework after the people build", docs/TODO.md). `git -C <repo> worktree add .claude/worktrees/sub-rev -b feat/submittal-revisions <that branch>`. Record its head in this plan's header.
- [ ] **Step 2: Migration number.** Run `grep -n "^    (2[0-9]," backend/db.py`. Expected: 25 is the last entry. This change takes **26**, and the asserts become `[*range(1, 21), 22, 23, 24, 25, 26]` (8 places, grep count) and `db.migrate(pool) == [20, 22, 23, 24, 25, 26]` (or whatever that line reads after the people merge, plus `26`). If anything already uses 26, stop and report (no "next free number" fallback).
- [ ] **Step 3: Test DB.** Create the local `cadocmgr_test_subrev` once, owned by `cadocmgr_app` like `cadocmgr_test`. Run the Postgres variants with `PG_TEST_DB=cadocmgr_test_subrev` (environment, no `-n`). Check that no other Postgres suite is running.
- [ ] **Step 4: Baseline green.** Run `poetry run pytest -n auto` (fast) and `poetry run pytest tests/test_rfi_golden.py tests/test_views_submittals.py tests/test_sync_submittals.py tests/test_store_contract.py -k "submittal or migration"` on the local DB (no `-n`). Record pass counts. Run `cd frontend && npm test && npm run lint`.
- [ ] **Step 5: Old-shape and join inventory.** Record in the Hardening log, each hit with the task that changes it (or "item-level on purpose"):
  - `grep -n "nya_first_seen_at\|view_group\|received_at\|responded_at" backend/views.py backend/app_submittals.py backend/app_conditions.py backend/app_internal.py backend/submittal_rows.py`. Known: `_ItemSnapshot._listed` / `view_rows` / `group_counts` (views.py:252-272), `_kind_group_rows` fallback (2287-2294), `_kind_current_view` (3195), `_kind_listed_in_view` (3220-3221), `item_detail` involvement (2974), `_kind_rows` / `_try_kind` (app_conditions.py:1514-1545). All -> Task 4; `find_items`, health -> item-level on purpose.
  - `grep -n "= v.item_id\|= v.rfi_id\|s.id = \|s.id=" backend/pg_store.py`. Known: `_LIVE_NOT_IGNORED` (pg_store.py:543-549, used by `_INTERNAL_CELLS_SQL` / `_INTERNAL_CHANGES_SQL`), the decision lock (3133), `get_submittal_row` (3005), item reads (2992, 3945, 4119). Each joined from a table-row id -> Task 4; each by submittal id -> unchanged.
  - `grep -n "data.get(\"id\")\|decisions.get(" backend/views.py`. Known: `_place` (2429), `_listed` (2535), `_kind_listed_in_view`. All -> Task 4 (row key via `ITEM_ACCESS`).
- [ ] **Step 6: Bare-id test inventory.** Grep the submittal tests for bare submittal ids used as **table-row** ids: decide calls, `row["id"] ==`, `item_versions` keys, `get_submittal_row`, `decide_view_atomic(kind="submittal")`, internal-value / lock / live calls. Files: `tests/test_store_contract.py` (~61), `tests/test_views_submittals.py` (~12, e.g. :190, :245, :364, :369), `tests/test_app_submittals.py` (:147, :161 and 2 more), `tests/test_app_internal.py` (~7), `tests/test_app_live.py` (~2), `tests/test_app_conditions_submittal.py`, plus the exact `STATES` / `TERMINAL_STATES` asserts in `tests/test_submittal_rules.py:20-27`. Record the list (file:line -> task) in the Hardening log. Rule: the task that changes the behaviour rewrites each test in the same commit, to keys built with `row_key()`. A test is rewritten or renamed, never deleted silently; each rewrite is named in the Hardening log.

**What can go wrong:** the people branch is not merged when this build is due. Then it waits; there is no "whoever merges second" path.

---

## Task 1: Pure rules (business days, revision rules, superseded state)

**Files:** create `backend/business_days.py`, `backend/submittal_revisions.py`, `tests/test_business_days.py`, `tests/test_submittal_revisions.py`. Modify `backend/dashboard_metrics.py` (import only), `backend/submittal_rules.py`, `tests/test_submittal_rules.py`.

- [ ] **Step 1: Failing tests, business days.**

```python
# tests/test_business_days.py
from datetime import date
from backend import business_days as bd, dashboard_metrics as dm

def test_add_business_days_skips_weekends():
    assert bd.add_business_days(date(2026, 12, 4), 1) == date(2026, 12, 7)   # Fri -> Mon
    assert bd.add_business_days(date(2026, 12, 5), 1) == date(2026, 12, 7)   # Sat -> Mon
    assert bd.add_business_days(date(2026, 12, 1), 21) == date(2026, 12, 30)
    assert bd.add_business_days(date(2026, 12, 1), 0) == date(2026, 12, 1)

def test_business_days_inverse():
    for start in (date(2026, 12, d) for d in range(1, 15)):
        for n in range(0, 30):
            end = bd.add_business_days(start, n)
            assert bd.business_days(start, end) == n or start.weekday() >= 5

def test_dashboard_names_unchanged():
    assert dm.business_days is bd.business_days and dm.add_business_days is bd.add_business_days
```

- [ ] **Step 2:** Move both functions verbatim into `backend/business_days.py` (keep `@lru_cache` on `business_days`). In `dashboard_metrics.py`, replace the definitions with `from backend.business_days import add_business_days, business_days  # noqa: F401 (re-exported)`. Run `poetry run pytest tests/test_business_days.py tests/test_dashboard*.py -n auto`. Expected: PASS, with the dashboard tests unedited.
- [ ] **Step 3: Failing tests, revision rules** (`tests/test_submittal_revisions.py`):
  - `test_row_key_round_trip`: `row_key("abc", 2) == "abc~2"`; `parse_row_key(row_key("abc", 3)) == ("abc", 3)`; `parse_row_key("abc") == ("abc", None)` (a bare id); `parse_row_key("abc~x")` and `parse_row_key("abc~")` -> ValueError.
  - `test_revision_label`: `submittal_revision_label("03 30 00-12", 2) == "03 30 00-12 rev 2"`; no number -> "No number rev 2".
  - `test_current_revision_from_source_only`: item rev 1, `revisions` [0,1,2] -> (2, `["revision_ahead"]`); item rev None, nothing stored -> (0, `["revision_missing"]`); item rev 2, stored **rows** {0,1,2,3} -> 2 (rows never count).
  - `test_revision_numbers_union`: cur 2, `revisions` [0,2] (detail read), stored rows {1} -> [0,1,2] with `revision_vanished:1`; stored row {3} above cur 2 -> [0,1,2,3] with `revision_vanished:3`.
  - `test_unread_detail_bump_no_vanished_warning`: cur 1, `revisions` empty and None (detail unread, `has_detail False`), stored rows {0} -> [0,1] with **no** warning; row 0 not current, group 3 (superseded). Stored row {2} above cur 1 with the detail unread -> still `revision_vanished:2`.
  - `test_vanished_row_above_current`: cur 2, stored row 3 marked -> row 3 `is_current False`, group 3, mark kept; row 2 `is_current True`. Exactly one `is_current` row in every case of this file (helper assert).
  - `test_took_part_per_revision`: NYA reviewer (started) in rev 0 only -> took part {0}, not {1}. NYA ball now with cur=1 -> {1} only. NYA manager on `revisions[1].manager` -> {1}. A record manager NYA with no per-revision manager -> {cur}. A not-started reviewer task -> none. A watcher -> none. A reviewer party with `revision` None -> {cur}.
  - `test_group_per_revision`: state `in_review`, NYA ball, cur=2 -> {0: 3, 1: 3, 2: 1}. Item void -> all None. Inaccessible -> all None. State `closed` -> all 3. State `draft`, cur=1 -> {0: 3, 1: None} (the draft blanks only the current row). State `awaiting_submission`, cur=1 -> row 0 group 3, row 1 its normal group. `row_ignored` table: void any row -> True; inaccessible any row -> True; draft current -> True, draft superseded -> False.
  - `test_dates_per_revision`: two revisions, each with an NYA task step start / response -> each row gets its own (received, responded). Rev 0 has no NYA task, NYA is rev 0's manager, `receivedFromSubmitter` set -> received = that time.
  - `test_mark_bookkeeping_per_revision`: took part -> `seen_by` = stored union new; unmark (all stored keys removed setup keys) -> mark None and `seen_by` = new keys only (not the union); neither -> unchanged. Uses `store.plan_submittal_derivation` per revision.
  - `test_parties_in_per_revision`: `parties_in` returns exactly r's parties: rev 0 manager via `revisions[0].manager` -> that manager party (`revision` 0), not the record's manager; cur's reviewer party with `revision` None -> in cur's list only; a rev 1 reviewer -> not in rev 0's list; ball -> cur's list only. `took_part_in == bool(parties_in)` over every case of `test_took_part_per_revision`.
  - `test_seen_by_keys_per_revision`: setup party S1 is rev 0's manager (`revisions[0].manager`) and not in the item's `parties` list; setup party S2 reviews rev 1 -> rev 0's keys == `["setup:<S1>"]`, rev 1's keys == `["setup:<S2>"]` (no union across revisions); an account party that is also setup -> both tags, as `seen_by_keys` does today.
  - `test_superseded_state_word`: `submittal_rules.STATE_WORDS["superseded"] == "Superseded"`, it is in group "Closed", in `TERMINAL_STATES`, not in `OPEN_STATES`, not ignored.
  - `test_derive_revisions_marked_rows_keep_dates`: a row already marked with no current party still gets its dates computed (as `derive(..., marked=True)` today).
  - `test_review_days_value`: `review_days(None) == 21`, `review_days(15) == 15`, `review_days(0)`, `review_days(91)`, `review_days("x")` -> 21 (the caller logs a warning).
- [ ] **Step 4: Implement** `backend/submittal_revisions.py`:

```python
SEP = "~"
REVIEW_DAYS_KEY = "review_business_days:submittal"
REVIEW_DAYS_DEFAULT = 21

def row_key(sid: str, revision: int) -> str: return f"{sid}{SEP}{int(revision)}"

def parse_row_key(key: str) -> tuple[str, int | None]:
    sid, sep, rev = str(key).rpartition(SEP)
    if not sep:
        return str(key), None
    if not sid or not rev.isdigit():
        raise ValueError("bad row key")
    return sid, int(rev)

@dataclass(frozen=True)
class RevisionDerivation:
    revision: int
    is_current: bool
    took_part: bool
    nya_first_seen_at: datetime | None   # planned value; the SQL COALESCEs it with the stored mark
    seen_by: list[str]                   # new keys; the SQL unions them with the stored keys
    unmark: bool                         # setup undo planned: clear mark, replace keys ...
    expected_seen_by: list[str] | None   # ... only if the stored keys still equal these (CAS)
    view_group: int | None
    received_at: datetime | None
    responded_at: datetime | None

def submittal_revision_label(number: str | None, revision: int) -> str: ...
def current_revision(item_revision, revisions_stored) -> tuple[int, list[str]]: ...
def revision_numbers(cur, revisions_stored, stored_rows, *, has_detail) -> tuple[list[int], list[str]]: ...
    # vanished (warning) only above cur, or missing from a read detail's non-empty `revisions`
def row_ignored(state, inaccessible, is_current) -> bool: ...
    # inaccessible or void -> every row; draft -> the current row only
def parties_in(r, cur, parties, revisions_stored, record_data, nya) -> list[dict]: ...
    # exactly the matching parties that make r "took part" (Definitions); stored party shape
def took_part_in(r, cur, parties, revisions_stored, record_data, nya) -> bool:
    return bool(parties_in(r, cur, parties, revisions_stored, record_data, nya))
def revision_seen_by(r_parties, account, setup) -> list[str]:
    return submittal_parties.seen_by_keys(r_parties, account, setup, lambda p: True)
def revision_group(r, cur, state, parties, nya, *, inaccessible) -> int | None: ...  # uses row_ignored per row
def revision_dates(r, revisions_stored, record_data, cur, nya) -> tuple[datetime | None, datetime | None]: ...
def derive_revisions(*, state, item_revision, parties, revisions_stored, record_data,
                     stored_rows: dict[int, dict], ctx, inaccessible, has_detail, now,
                     removed_setup_keys=frozenset()) -> tuple[list[RevisionDerivation], list[str]]: ...
def review_days(value) -> int: ...
```

  `derive_revisions` returns the rows and the run warnings. A row's dates are computed when it took part or is already marked (`stored_rows[r]["nya_first_seen_at"]`), as `derive` does today. The mark / `seen_by` come from `store.plan_submittal_derivation` per revision (the item-level helper, reused, not copied), fed with `revision_seen_by(parties_in(r, ...), ctx.account, ctx.setup)` as the new keys and the row's own stored keys (`stored_rows[r]["nya_seen_by"]`) for the undo check, never `ctx.seen_by(parties)`. `is_current` is true for `r == cur` only. `unmark` / `expected_seen_by` carry the undo plan to the store, which applies it only by compare-and-set (Definitions, Mark bookkeeping); a row with `unmark False` can only gain a mark or keys. `revision_numbers` gets `has_detail` (the item's detail read) from the caller; `revision_group` takes `row_ignored(...)` per row instead of an item-level `ignored`.
- [ ] **Step 5:** Add `superseded` to `submittal_rules` (STATES, STATE_WORDS, STATE_GROUPS "Closed" -> `("closed", "superseded")`, TERMINAL_STATES). `item_kinds.SPECS[SUBMITTAL].rules` takes them through. Update the exact `STATES` / `TERMINAL_STATES` asserts in `tests/test_submittal_rules.py:20-27` **in this commit** (named in the Hardening log). Check that `tests/test_item_kinds*.py` pass.
- [ ] **Step 6:** Run `poetry run pytest tests/test_business_days.py tests/test_submittal_revisions.py tests/test_submittal_rules.py tests/test_dashboard_metrics.py -n auto`, then the fast suite. Expected: PASS. Commit `feat(sub-rev): pure revision rules and shared business days`.

**What can go wrong:**
- A dashboard test patches `dashboard_metrics.business_days`, and the move breaks it. Mitigation: re-export the same function object (a test pins `is`). The lru_cache stays on the one function.
- Adding `superseded` to `TERMINAL_STATES` changes a condition-editor state list that a saved view's filter depends on. Mitigation: it is a new value, so existing filters keep matching what they matched. A view filtering `state in [closed]` does **not** list superseded rows. This is on purpose, and the condition editor shows the new choice.
- `superseded` appears nowhere yet in data (no writer until Task 3/4), so the fast suite stays green.

---

## Task 2a: Migration 26 and the store write paths (hot files, serial)

**Files (hot):** `backend/db.py`, `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`, `tests/test_store_contract.py`. Also `tests/test_migrations_lint.py` (run only). **Every read stays item-level in this task**: no `item_*` read, `get_submittal_row` or `_decide` changes, so all existing tests stay green.

- [ ] **Step 1: Migration** (`backend/db.py`, after the people-directory migration):

```python
# Migration 26: one row per submittal revision (docs/superpowers/plans/2026-12-06-submittals-per-revision.md).
# New table only (expand). The per-revision view inputs: the sticky NYA mark and its keys, the current
# flag, group, Received / Responded by NYA. row_key = id || '~' || revision is the table row's identity
# in view_decisions, internal_values, cell_locks and live events (all text, unchanged). Rows are never
# deleted. lock_timeout as migration 22. No REFERENCES (as 22/23).
_MIGRATION_SUBMITTAL_REVISIONS = """SET LOCAL lock_timeout = '5s';
CREATE TABLE submittal_revisions (
    project_id        text NOT NULL,
    id                text NOT NULL,
    revision          int  NOT NULL CHECK (revision >= 0),
    row_key           text GENERATED ALWAYS AS (id || '~' || revision::text) STORED,
    is_current        boolean NOT NULL DEFAULT false,
    received_at       timestamptz,
    responded_at      timestamptz,
    nya_first_seen_at timestamptz,
    nya_seen_by       jsonb,
    view_group        smallint,
    first_seen_at     timestamptz NOT NULL,
    PRIMARY KEY (project_id, id, revision)
);
CREATE UNIQUE INDEX submittal_revisions_key ON submittal_revisions (project_id, row_key);
CREATE INDEX submittal_revisions_group ON submittal_revisions (project_id, view_group)
    WHERE nya_first_seen_at IS NOT NULL;
"""
```

  No `nya_seen_source` / `nya_seen_account` / `nya_observed_at` (nothing would write or read them, and expand-only means they could never be dropped). `first_seen_at` has no default: every insert writes `%(now)s`. Append `(26, _MIGRATION_SUBMITTAL_REVISIONS)`; add `"submittal_revisions"` to `db.DATA_TABLES` and `store.SUBMITTAL_DATA_TABLES`. Grep every list holding `submittal_derived` across `backend/` and `scripts/` (project delete / unregister, `local_db_refresh` copy lists): each gets `submittal_revisions` next to it. Do not touch the "21: reserved" comment.
- [ ] **Step 2: Failing contract tests** (`tests/test_store_contract.py`, both stores, keys via `row_key()`; revision rows read through a test helper `_rev_rows(store, P, sid)` that calls `submittal_revision_marks` plus a raw read, since the table-row reads switch only in Task 4):
  - `test_migration_26_listed` (+ the 8 list asserts and the `db.migrate(pool)` assert updated).
  - `test_migration_26_shape`: the SQL starts with `SET LOCAL lock_timeout = '5s';`, has no `REFERENCES`, the lint is clean on it, the table is in `db.DATA_TABLES` and `store.SUBMITTAL_DATA_TABLES`, and `submittal_revisions` is in `_SUB_GENERATION_SQL` (PG) / the fake's generation rows.
  - `test_upsert_writes_current_revision_row`: upsert one item at rev 0 with NYA ball -> one row rev 0, `is_current`, marked, group 1, `first_seen_at == now`.
  - `test_new_revision_adds_row_keeps_old`: rev 0 marked; upsert rev 1 -> two rows; rev 0 `is_current False`, group 3, mark kept; rev 1 `is_current True`.
  - `test_detail_writes_past_revisions`: `set_submittal_detail` with revisions [0,1,2] and NYA review tasks in 0 and 2 -> rows 0,1,2 stored; 0 and 2 marked; 1 unmarked; `first_seen_at` of the new rows == the call's `now` (not "new" against a mark set in the same call).
  - `test_exactly_one_current_row`: after the upsert, after the detail write and after `apply_submittal_derivations`, every live item has exactly one `is_current` row.
  - `test_revision_mark_survives_stale_plan`: rev 0 marked with keys `["account:<u>"]`; then a write planned from an **empty** `stored_rows` (took part False, no mark, keys `[]`, `unmark False`) -> mark and keys unchanged; a write with `unmark True` and a stale `expected_seen_by` (`["setup:<S9>"]`, not the stored keys) -> mark and keys unchanged; a write with new keys `["setup:<S1>"]` from a stale snapshot -> keys = the union, mark unchanged. Only `unmark True` with `expected_seen_by` equal to the stored keys clears the mark and replaces the keys.
  - `test_revision_mark_sticky`: a rederive with no matching party keeps every revision mark; an undo whose removed setup keys cover a row's keys clears its mark **and** leaves `nya_seen_by` equal to the new keys (not the union); a second undo check on that row gives the right answer. Each row's stored keys are its own (`parties_in` keys, written through `SubmittalDerivation.revisions`): two rows of one item with different setup parties store different keys.
  - `test_void_and_inaccessible_regroup_revision_rows`: the void upsert and `set_submittal_detail_error(inaccessible=True)` set every revision row's group to None (marks kept).
  - `test_revision_writes_move_submittal_generation_only`: a revision-row write moves `view_generation(P,"submittal")` and leaves `view_generation(P)` (RFI) unchanged.
  - `test_unchanged_revision_rows_write_nothing`: the same upsert twice -> the second leaves the submittal generation unchanged (`IS DISTINCT FROM` guard over every written column, `is_current` included).
  - `test_health_counts_items_without_revision_rows`: a live, not ignored item with no revision row counts in `item_health(...)["revision_rows_missing"]`; after an upsert with revisions it is 0.
  - `test_review_days_setting_is_submittal_context`: `set_config(P, "review_business_days:submittal", 15)` moves `view_generation(P,"submittal")` and not `view_generation(P)`.
- [ ] **Step 3: Store dataclasses and protocol** (`backend/store.py`): `SubmittalUpsert` and `SubmittalDerivation` get `revisions: tuple[RevisionDerivation, ...] = ()`. An empty tuple writes no revision row (old callers keep working until Task 3). `set_submittal_detail(..., revision_rows=())` and `set_submittal_detail_error(..., revision_rows=())` likewise. New read `submittal_revision_marks(pid, ids) -> {id: {rev: {"nya_first_seen_at", "nya_seen_by", "is_current", "view_group"}}}` (one query per batch). New `SUBMITTAL_HEALTH_KEYS` entry `revision_rows_missing`.
- [ ] **Step 4: Postgres** (`backend/pg_store.py`):
  - `_SUB_GEN_ROWS += (("submittal_revisions", "project_id = %(p)s"),)`.
  - `_SUB_REV_UPSERT`: `INSERT INTO submittal_revisions (project_id, id, revision, is_current, received_at, responded_at, nya_first_seen_at, nya_seen_by, view_group, first_seen_at) SELECT ... FROM unnest(...)` with `first_seen_at = %(now)s`, never naming `row_key`. `ON CONFLICT (project_id, id, revision) DO UPDATE SET` `is_current`, `view_group`, `received_at`, `responded_at` to `excluded.*`; the mark and keys keep the **store safeguard** (Definitions, Mark bookkeeping): `nya_first_seen_at = CASE WHEN <undo> THEN NULL ELSE COALESCE(r.nya_first_seen_at, excluded.nya_first_seen_at) END`, `nya_seen_by = CASE WHEN <undo> THEN excluded.nya_seen_by ELSE <sorted union of stored and excluded keys> END`, with `<undo> = x.unmark AND r.nya_seen_by IS NOT DISTINCT FROM x.expected_seen_by` (two extra `unnest` arrays, `unmark boolean[]`, `expected jsonb[]`; the union as `_SUB_SEEN_BY_UNION` over `r`). `WHERE` = the `IS DISTINCT FROM` guard over the resulting values (as `_SUB_MARK_GUARD`), so a quiet rewrite writes nothing. The InMemoryStore applies the same rule. It runs **in the same transaction** as `upsert_submittals`, `apply_submittal_derivations`, `set_submittal_detail` and `set_submittal_detail_error`, for the items whose `revisions` / `revision_rows` is non-empty, batched per 500 items (one `unnest`).
  - `revision_rows_missing` in `_SUB_HEALTH_SQL`: live, not ignored items with no `submittal_revisions` row.
- [ ] **Step 5: InMemoryStore** (`tests/fakes.py`): a `submittal_revisions` dict `{(pid, id, rev): {...}}` with a per-row xmin-like counter that bumps only when a value differs, in the submittal generation. Same write semantics and health count.
- [ ] **Step 6:** Run `poetry run pytest tests/test_store_contract.py -n auto -k "submittal or migration or revision"`, then the same without `-n` on `cadocmgr_test_subrev`, then `poetry run pytest tests/test_migrations_lint.py tests/test_rfi_golden.py`, then the fast suite. Expected: PASS, golden unchanged. Commit `feat(sub-rev): migration 26 and revision row writes`.

**What can go wrong:**
- **A generated column** is not allowed in an `INSERT` column list. Mitigation: the writes never name `row_key`. The tests insert through the store.
- **`DATA_TABLES` misses the table**, so the project delete or `local_db_refresh` leaves rows behind. Mitigation: `test_migration_26_shape` and the grep in Step 1.
- **Python and SQL disagree on the mark, or a stale snapshot plans the write.** Mitigation: Python plans (`plan_submittal_derivation`, tested in Task 1) but the SQL only adds a mark / keys (COALESCE, union) and clears them only by compare-and-set on the stored keys; `test_revision_mark_survives_stale_plan` pins a stale or empty `stored_rows`.

---

## Task 3: Sync and re-derivation write revision rows

**Files:** `backend/sync_submittals.py`, `backend/conditions/project.py` (`apply_submittal_rules` counts), `backend/app_conditions.py` (`_rederive_counts` only), `tests/test_sync_submittals.py`, `tests/test_submittal_rederive_perf.py`, `tests/test_app_conditions_submittal.py` (counts). No hot file.

- [ ] **Step 1: Failing tests** (`tests/test_sync_submittals.py`, FakeSource; rows checked through `submittal_revision_marks`):
  - `test_list_sync_creates_current_row`: a full sync of 3 items -> 3 revision rows, at each item's revision, each `is_current`.
  - `test_revision_bump_new_row_old_row_closed`: run 1 at rev 0 with NYA reviewing; run 2 at rev 1 with NYA ball -> rev 0 group 3, mark kept, dates kept; rev 1 group 1 and marked.
  - `test_detail_read_adds_past_revisions`: the list says rev 2; the detail returns revisions 0..2 with NYA tasks in 0 and 2 -> rows 0, 1, 2; marks on 0 and 2; row 1 stored, unmarked.
  - `test_revision_missing_warns`: the source item has no revision -> row 0 and run warning `revision_missing` (counted, status `warning`).
  - `test_revision_ahead_warns`: `revisions` include 3 while the list says 2 -> cur = 3 and warning `revision_ahead`.
  - `test_vanished_revision_keeps_row_and_warns`: a stored row 3 while the source now says cur 2 and `revisions` [0,1,2] -> row 3 kept, `is_current False`, group 3, warning `revision_vanished:3`; row 2 current.
  - `test_unread_detail_bump_no_vanished_warning`: run 1 lists rev 0 (NYA reviewing, row 0 marked); run 2 is an incremental list-only sync at rev 1 with the detail **unread** -> row 0 superseded (`is_current False`, group 3, mark kept), row 1 current, and the run warnings contain **no** `revision_vanished` (status `ok` when nothing else warns).
  - `test_draft_new_revision_keeps_earlier_rows`: rev 0 marked; the source bumps to rev 1 in state `draft` -> row 0 stays group 3 with its mark and dates; row 1 group None. (The listing with decision and values is pinned in Task 4, `test_draft_bump_keeps_closed_row`.)
  - `test_void_writes_revision_groups`: `_upsert_void` (sync_submittals.py:902) passes `derive_revisions(...)` output; every revision row's group becomes None.
  - `test_inaccessible_writes_revision_groups`: the detail 403 path (`set_submittal_detail_error(inaccessible=True)`) passes revision rows with group None.
  - `test_missing_revision_rows_repaired`: an item stored with no revision row (written as before this change) and an unchanged `involvement_hash` -> the next incremental sync's `nya_parties` step sees `revision_rows_missing > 0`, runs the rederive and creates the rows; then `revision_rows_missing == 0`.
  - `test_source_id_with_tilde_refused`: a source item id `"a~1"` -> skipped, run warning `bad_source_id` (counted), nothing stored for it.
  - `test_rederive_writes_revision_rows`: the NYA-parties save (`rederive_submittals`) marks revision rows from stored tasks at once (Review Focus 11 of the parent, per revision).
  - `test_setup_undo_per_revision`: remove a setup party -> only revision rows whose `nya_seen_by` keys are all that party's lose their mark, and their keys are replaced. Plus: (1) rev 0 marked **only** because setup party S1 is `revisions[0].manager` (S1 not in the item's `parties` list) -> its stored keys are `["setup:<S1>"]`, and removing S1 clears rev 0's mark; (2) S2 is a setup reviewer of rev 1 only: removing S2 clears rev 1 (keys all S2's) and leaves rev 0 marked; removing S1 leaves rev 1 marked (another revision's setup party neither blocks nor triggers the undo).
  - `test_dry_run_counts_revision_rows`: `dry_run` returns `{"marked", "unmarked", "regrouped", "rescoped", "unchanged", "items", "revisionRows"}`; `apply_submittal_rules` (project.py:524) and `app_conditions._rederive_counts` pass `revisionRows` through (test in `tests/test_app_conditions_submittal.py`).
- [ ] **Step 2: Implement.** In `SyncRun._upsert_row`, `_upsert_void`, `_write` (the detail crawl), the detail error path and `rederive_submittals`, call `submittal_revisions.derive_revisions(...)` beside today's `derive(...)`. Pass the result in `SubmittalUpsert.revisions` / `SubmittalDerivation.revisions` / `set_submittal_detail(revision_rows=...)` / `set_submittal_detail_error(revision_rows=...)`. The run's `warn()` gets each returned warning. The stored rows (`stored_rows`) come from one `submittal_revision_marks` read per batch; they only plan, they never decide a clear (the store's compare-and-set does, Task 2a), so a stale batch read cannot lose a mark. `has_detail` for `revision_numbers` comes from the item's crawl row (detail read and current), which the sync already reads. Each revision row's new keys are `revision_seen_by(parties_in(r, ...))` and its undo check uses that row's own stored keys (Definitions); `rederive_submittals` keeps its item-level `unmark` (sync_submittals.py:381-382) for `submittal_derived` only. Refuse source ids containing `~` before any write. In the sync's `nya_parties` step, re-derive when the involvement hash differs **or** `item_health(...)["revision_rows_missing"] > 0`.
- [ ] **Step 3: Item-level values unchanged.** `derive(...)` still writes `submittal_derived` as today, so its mark = any revision took part (or today's rule). Pin it: `test_item_mark_is_any_revision` (an item whose only NYA part is in rev 0 keeps `submittal_derived.nya_first_seen_at` set).
- [ ] **Step 4: Performance.** In `tests/test_submittal_rederive_perf.py`, scale the fixture to the log's shape (3,000 items, about 1.6 revisions each, ~4,900 rows). The budget stays the existing one. Mark it `timing` like today and run it alone with `-m timing`.
- [ ] **Step 5:** Run `poetry run pytest tests/test_sync_submittals.py tests/test_app_conditions_submittal.py -n auto`, then the PG variant of `tests/test_sync_submittals.py` (no `-n`), then the fast suite. Expected: PASS. Commit `feat(sub-rev): sync writes revision rows`.
- [ ] **Step 6: Local DB check [blocked on the live probe].** Once `cadocmgr_dev` holds UCSF submittals: Sync now on local UCSF (or one full sync). Expected: `item_health` `revision_rows_missing == 0`, revision rows > items. No CLI is added; the sync's repair path does it.

**What can go wrong:**
- A list-only incremental sync (no detail read) runs for a long time and earlier revisions stay missing. That is expected and loud: the coverage notice (Task 4) counts items whose detail is unread.
- A **reopened revision** (the log's "1 (reopened)") reuses the revision number. One row covers both review cycles. Its dates come from the earliest NYA step in that revision (Received) and the first NYA answer at/after it (Responded). The second cycle's dates show in the panel only (Open question 9).
- **Ball mark on the first sync** of past revisions is unknowable (Definitions). The runbook states the limitation.
- The rederive multiplies writes. The `IS DISTINCT FROM` guard keeps a quiet re-derive write-free; a test pins the generation unchanged.

---

## Task 4: Table-row reads and the view path per revision (hot files + views, one agent, one commit)

**Files:** hot `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`, `tests/test_store_contract.py`; plus `backend/submittal_rows.py`, `backend/submittal_fields.py`, `backend/views.py`, `backend/app_submittals.py`, `backend/app_conditions.py` (Try it), `backend/app_internal.py` (lengths, `_item_number`), `backend/app_live.py` (lengths), `backend/admin_portal.py` (decision summaries); tests `tests/test_submittal_rows.py`, `tests/test_submittal_fields*.py`, `tests/test_views_submittals.py`, `tests/test_app_submittals.py`, `tests/test_app_conditions_submittal.py`, `tests/test_app_internal.py`, `tests/test_app_live.py`, `tests/test_admin_portal.py`, and every bare-id test from Task 0 Step 6 that this task breaks (rewritten to `row_key()` in this commit).

- [ ] **Step 1: Failing tests.**
  - Store contract (both stores):
    - `test_revision_counts_and_view_rows`: `item_group_counts` counts rows; `item_view_rows(P,"submittal",3)` returns superseded + closed rows, each a `SubmittalRow` with `row_key`, `revision_no`, `is_current` read from the stored column.
    - `test_view_rows_per_project`: two projects with submittals -> `item_view_rows` / `item_group_counts` of P never include Q's rows.
    - `test_item_versions_by_row_key` and `test_row_version_moves_per_table`: the version changes when the item row, the derived row or the revision row changes alone.
    - `test_decide_by_row_key`: `decide_view_atomic(P, v, row_key("s1", 0), ...)` locks the item and the revision row (`FOR UPDATE OF s, r`), `evaluate` gets the revision row (`row.revision_no == 0`); an unknown row key -> `evaluate(None)`; PG variant: two decisions on two revision rows of one item at once both succeed; a regroup of the revision row concurrent with a decision serializes.
    - `test_decide_bare_id_refused`: `decide_view_atomic(..., kind="submittal", item_id="s1")` raises `Conflict` (`not_in_view`) and writes no `view_decisions` row (also for a clear: decision None, signature None).
    - `test_internal_changes_excludes_ignored_revision_row`: a value on `row_key("s1", 0)`, then the item turns void -> `internal_cells` and `internal_changes_since` (catch-up and live) omit it; a live item's row-key cells are returned.
    - `test_heads_and_numbers_by_row_key`: `submittal_heads(P, [row_key("s1", 2)]) == {row_key("s1", 2): ("03 30 00-12", "Steel")}`; a bare id still works.
    - `test_item_scope_ids_are_submittal_ids`: two revisions of one in-scope item -> one id, the submittal id.
    - `test_new_revision_rows_not_new`: past-revision rows added by a detail read have `rev_first_seen_at == rev_nya_first_seen_at` (same `now`), so `newState` is not "new" for them on either store.
  - `test_submittal_rows.py`:
    - `::test_engine_data_overlays_revision`: a superseded rev 0 row (record: Source status "In review", `respondedAt`, `dueDate`, `managerDueDate`, `submitterDueDate` all set) has `state == "superseded"`, `ballInCourt == []`, `response` from `revisions[0]`, `responseComment is None`, `sentToReviewAt is None`, `statusLabel is None`, `respondedAt is None`, `dueDate is None`, `managerDueDate is None`, `submitterDueDate is None`, `reviewers` = rev 0 tasks, `title`, `requiredOnSiteDate`, `requiredApprovalDate`, `leadTimeDays` = the record's, `data["id"]` = the submittal id. A filter "Source status is In review" and one on "Responded at is set" do not match the superseded row and do match the current row.
    - `::test_engine_data_current_row_unchanged`: the current row's dict equals today's `engine_data` plus `nyaReviewDue` (frozen dict from today's code).
    - `::test_nya_review_due_business_days`: received 2026-12-01T17:00Z (PT 12-01) with N=21 -> "2026-12-30"; N=5 -> "2026-12-08"; no received -> None.
    - `::test_days_held_superseded_none`: superseded, no responded -> None; current, no responded -> today - received.
    - `::test_build_row_superseded`: on a superseded row `row["id"] == row_key("s1", 0)`, `row["submittalId"] == "s1"`, `row["revision"] == 0`, `row["revisionLabel"] == "03 30 00-12 rev 0"`, `row["state"] == "Superseded"`, `row["response"]` = revision 0's word, `row["ballInCourt"] == []`, `row["isCurrentRevision"] is False`, `row["currentRevision"] == 2`, `row["statusLabel"] is None`, `row["respondedAt"] is None`, `row["_blank"]` names exactly the blanked keys of `SUPERSEDED_BLANK_KEYS` that are blank on this row (each with the "earlier revision ..." reason) and the current row has no `_blank`; the meta keys (`revision`, `submittalId`, `revisionLabel`, `isCurrentRevision`, `currentRevision`, `_blank`) are present with `fields=None` **and** with `fields=["title"]`; no key holds a UUID except `id` / `submittalId`.
  - `test_submittal_fields*.py`: `nyaReviewDue` is `date`, category `nya`, label "NYA review due (business days)"; `nyaDueDate` label "NYA due (ACC)"; no boolean field exists (module loads).
  - `test_views_submittals.py`:
    - **Rewrite** `test_revision_bump_makes_decision_stale` as `test_revision_bump_adds_row_and_keeps_decision`: an Accept on `row_key("s1", 1)` in a `sub-inc-N` view (title-only base); sync to rev 2 -> rev 1 row stays accepted, fresh, now in group 3; rev 2 row is new, in review, no decision.
    - `::test_supersede_stales_state_based_decision`: a view whose base filter reads `state`; Accept on the rev 1 row; sync to rev 2 -> the rev 1 decision is stale (the Definitions' stated limit).
    - `::test_decision_applied_in_group_build`: Reject `row_key("s1", 0)` through the route, then read group "closed" through the route: the row is in `rejected`; read again (memo hit): still `rejected`. No direct store read.
    - `::test_rows_per_revision_listed_and_counted`: an item with revs 0..2 and NYA in 0 and 2 -> "all" lists 2 rows, counts {1:1, 3:1}; rev 0 is never in "With NYA now".
    - `::test_snapshot_listing_per_revision`: the normal snapshot path (`_ItemSnapshot`) and the stale-scope fallback (`_kind_group_rows` while the scope is updating) list the same rows, by the revision mark and group: an item with marked revs 0 and 2 -> two rows in both paths (rev 0 in "Closed", rev 2 in its group), never one per submittal, no AttributeError; with and without `gen`.
    - `::test_row_order_revision_desc`: two numbered submittals x 2 revisions -> `B~1, B~0, A~1, A~0`; two unnumbered submittals x 2 revisions -> each submittal's rows adjacent.
    - `::test_decide_superseded_row`: Accept round-trips on a past row (route response and a re-read of the group).
    - `::test_listed_in_view_by_row_key`: listed for the row key; a bare id is not listed.
    - `::test_find_returns_newest_listed_row`: NYA in revs 0 and 1 of 3 (cur 2 unmarked) -> hit `id == row_key(sid, 1)`, `revisionLabel` "... rev 1", its group; NYA in rev 0 only, cur 1 -> hit = rev 0 row; nothing marked -> the current row with `group: None`.
    - `::test_detail_focus_revision`: `item_detail(row_key(sid, 0))` -> `focusRevision == 0`, `currentRevision == 2`, `revisions` = all three, files present (derived read by the parsed id), `revisionRows == [{id, revision, listed}, ...]`, involvement from the revision mark; `item_detail(sid)` -> focus = current; a malformed key -> not found.
    - `::test_party_facts_and_live_items_item_level`: party facts and the live value lists count each submittal once (facts of a two-revision item appear once in `SubmittalNames`); the item with no revision row is covered through the `revision_rows_missing > 0` branch (its facts present), and with `revision_rows_missing == 0` and a `gen` a counting store wrapper shows **no** `item_rows_live` call from `_live_facts`.
    - `::test_draft_bump_keeps_closed_row`: rev 0 marked, Accepted and with an NYA internal value; bump to rev 1 in state `draft` -> group "closed" lists rev 0 with its decision (`included`) and value; "all" counts it; rev 1 in no group; `internal_cells` still returns rev 0's cell.
    - `::test_pending_counts_items`: an unread item with 2 revision rows counts 1 pending.
    - `::test_review_days_change_rebuilds_submittal_only`: set N=10 -> the next submittal group has new `nyaReviewDue` and `_GroupResult.evaluated > 0`; the RFI group result is the cached object (identity), `evaluated == 0`; the rows response `meta.reviewBusinessDays == 10`.
    - `::test_no_view_path_reads_item_mark` (grep test): `backend/views.py` and `backend/app_conditions.py` have no `item.nya_first_seen_at`, `item.view_group`, `r.item.view_group`, `r.item.nya_first_seen_at`, `s.view_group` outside the allow-listed `find_items` and health functions (regex over the source, allow-list named); and inside `_kind_group_rows`, `_ItemSnapshot`, `_place`, `_listed`, `_kind_current_view` and `_kind_listed_in_view` there is no call of `_live_items(` (the item-level helper); the `_kind_group_rows` fallback calls `_live_rows(` (checked sites named in the test).
    - `::test_unread_detail_notice_words`: the coverage notice says that earlier revisions are not listed.
  - `test_app_conditions_submittal.py::test_try_kind_counts_revision_rows`: `scope` counts submittals (unchanged by a second revision); `filter` / `base` count revision rows by the revision mark; examples carry the row key and `revisionLabel`, no duplicate keys.
  - `test_app_submittals.py::test_detail_route_accepts_row_key`, `::test_attachments_route_accepts_row_key` (files of the item; the focus revision's files flagged `thisRevision`), `::test_malformed_row_key_404`.
  - `test_app_internal.py::test_item_id_max_96`: a 90-char row key passes the PUT body and the `GET .../internal-values?rfiId=` query; 97 -> 422. `test_app_live.py` the same for `itemId`.
  - `test_app_internal.py::test_internal_value_audit_names_revision`: the stored audit detail of a value write on a revision row carries "03 30 00-12 rev 2".
- [ ] **Step 2: Store reads** (hot):
  - `SubmittalRow` (`store.py`) gains `row_key: str`, `revision_no: int`, `is_current: bool`, `rev_nya_first_seen_at`, `rev_view_group`, `rev_first_seen_at`, `received_at` / `responded_at` = the revision row's. **No defaults** on the revision fields. Item-level reads use a separate constructor `SubmittalRow.item_level(...)` (or a separate `SubmittalItemRow`) that the table-row path never receives. `views._SubmittalItem.id` raises on an empty key.
  - PG: `_SUB_FROM_REV = _SUB_FROM + " JOIN submittal_revisions r ON r.project_id = s.project_id AND r.id = s.id"`; `_SUB_ROW_VERSION_REV = "s.xmin::text || ':' || COALESCE(d.xmin::text,'0') || ':' || r.xmin::text"`; `_SUB_ROW_COLS_REV = _SUB_ROW_COLS + ", r.row_key, r.revision, r.is_current, r.received_at, r.responded_at, r.nya_first_seen_at, r.view_group, r.first_seen_at"`; `_SUB_VIEW_WHERE_REV = _SUB_VIEW_WHERE.replace("d.nya_first_seen_at", "r.nya_first_seen_at").replace("d.view_group", "r.view_group")` (keeps `s.project_id = %(pid)s`; an assert in the module checks both replacements happened).
  - `item_versions` / `item_rows_versioned` (ids = row keys; a bare id matches nothing) / `item_view_rows` / `item_group_counts` use the `_REV` fragments for `kind == "submittal"`. `item_scope_ids` stays item-level (submittal ids; `snapshot_cli` MemoStore is its only consumer). A new `item_rows_live(pid, kind)` (item-level, LEFT JOIN-free, one row per live item) serves Try it's scope, party facts and the live value lists. RFI branches untouched.
  - `get_submittal_row(pid, key)`: parse; with a revision -> that row; a bare id -> the current revision row (`r.is_current`), else the item-level row.
  - `_decide` (non-RFI): `parse_row_key(item_id)`; no revision -> raise `Conflict("not_in_view")` before any SQL; else `SELECT ... FROM {_SUB_FROM_REV} WHERE s.project_id=%s AND s.id=%s AND r.revision=%s FOR UPDATE OF s, r`.
  - `_LIVE_NOT_IGNORED` (pg_store.py:543-549), submittal half: `... FROM submittal_revisions sr JOIN submittals s ON s.project_id = sr.project_id AND s.id = sr.id LEFT JOIN submittal_derived d ON ... WHERE sr.project_id = v.project_id AND sr.row_key = v.item_id AND {_SUB_IGNORED_REV}` (alias `r` -> `sr` in the fragment; a draft item hides only its current row's cells). Same in `fakes.py`. Every other join from Task 0 Step 5 handled as recorded there.
  - `submittal_heads` / `submittal_numbers`: parse the keys, read by id, return keyed by the given key.
- [ ] **Step 3: `submittal_rows`.** Add `_revision(row)` (the stored revision dict of `row.revision_no`). `engine_data` overlays per the Definitions table (dict updates, never deep copies; `data["id"]` untouched). `days_held` takes `superseded`. `nya_review_due(received, n)` uses `business_days.add_business_days` and `conditions.fields.pt_date`. `SubmittalNames` gets `review_days: int = 21` (a context value, in `names_key`, so the memo context changes with it). `build_row` sets `out["id"] = row.row_key` and takes `revision`, `state` (via `state_word`), `response`, `responseComment` and `ballInCourt` from the overlaid data, not from `item` / `rec` (submittal_rows.py:384-412). `ROW_META` adds `revision`, `submittalId`, `revisionLabel`, `isCurrentRevision`, `currentRevision`, `_blank`. `SUPERSEDED_BLANK_KEYS = ("responseComment", "sentToReviewAt", "statusLabel", "respondedAt", "dueDate", "managerDueDate", "submitterDueDate", "response", "receivedFromSubmitter", "returnedAt")`; on a superseded row `build_row` sets `_blank[key] = "earlier revision: ACC keeps this only for the current review round"` for each of them that the overlay left blank (only on superseded rows; the current row carries no `_blank`). `_reviewers` reads revision `row.revision_no`. `detail(row, ctx, files, focus=row.revision_no)` adds `focusRevision`, `currentRevision`, `revisionRows` and marks files of that revision `thisRevision: True`.
- [ ] **Step 4: `submittal_fields`.** Add `_f("nyaReviewDue", "NYA review due (business days)", "date", "nya")` next to `nyaDueDate`, relabel `nyaDueDate` "NYA due (ACC)" (key unchanged). Add `nyaReviewDue` to `DEFAULT_SHOWN` after `respondedByNyaAt`. **No `isCurrentRevision` field** (`FIELD_TYPES` has no boolean and the condition editor has no boolean kind). Existing saved views are not rewritten. Update the `fieldNames` / column-panel words in the frontend in Task 7.
- [ ] **Step 5: `views.py`** (each call site named; the grep test is the backstop, not the plan):
  - `_SubmittalItem.id` -> `row.row_key`; `.revision` -> `row.revision_no`; `.marked` -> `row.rev_nya_first_seen_at is not None`.
  - `ITEM_ACCESS[SUBMITTAL]`: `id` = row key; `order = (numbered, numberSort, item.id, revision_no)` (positive revision: the bucket sort is `reverse=True`, views.py:2662; Definitions); `when` per Definitions.
  - `_place` (views.py:2429) and `_listed` (2535): `rid = ITEM_ACCESS[self.kind].id(rfi) if self.kind != RFI else data.get("id")`; the decision lookup uses `rid` (same id as the memo key at 2630).
  - `_ItemSnapshot._listed`, `view_rows`, `group_counts` (252-272): `r.rev_nya_first_seen_at`, `r.rev_view_group`.
  - **Two live-row helpers, split** (today one `_live_items(gen)`, views.py:2091-2098, serves both):
    - new `_live_rows(gen)`: the **revision** rows (one `SubmittalRow` per revision, with `rev_*` fields): with `gen`, the row snapshot at `gen`'s rows part (`snap.rows[rid] for rid in snap.order`, per revision after Step 2); without, `_rows_versioned(self.store, pid, kind, None)` (revision rows). Used by the `_kind_group_rows` stale-scope fallback (views.py:2287-2294), which becomes `for r in self._live_rows(gen):` and filters by `r.rev_nya_first_seen_at` / `r.rev_view_group` (item-level `item.ignored`, `in_scope(item)`, `item.deleted_at` as today).
    - `_live_items(gen)` becomes **item-level**: `item_rows_live(pid, kind)` (one row per live submittal, including items with no revision row), memoised per `gen` rows part. Used by `live_data` (value lists, views.py:2006) and the no-`gen` branch of `_live_facts`.
    - `_live_facts(gen)` **with `gen` stays incremental on the snapshot only** (convergence round 2): `PARTY_FACTS.facts(...)` over the revision-row snapshot, as today (views.py:2100-2107), so a rebuild after a sync re-walks only changed rows and never reads all live submittals. No dedupe: `SubmittalNames.from_facts(facts=frozenset().union(*self._live_facts(gen)))` (views.py:2128) already unions, so a submittal's facts repeated on its revision rows cost nothing. `item_rows_live` is read for facts only when there is no `gen`, or when the cached `item_health(...)["revision_rows_missing"] > 0` (then the facts of the live items missing from the snapshot are added). Items with no revision row are reported by the `revision_rows_missing` notice and fixed by the sync repair (Task 3).
    - No other caller of `_live_items` may read `rev_*` fields (`item_level` rows have none); the grep test pins the fallback's helper.
  - Decision `evaluate` (3103 region): `listed = item.deleted_at is None and row.rev_nya_first_seen_at is not None and not row.rev_ignored and ...`; suffix = `signature_suffix(row.revision_no)`.
  - **Per-row ignore** (Definitions, Group per revision): `SubmittalRow.rev_ignored = submittal_revisions.row_ignored(state, inaccessible, is_current)` on table rows; every submittal listing / detail / decision site that reads `.ignored` today (views.py:222, 256, 2290, 2323, 2966, 3109, 3195, 3221) reads `rev_ignored` for submittal table rows. In SQL, `_SUB_IGNORED_REV = "(s.state = 'void' OR d.inaccessible_at IS NOT NULL OR (r.is_current AND s.state IN (<IGNORED_STATES>)))"` replaces `_SUB_IGNORED` in `_SUB_VIEW_WHERE_REV` (the module assert checks the replacement) and in the submittal half of `_LIVE_NOT_IGNORED`; `revision_rows_missing` and the other health counts stay item-level. The grep test adds `item.ignored` / `r.ignored` to the banned reads inside the named listing sites.
  - `_kind_current_view` (3195), `_kind_listed_in_view` (3220-3221): `get_submittal_row(pid, key)` with a row key, revision mark / group; a bare id -> not listed; the `{item_id: d}` lookup by row key.
  - `item_detail(item_id)`: `parse_row_key` (ValueError -> not found); the row for the key (or current); `get_submittal_derived(pid, sid)` with the **parsed** id (2971); involvement `since = row.rev_nya_first_seen_at` (2974); the detail with the focus.
  - `find_items`: per hit, the newest revision row with `rev_nya_first_seen_at` set, else the current row with `group: None`; `revisionLabel`; at most `FIND_LIMIT` extra reads.
  - Group build `pending` (2626): count distinct `row.item.id` with `not has_detail`.
  - `_kind_conditions_ctx`: read `REVIEW_DAYS_KEY` (`store.get_config`, `review_days(value)`, out of range -> 21 with a logged warning) into `SubmittalNames.review_days`; the group response carries `meta.reviewBusinessDays`.
  - Coverage notice: reword `detail_unread` for submittals; add `revision_rows_missing` as a notice.
- [ ] **Step 6: `app_conditions.py` Try it** (`_kind_rows`, `_try_kind`, 1514-1545): `scope` over `item_rows_live` (one row per submittal, current-row data); `filter` / `base` over the revision rows with `rev_nya_first_seen_at`, evaluated on `engine_data(row)` (overlay included); `_kind_example` emits `{id: row_key, number, revisionLabel}`.
- [ ] **Step 7: Routes and audit.** `app_submittals.py`: `{item_id}` is a row key or a bare id (`parse_row_key`, ValueError -> 404); the attachments routes use the submittal id; zip/file download audit detail `{"submittal": number, "revision": r}`. `app_internal.py`: `max_length=96` at :129 and :590-591; `_item_number` (207-215) returns `submittal_revision_label(number, row.revision_no)` for a row key, so stored audit entries carry the label. `app_live.py`: `max_length=96` at :87, :93. `admin_portal.py`: decision summaries parse the row key and show the label.
- [ ] **Step 8:** Rewrite the bare-id tests from Task 0 Step 6 that this task breaks (store contract, views, app_submittals, app_internal, app_live, app_conditions_submittal) to `row_key()` keys, each named in the Hardening log. Run `poetry run pytest tests/test_store_contract.py tests/test_submittal_rows.py tests/test_views_submittals.py tests/test_app_submittals.py tests/test_app_conditions_submittal.py tests/test_app_internal.py tests/test_app_live.py tests/test_rfi_golden.py -n auto`, then the PG variants of `test_store_contract.py -k "submittal or revision or internal"`, `test_views_submittals.py`, `test_app_submittals.py` (no `-n`), then the fast suite, then `-m timing` alone. Expected: PASS, golden unchanged. Commit `feat(sub-rev): table rows and views per revision`.

**What can go wrong:**
- **The memo key and the decision lookup disagree.** Both now use `ITEM_ACCESS.id`; `test_decision_applied_in_group_build` pins a fresh build and a memo hit.
- **A party-facts cache per row id** (`views.py:296-317`): `PARTY_FACTS` keeps one entry per revision row (~4,900 at the log's shape, ~1.6x today), each a small frozenset; the union in `SubmittalNames.from_facts` removes the repeats. Accepted (convergence round 2: an item-level read on every rebuild would cost more).
- **A highlight rule written for "Status = Closed"** now also needs "Superseded". On purpose and visible in the editor.
- **The 3,000-item timing test** (`test_all_3000_submittals_within_budget`, tests/test_views_submittals.py:868-915) now builds ~4,900 rows (Task 3 Step 4 scales the shared `_records()` fixture it imports). **Both budgets must still pass at that size**, in particular `INCREMENTAL_BUDGET_S = 0.150` (10 items changed per round): that is the rebuild after a sync, which is why `_live_facts(gen)` stays snapshot-only. Its asserts `len(every_id(out)) == N` (lines 889 and 908) become the **row** count (the fixture's revision-row total, exported next to `N`, e.g. `N_ROWS`), in this commit. Run it with `-m timing` alone. If over budget, profile `engine_data` (the overlay must be dict updates) and check that no context build calls `item_rows_live`.
- **`get_submittal_row(pid, bare_id)`** callers that expected the item now get the current row. Every caller is listed in Task 0 Step 5 and reviewed.
- **This task is large.** It is one agent and one commit on purpose (the reads and their consumers cannot be green apart). It may land as several local commits squashed before the fast-suite gate.

---

## Task 5: NYA review time setting (business days)

**Files:** `backend/app_conditions.py` (route beside `/settings/nya-parties`), `backend/app_internal.py` (`view_layouts`), `backend/admin_portal.py`, `backend/log_layouts.py`, `frontend/src/components/setup/DocumentTypesSection.jsx`, `frontend/src/components/setup/LogLayoutsSection.jsx`, `frontend/src/lib/logLayouts.js`, `frontend/src/lib/setup.js`; tests `tests/test_app_conditions_submittal.py`, `tests/test_app_internal.py`, `tests/test_log_layouts.py`, `tests/test_admin_portal.py`, `frontend/src/components/setup/__tests__/logLayoutsSection.kind.render.test.jsx`, a `documentTypesSection` test, `frontend/src/lib/__tests__/` logLayouts test, `exportButton.kind.test.jsx`.

- [ ] **Step 1: Failing tests.**
  - `test_review_days_get_default_21`: `GET /api/projects/P/settings/review-days?kind=submittal` -> `{"reviewBusinessDays": 21}` for a project with Submittals on; 404 when Submittals are off; `kind=rfi` -> 404 (no such setting).
  - `test_review_days_put_validates`: 0, 91, 2.5 and "x" -> 422 `bad_review_days` (the existing code). 15 -> 200, stored, audited `review_business_days_set` `{from: 21, to: 15}`. Staff -> 403 (needs `edit_settings`).
  - `test_review_days_put_keeps_rfi_generation` (Review Focus 8 of the parent).
  - `test_view_layouts_send_review_business_days`: `GET /views/{v}/log-layouts` for a submittal view returns `reviewBusinessDays` (the setting) and no `reviewDays` for `inc3-submittals`; RFI layouts unchanged.
  - `test_old_log_review_days_not_listed_for_submittal_layout`: `_review_days_json(..., "submittal")` returns `{}`; RFI layouts unchanged.
  - `test_submittal_log_header`: the `SUBMITTAL_LOG` due header reads `Due (+N business days)`.
  - `test_admin_portal_review_days_label`: "NYA review time changed: 21 -> 15 business days".
  - Update in this commit (named in the Hardening log): `tests/test_log_layouts.py`, `tests/test_app_internal.py` (log-review-days for submittals), `logLayoutsSection.kind.render.test.jsx`, `exportButton.kind.test.jsx`, and every `"Due (+21 days)"` literal tied to the `SUBMITTAL_LOG` headers.
- [ ] **Step 2: Implement.** `GET|PUT /api/projects/{pid}/settings/review-days?kind=submittal` in `app_conditions.py` (same pattern as `nya-parties`), `REVIEW_DAYS_KEY` from `submittal_revisions`. Writing is a plain `set_config` with no sync lock: nothing is re-derived, because the due date is computed on read. `view_layouts` (`app_internal.py:737-763`) returns `reviewBusinessDays` for submittal layouts. `SUBMITTAL_LOG.review_days_default = None`. Frontend: in `DocumentTypesSection`, under the NYA parties picker, a number input "NYA review time" with suffix "business days (Mon-Fri)" and help "Due date = Received by NYA + this many business days. Holidays are not skipped." The save toast names who it reaches ("Everyone on this project"). In `LogLayoutsSection`, for the submittal layout, the old "Review days" input is replaced by one line: "Due dates use the project's NYA review time (Document types)". Update `logLayouts.js` `reviewDaysHelp` and its test.
- [ ] **Step 3:** Run the tests (fast + PG of the touched route test files), then `cd frontend && npm test -- setup logLayouts exportButton`. Commit.

**What can go wrong:**
- Two settings say "review days" (the old `log_review_days` for RFI layouts and the new one). The submittal layout's old input is replaced by the note above, so nothing is hidden silently. The old route stays for RFI layouts.
- The export header and the due cells read N at different times. Mitigation: the export uses the rows' `meta.reviewBusinessDays` (same build as `nyaReviewDue`), not the layout (Task 7).
- Holidays: a due date falls on a holiday. Accepted in phase 1 and stated in the help text.

---

## Task 6: Internal values, cell locks, live events and carry-forward per revision

**Files:** `backend/app_internal.py`, `tests/test_app_internal*.py`, `tests/test_app_live*.py`, `tests/test_cell_locks*.py`. (Lengths, `_item_number` and the `_LIVE_NOT_IGNORED` join landed in Task 4.)

- [ ] **Step 1: Failing tests.**
  - `test_internal_value_per_revision_row`: write "Engr = AB" on rev 0 and "CD" on rev 1 -> each row shows its own value; the `internal_changes_since` catch-up returns both, keyed by row key.
  - `test_cell_lock_per_revision_row`: user A locks (col, rev 0 row) and user B can lock (col, rev 1 row) at once.
  - `test_live_event_item_id_is_row_key`: a value write emits `itemId == row_key(sid, 1)`.
  - `test_internal_value_bare_id_refused`: PUT with `rfiId=sid` on a submittal view -> 409 `not_in_view`.
  - `test_internal_values_list_names_revision`: the column's values list shows `itemNumber == "03 30 00-12 rev 1"`.
  - `test_carry_forward_copies_into_empty_cells`: rev 0 has Engr "AB" and Notes "x"; rev 1 has Notes "y". `POST /views/{v}/internal-values/carry-forward {"itemId": <rev 1 key>}` -> Engr = "AB", Notes stays "y"; response `{"copied": [{"column", "version"}], "skippedFilled": 1, "skippedLocked": 0, "fromRevision": 0}`. Each copied cell is audited `internal_value_set` with `copiedFrom: <rev 0 key>` and emits a live event; `forget_internal_stamp` runs once.
  - `test_carry_forward_into_cleared_cell`: the target cell was written then cleared (value None, version N) -> it is copied (counted in `copied`, not `skippedFilled`).
  - `test_carry_forward_skips_locked_cell`: B holds the lock on (Engr, rev 1 row) -> skipped, `skippedLocked: 1`.
  - `test_carry_forward_lock_race`: a lock taken between the pre-check and the write (`CellLocked` raised) -> `skippedLocked`, no 500.
  - `test_carry_forward_needs_previous_listed_row`: no earlier marked revision -> 409 `no_previous_revision`. The source is the highest listed revision below this one, not necessarily r-1.
  - `test_carry_forward_undo`: `POST .../carry-forward/undo {"itemId", "cells": [{"column", "version"}]}` clears exactly those cells with their versions as the expected version; a cell changed since is skipped and counted (`skippedChanged`).
  - `test_carry_forward_rfi_view_404`.
- [ ] **Step 2: Implement.** Carry-forward route (`edit_internal`): resolve the view (submittal kind), the target row (listed), the previous listed revision row, the view's columns (project + this view's). Read the target cells with `get_internal_cell`. For each column where the target value is empty and the source value is non-empty and not locked by another holder: `set_internal_value(..., expected_version=<stored version, or None when no row>)`. `InternalValueConflict` -> `skippedFilled`; `CellLocked` -> `skippedLocked`. After the loop, `forget_internal_stamp(ctx.pid)` once (as `put_value`, `app_internal.py:640`). Live events go through the existing write path. The undo route clears the returned cells under the same guard. The response holds numbers only (`fromRevision: 0`); words are built in the frontend. **No automatic carry on sync** (Open question 3).
- [ ] **Step 3:** Run the tests (fast + PG of touched files). Commit.

**What can go wrong:**
- Carry-forward races a user typing in the same cell. It never overwrites: the expected version is the read one, so a write meanwhile is a conflict, and a lock (taken before or during) is skipped.
- The audit noise is one audit row per copied cell, the same as typing them. Accepted.

---

## Task 7: Frontend per revision (UI/UX)

**Files:** `frontend/src/lib/itemKinds.js`, `frontend/src/components/RFITable.jsx`, `frontend/src/components/SubmittalDetailPanel.jsx`, `frontend/src/lib/submittalDetail.js`, `frontend/src/lib/submittalLogExport.js`, the generic export (`ExportButton.jsx` / `buildViewWorkbook`), `frontend/src/lib/internalColumnsPanel.js`, `frontend/src/components/GroupSwitch.jsx`, and every `numberKey` identity user (from `grep -rn numberKey frontend/src --include=*.js --include=*.jsx | grep -v __tests__`): `components/ReviewPanel.jsx` (:12-13), `components/detail/ItemDetailShell.jsx` (:69), `hooks/useView.js` (:367, :397-398), `lib/internalEditing.js` (:115-117), `pages/MainPage.jsx` (:360-363, `readItemParam`), `components/RFITable.jsx` (`DownloadCell`). Tests: `frontend/src/lib/__tests__/itemKinds.test.js`, `frontend/src/lib/__tests__/submittalLogExport.test.js`, `frontend/src/lib/__tests__/internalColumnsPanel.test.js`, `frontend/src/lib/__tests__/internalEditing*.test.js`, `frontend/src/components/__tests__/submittalDetailPanel.render.test.jsx`, `frontend/src/components/__tests__/rfiTable.grid.render.test.jsx`, `frontend/src/components/__tests__/reviewPanel.render.test.jsx`, `frontend/src/components/__tests__/groupSwitch.render.test.jsx`, the export workbook test. Use the `impeccable` and `taste` skills.

**How a revision row reads (UX contract):**
- **Number cell:** `03 30 00-12` + a quiet suffix ` rev 2` (same font, muted color, tabular numerals). With no number: "No number rev 0". On a superseded row a muted second line "Superseded by rev {currentRevision}". `numberLabel(row, ui)` in `itemKinds.js`; `rfi` -> today's value unchanged.
- **Every other row name** (review lists, decision bar, decision toasts, save / lock errors, find result, zip name) uses `numberLabel(row, ui)`: "Saving the decision for 03 30 00-12 rev 1 timed out", "Submittal 03 30 00-12 rev 1 ...".
- **Current revision row:** normal weight, today's status tint.
- **Blank round fields on a superseded row** (Source status, Responded at, Due date, Manager due date, Submitter due date, Response comment, Sent to review, and Response / Received from submitter / Returned when revision r has none): the cell shows a muted "—" whose `title` is the row's `_blank[key]` ("earlier revision: ACC keeps this only for the current review round"), never empty without a reason.
- **Superseded row:** record cells in `slate-600` on the superseded tint (AA checked against the tinted background, not white); "Superseded" in the Status column; no ball-in-court chips. **No left rule** (in "Closed" or a `sub-inc-N` view the row above is usually another submittal). NYA editable cells and the decision cell keep full contrast so they never look read-only; NYA columns and Accept/Reject work. Under a user's column sort it is just a row; "rev N" plus the second line keep it readable.
- **Legend:** "Superseded: an earlier revision of a submittal; its newer revision is its own row."
- **Tab counts** count rows. `GroupSwitch.jsx:33` (by kind) reads "Counts are submittal revisions NYA took part in; each revision is its own row" (RFIs unchanged). The empty state stays.
- **Detail panel:** opens on the row's revision. Header "Submittal 03 30 00-12 rev 0" plus a "Superseded" badge on a superseded row. The revision list stays **newest first** (`revisionsNewestFirst`, as today). `ReviewRounds current={detail.currentRevision} focus={detail.focusRevision}`: "current" on the current round, "This row" on the focused one (both may be on one round). The focused round scrolls into view (`scrollIntoView({block: "nearest"})`, instant under `prefers-reduced-motion`). File groups say "rev" ("Submission · rev 1") and the focused group's heading reads "This row" (no collapse added). On a superseded row the Ball in court section reads "Earlier revision: the ball in court is on rev {currentRevision}", with a link button "Open rev {currentRevision}" when that row is listed (`detail.revisionRows`). Facts gain "NYA review due" with `title` "Received by NYA + N business days (Mon-Fri, no holidays)"; the existing Fact becomes "NYA due (ACC)".
- **Carry-forward button:** "Copy empty NYA fields from rev N" (N = the previous listed revision from `detail.revisionRows`), only for `edit_internal` and only when such a row exists; disabled while the call runs. Toast words from `lib/internalColumnsPanel.js`, zero clauses dropped: "Copied 2 NYA values from rev 1 (1 already filled)"; with an "Undo" action that calls the undo route with the returned cells.
- **Find submittal** opens the newest listed revision row (server). The link is `?submittal=<number>&rev=<r>`; `readItemParam` reads `rev`. Find and the view search accept a trailing "rev N" ("03 30 00-12 rev 2").
- **Log export:** one sheet row per table row ("version" = the row's revision). Rows of one submittal are **regrouped ascending** by revision at the submittal's first position (stable), as NYA's log has them; the table keeps descending. "Due (+N business days)" takes N from the rows response `meta.reviewBusinessDays` (the same build as `nyaReviewDue`), passed to `submittalLogHeaders` and `buildSubmittalLog`; the due cell is the server's `nyaReviewDue`. Header note: "Rec'd + N business days (Mon-Fri, no holidays; this project's NYA review time); OVERDUE when not returned by then. Earlier revisions are never OVERDUE." Note on "version": "One row per revision, as ACC numbers them (rev 0 = first)". The `DUE_HEADER` regex accepts `Due (+N days)` and `Due (+N business days)`. `SUBMITTAL_LOG_FIELDS` adds `nyaReviewDue`; `isCurrentRevision` / `revisionLabel` are read from row meta, not field keys. Blanks say why: Days Held on a superseded row with no Returned -> `_blank["Days Held"] = "earlier revision, NYA never returned it"`; a missing `nyaReviewDue` field -> `_blank[<due header>] = "the server sent no NYA review due date; update the app"`.
- **Generic export** (`exportView` -> `buildViewWorkbook`): for submittal views the number column is written as `numberLabel(row)`, so two revision rows never read alike. A column blank on some row because of the row's `_blank` gets a header note (the same mechanism as the log export's `_blank` notes): "Blank on earlier revisions: ACC keeps this only for the current review round." The log export does the same for its columns fed by these keys.

- [ ] **Step 1: Failing tests (vitest).**
  - `itemKinds.test.js`: `numberLabel({number: "03 30 00-12", revision: 2})` -> "03 30 00-12 rev 2"; no number -> "No number rev 0"; RFI -> unchanged; `?submittal=&rev=` round-trip (`readItemParam`); "03 30 00-12 rev 2" search parse.
  - `submittalLogExport.test.js`: due cell = server `nyaReviewDue` as a date; a superseded row without Returned -> the date, never "OVERDUE", Days Held blank with its `_blank` reason; a current row past due -> "OVERDUE"; layout says 21, rows meta says 15 -> header "Due (+15 business days)"; missing `nyaReviewDue` with Rec'd set -> blank with the "update the app" reason; input order `B~1, B~0, A~1, A~0` -> sheet order `B~0, B~1, A~0, A~1`; no `~` in any cell.
  - Export workbook test: two revision rows of one submittal -> number cells "… rev 0" / "… rev 1"; no `~` in any cell; a superseded row with `_blank.statusLabel` -> the "Source status" column has the "Blank on earlier revisions ..." header note, and a view with no superseded row has none.
  - `rfiTable.grid.render.test.jsx` (added case): a superseded row's blank "Source status" cell shows "—" with the `_blank` reason as its title.
  - `reviewPanel.render.test.jsx`: two revision rows of one submittal are listed as "… rev 0" and "… rev 1".
  - `internalEditing` test: `classifySaveError` toast reads "Submittal 03 30 00-12 rev 1 …".
  - `internalColumnsPanel.test.js`: carry-forward words, zero clauses dropped.
  - `submittalDetailPanel.render.test.jsx`: opened from the rev 0 row with current 2 -> "current" on Revision 2 and "This row" on Revision 0; superseded ball text and "Open rev 2" button; header badge; carry-forward button hidden without a previous listed row, calls the route, toast text, Undo calls the undo route.
  - `rfiTable.grid.render.test.jsx`: the superseded row gets the `row-superseded` class; the number cell shows the suffix and the "Superseded by" line; NYA cells are not muted.
  - `groupSwitch.render.test.jsx`: the submittal counts tooltip text.
- [ ] **Step 2: Implement** with the skills. No new colors outside the theme tokens. Run the AA audit on the superseded tint.
- [ ] **Step 3:** Run `cd frontend && npm test && npm run lint && npm run build`. Expected: PASS. Commit.

**What can go wrong:**
- The AG Grid row id changes from the submittal id to the row key, so a background reload loses the scroll position or selection once. Nothing is live yet.
- The muted style fails contrast. Mitigation: `slate-600` on the tint, audited.
- A user sorts by Received and the history rows scatter. Expected; "rev N" and the second line keep each row readable.

---

## Task 8a: Submittal log reconcile (new command half, built here)

**Base facts (checked 2026-12-06 on release/next2):** `reconcile-log` is RFI-only. `snapshot_cli._reconcile_log(project_id, xlsx, sheet)` (snapshot_cli.py:1208-1235) and its parser (1260-1266) have no `--kind`; `backend/log_reconcile.py` reads RFI numbers only (`NUMBER_HEADERS = ("rfi #", "rfi no", "rfi number")`, `reconcile(store, pid, numbers)` over `store.rfi_marks`). The parent plan's Task 14 (`take --kind`, `reconcile-log --kind submittal`) was never built (docs/TODO.md: "Submittals switch-on after Task 0 probe + Task 14"). This task builds the **submittal reconcile** per revision here, so parent Task 14's reconcile part is replaced by this one (the parent's per-submittal version would be wrong under one row per revision); parent Task 14 keeps `take --kind` and the switch-on. If parent Task 14 has landed a `reconcile-log --kind` by build time, stop and report (the two must not both exist).

**Files:** `backend/log_reconcile.py`, `backend/snapshot_cli.py`, `tests/test_log_reconcile.py`, `tests/test_snapshot_cli.py`, new `tests/fixtures/submittal_log_sample.py`. No hot file: it reads the store only through existing methods (`submittal_rederive_rows`, `submittal_revision_marks` from Task 2a). Runs after Task 4 (needs revision rows and groups).

- [ ] **Step 1: Failing tests** (`tests/test_log_reconcile.py`, InMemoryStore; PG variant through the `store` fixture):
  - `test_read_log_pairs_headers`: header row found within `HEADER_SCAN_ROWS`; number column folds to "submittal no" / "submittal #" / "submittal number"; version column folds to "version" / "rev" / "revision"; pairs keep first-occurrence order, no repeats; a missing sheet, number header or version header -> `ValueError` naming what was missing and the headers seen.
  - `test_read_log_pairs_versions`: `0`, `1.0`, `"2"`, `"0 (reopened)"`, `"1 (Reopened)"` -> 0, 1, 2, 0, 1; a reopened row and a second row of the same pair collapse into one pair (`reopened: True` kept for the report); a blank or unparsable version ("rev A", "") -> the pair `(number, None)`, classified `bad_version`.
  - `test_reconcile_submittal_classes` (one case each, words from `SUB_WORDS`):
    - `in_all`: a revision row with that number and revision, `nya_first_seen_at` set, live, in scope, `view_group` in `VIEW_GROUPS`, row not ignored (`row_ignored`).
    - `not_in_acc` ("not in ACC (never synced, or deleted there)"): no live stored item with the number (`submittal_rederive_rows` omits deleted items).
    - `unofficial_number` ("unofficial number"): the log number has no digit ("TBD", "pending") or folds to empty.
    - `revision_not_read` ("revision not read yet"): the item is stored, no revision row for that version, and the item's detail is unread (`has_detail` false) or the version is above the stored current revision (a newer revision the sync has not seen).
    - `nya_not_party` ("NYA not a party in that revision (ball history unknown)"): the revision row is stored and unmarked, and `submittal_revisions.took_part_in(r, ...)` over the stored derived row is false.
    - `void_draft_or_private` ("void, draft or private"): the row is ignored (`row_ignored`: item void or inaccessible, or the current row of a draft item).
    - `bad_version` ("version unreadable"): counts as a failure.
    - `unexplained`: everything else (a marked revision row out of scope or not grouped; an unmarked row where `took_part_in` is true; a detail-read item with no row for a version at or below current).
  - `test_reconcile_submittal_reads_once`: one `submittal_rederive_rows` call and one `submittal_revision_marks` call per run (a counting wrapper), whatever the number of pairs.
  - `tests/test_snapshot_cli.py::test_reconcile_log_kind_submittal_exit_codes`: all pairs explained -> exit 0, prints `log pairs: N` and one count line per class; an unexplained or `bad_version` pair -> exit 1 and the pair listed as `03 30 00-12 rev 2`; missing file, missing sheet, missing header or unknown project -> exit 2; `--kind submittal` without `--sheet` reads `Submittals`.
  - `tests/test_snapshot_cli.py::test_reconcile_log_rfi_output_unchanged`: the RFI run (no `--kind`, and `--kind rfi`) prints byte-identical output and returns the same exit codes as before this task (expected text frozen from today's code in the test).
- [ ] **Step 2: Implement.** In `log_reconcile.py`, keep every RFI name and behaviour; add `SUB_NUMBER_HEADERS`, `SUB_VERSION_HEADERS`, `read_log_pairs(path, sheet="Submittals") -> list[LogPair]` (`LogPair(number, version: int | None, reopened: bool)`), `SUB_CLASSES`, `SUB_WORDS`, `reconcile_submittals(store, pid, pairs) -> {cls: [label]}` (labels via `submittal_revisions.submittal_revision_label`, never a row key or id). Numbers match on one fold (case, inner whitespace collapsed; reuse the submittal number fold the store uses for `number_sort` if one exists, else define it here once and test it). In `snapshot_cli.py`, add `--kind {rfi,submittal}` (default `rfi`) to `reconcile-log`; `--sheet` default `None` -> `RFIs` / `Submittals` by kind; `--kind submittal` dispatches to a new `_reconcile_log_submittals`; the RFI path is called exactly as today.
- [ ] **Step 3: Fixture.** `tests/fixtures/submittal_log_sample.py`: a FakeSource plus an in-memory xlsx built from a sample of real (number, version) pairs of NYA's log (numbers and versions only, no names), including multi-revision numbers, a "(reopened)" row, a past revision where NYA was only the ball holder, an unread detail, an unofficial number and a void item. `test_reconcile_submittal_pairs`: sync the fixture, run the reconcile: every pair is `in_all` or explained, exit 0; adding one unexplained pair -> exit 1.
- [ ] **Step 4:** Run `poetry run pytest tests/test_log_reconcile.py tests/test_snapshot_cli.py -n auto`, then their PG variants (no `-n`), then the fast suite. Commit `feat(sub-rev): reconcile-log --kind submittal per revision`. Review tier: part of the feature review.

**What can go wrong:**
- NYA's log carries a number in a form ACC never had (a typo, an extra suffix). It lands in `unexplained` or `not_in_acc`, listed by label, never dropped; the orchestrator reports the list.
- `submittal_rederive_rows` omits deleted items, so "deleted in ACC" is folded into `not_in_acc` (the word says so). Adding a separate "gone from ACC" class needs a store read over deleted items (a hot-file change) and is left out on purpose.

---

## Task 8: Proofs (RFIs byte-identical, reconciliation, full suite)

**Files:** `tests/test_rfi_golden.py` (one behaviour-neutral edit), new `tests/test_rfi_golden_with_submittals.py`. (The reconcile command, its fixture and tests are Task 8a.)

- [ ] **Step 1: Golden hook.** Change `capture(clock)` (test_rfi_golden.py:58) to `capture(clock, before=None)`, calling `before(...)` (if given) after the project is built and before the RFI captures. Nothing else changes: `git diff tests/test_rfi_golden.py` shows only that signature and the one call; `git diff --exit-code tests/golden/rfi_routes.json` is empty.
- [ ] **Step 2: Golden with submittals on (new test).** It calls `capture(clock, before=<turn Submittals on, sync a FakeSource with 3 submittals x 2 revisions (NYA in both), write a decision and an internal value on a revision row, set review_business_days:submittal = 10>)` and compares with **the same** `tests/golden/rfi_routes.json`. Expected: byte-identical. Any difference means a submittal change leaked into an RFI response.
- [ ] **Step 3: Reconcile on a log-shaped fixture (CI).** Requires Task 8a committed (the command is built there; it does not exist on release/next2). Run `poetry run pytest tests/test_log_reconcile.py -k submittal` once more on the final branch (fast and PG). Expected: `test_reconcile_submittal_pairs` passes (exit 0, every pair in "All" or explained).
- [ ] **Step 4: RFI snapshot on the local DB.** Take `snapshot_cli take --project <ucsf> --out backups/rfi-before-subrev.json` from a worktree of the base commit and `... --out backups/rfi-after-subrev.json` from this branch, **back to back on one frozen DB state** (`SYNC_EVERY_SECONDS=0`, no refresh between them; migration 26 is expand-only, so the base code runs on the migrated schema). `compare` -> exit 0. This runs now (RFIs only) and again after the live probe with submittals synced **[second run blocked on the live probe]**.
- [ ] **Step 5: Reconcile with NYA's log on UCSF [blocked on the live probe].** Run `poetry run python -m backend.snapshot_cli reconcile-log --project <ucsf> --kind submittal --xlsx "backups/nya-logs/INC 3 - RFI & Submittal Log.xlsx" --sheet Submittals`. Exit 0; record the explained counts in the Hardening log; unexplained pairs go to the orchestrator, never hidden. The parent plan's live-probe checklist gains per-revision checks: past revisions return steps and tasks with parties, a per-revision `manager`, and `receivedFromSubmitter`; and **which state ACC gives an item when a new revision starts** (Draft, Waiting for submission, or the open review state), recorded in the Build-time entries (it decides how often the draft-current-row rule fires).
- [ ] **Step 6: Full Postgres suite** once, in the background, during the review: `poetry run pytest` (local DB `cadocmgr_test_subrev`, no `-n`, not overlapping another suite).

**What can go wrong:**
- The log has pairs NYA logged where ACC shows no NYA role (ball-only past revisions; see the limitation). They are explained, not failed. The count is reported, and if large, it goes to the user (Open question 1/2).
- The live probe shows per-revision shapes differ from the API doc examples (`party.revision`, `revisions[r].manager`, `steps[].startedAt` on past revisions). Then Task 1's took-part rules are revisited before release; the fixture follows the probe.

---

## Task 9: Docs

**Files:** `CLAUDE.md` (Architecture: `submittal_revisions.py`, `business_days.py`; Key Concepts "Submittals: one row per revision"; settings: `review_business_days:submittal` and its route), the submittals runbook (`docs/runbooks/` file the parent plan created): row key, orphaned old keys on local DBs, first-sync ball limitation, the sync's repair of missing revision rows, the decision-staleness limit on supersede. `docs/TODO.md` (status, blocked items). No review (docs tier).

- [ ] Write, then commit `docs(sub-rev): ...`.

---

## Review Focus (for the Codex + Claude reviews)

1. **Does an RFI byte change anywhere?** Expected: both golden tests pass, `test_rfi_golden.py` differs only by the `before` hook, and `snapshot_cli compare` exits 0 (Task 8).
2. **A new revision overwrites the previous row's values or decision.** Expected: the old row keeps both, and the new row starts empty. A decision on the old row goes stale only when its view's rule reads fields superseding changes (Definitions limit). Pinned by `test_new_revision_adds_row_keeps_old`, `test_revision_bump_adds_row_and_keeps_decision`, `test_supersede_stales_state_based_decision`.
3. **A view path still reads the per-submittal mark or group, or keys a decision by `data["id"]`.** Expected: none outside the allow-list. Pinned by `test_no_view_path_reads_item_mark` and `test_decision_applied_in_group_build`.
4. **An item without a revision row disappears silently.** Expected: the `revision_rows_missing` notice and the sync's repair. Pinned in Tasks 2a and 3.
5. **A quiet sync moves the submittal generation** (the revision upsert is unguarded). Pinned by `test_unchanged_revision_rows_write_nothing`.
6. **The due-days setting moves the RFI generation or needs a re-derive; the export header and due cells disagree.** Pinned by `test_review_days_setting_is_submittal_context`, `test_review_days_change_rebuilds_submittal_only` and the export header test.
7. **A superseded row shows "OVERDUE" or "With NYA now"; two rows of one submittal are current.** Pinned by the export test, `test_group_per_revision`, `test_exactly_one_current_row`.
8. **A decision on one revision row locks or conflicts with the other rows of the same item; a bare id writes a decision.** Pinned by `test_decide_by_row_key` (PG concurrency variant) and `test_decide_bare_id_refused`.
9. **Carry-forward overwrites a value or a locked cell.** Pinned in Task 6.
10. **Row keys leak into the UI** (an "s1~2" in a cell, a toast or an export). Pinned: both export tests assert no `~` in any cell, and the panel / review / toast tests assert the shown labels.
11. **Cells of ignored submittals come back through the internal-values or live paths.** Pinned by `test_internal_changes_excludes_ignored_revision_row`.
12. **The stale-scope fallback reads item-level rows** (one row per submittal, or an AttributeError on `rev_*`). Expected: the fallback reads `_live_rows` (revision rows); `_live_items` is item-level for value lists and party facts only. Pinned by `test_snapshot_listing_per_revision` and the grep test.
13. **Rows of one submittal in the wrong order** (rev 0 above rev 1 in the table). Expected: `order` ends with a positive `revision_no` under the `reverse=True` bucket sort. Pinned by `test_row_order_revision_desc`.
14. **A revision's undo depends on another revision's parties, or a past-revision-manager mark can never be undone.** Expected: each row's keys come from `parties_in(r)` only. Pinned by `test_seen_by_keys_per_revision`, `test_setup_undo_per_revision`.
15. **A superseded row carries the open round's Source status, Responded at or due dates.** Expected: None with an `_blank` reason, shown in the table and both exports. Pinned by `test_engine_data_overlays_revision`, `test_build_row_superseded`, the export workbook test.
16. **The RFI `reconcile-log` output or exit codes change** with the new `--kind`. Pinned by `test_reconcile_log_rfi_output_unchanged`.
17. **A context rebuild after a sync reads every live submittal** (`item_rows_live` on the `gen` path). Expected: `_live_facts(gen)` is snapshot-only unless `revision_rows_missing > 0`. Pinned by `test_party_facts_and_live_items_item_level` (counting wrapper) and the incremental budget of `test_all_3000_submittals_within_budget` at ~4,900 rows.
18. **An ordinary revision bump raises `revision_vanished`** (false sync warning). Expected: vanished only above `cur` or missing from a read detail. Pinned by `test_unread_detail_bump_no_vanished_warning` (Tasks 1 and 3).
19. **A Draft new revision hides the reviewed earlier rows.** Expected: draft blanks the current row only; void / inaccessible blank all. Pinned by `test_group_per_revision`, `test_draft_new_revision_keeps_earlier_rows`, `test_draft_bump_keeps_closed_row`.
20. **A stale `stored_rows` snapshot clears a revision mark or drops its keys.** Expected: the SQL only adds, and clears by compare-and-set on the stored keys. Pinned by `test_revision_mark_survives_stale_plan`.

---

## Open questions (defaults apply unless the user answers; at most 10)

1. **Which revision rows are listed?** Default: only revisions NYA took part in (like the log). The alternative is every revision of a submittal NYA ever touched, with the others greyed.
2. **Does a reviewer task whose step has not started count as "took part"?** Default: **no**. It is today's rule: NYA hasn't received anything yet, and Received would be blank.
3. **Carry forward NYA values to a new revision?** Default: **a manual button** "Copy empty NYA fields from rev N" that fills empty cells only, with Undo. Alternatives: automatic copy on sync (per column), or none.
4. **Past revision rows show the current title / spec / priority** (ACC keeps no history of them), while the log keeps each row's own title. Default: current values. Round fields are handled the other way by default: Source status, Responded at, Due date, Manager due date, Submitter due date, Response comment and Sent to review are **blank** on an earlier revision (with the reason "earlier revision: ACC keeps this only for the current review round"), because the current round's values would be wrong there. The alternative would be a stored snapshot of title/spec/priority per revision, taken when the revision row is first written (history only from now on).
5. **Days Held:** default calendar days (the log's `=I-F`). Alternative: business days, to match the due date.
6. **Export header:** default "Due (+21 business days)". Alternative: keep the log's "Due (+21 days)" text with business-day values.
7. **Default N** = 21 business days (about 4 weeks, versus the log's 3 calendar weeks). Is that right, or 15 (= 3 calendar weeks)?
8. **Scope per submittal** (all revisions of an item in or out together). Default yes.
9. **Reopened revision** (log "1 (reopened)"): default one row per revision number, with the reopen visible in the panel. Alternative: a row per review cycle.
10. **Superseding and decisions:** a decision whose view rule reads status / response / ball goes stale when a newer revision arrives (default, stated limit). Alternative: freeze a superseded row's signature inputs so its decision never moves again. (Revision numbering stays "rev 0" for the first, as ACC and the log.)

---

## Acceptance

- [ ] **[blocked on the live probe]** UCSF on the local DB: the Submittals table lists one row per revision NYA took part in. "03 30 00-12 rev 2" and "rev 1" are separate rows, each with its own NYA columns, Accept/Reject, Received / Responded and "NYA review due (business days)" = Received + 21 business days. `revision_rows_missing == 0` after one sync.
- [ ] Changing "NYA review time" to 15 changes every due date and the export header at the next view load, with no sync and no RFI cache rebuild (tests).
- [ ] A sync that bumps a revision adds a row. The previous row moves to "Closed" as "Superseded" with its values and decision kept (fresh for title-based views) (tests).
- [ ] The detail panel opened from any revision row shows the whole history, focused on that revision, with "current" on the current one.
- [ ] The log export writes one sheet row per revision row, ascending within a submittal, with the server's due date and N. No superseded row is "OVERDUE"; every blank says why.
- [ ] Earlier revision rows show no open-round values (Source status, Responded at, ACC due dates); each blank says why in the table and both exports (tests).
- [ ] `reconcile-log --kind submittal` exists (Task 8a) and the RFI `reconcile-log` output is byte-identical (tests).
- [ ] `tests/test_rfi_golden.py` (hook only), `tests/test_rfi_golden_with_submittals.py`, the reconcile fixture test, the fast suite, the full PG suite, `npm test`, `npm run lint` and `npm run build` are green. `snapshot_cli compare` of the RFI snapshots exits 0. **[blocked on the live probe]** `reconcile-log --kind submittal` on UCSF exits 0 with the explanations recorded.
- [ ] Migration 26 is new and expand-only, the lint passes, and migrations 22-25 are unedited (`git diff <base> -- backend/db.py` shows additions only).

## Hardening log

### Plan review 2026-12-06 (four reviewers; all blocker/major applied, cheap minors applied)

Data model, identity and migration:
1. Major, `_LIVE_NOT_IGNORED` (pg_store.py:543-549) matched `s.id = v.item_id`: rewritten through `submittal_revisions.row_key` (Task 4 Step 2), test `test_internal_changes_excludes_ignored_revision_row`, join inventory in Task 0 Step 5.
2. Major, "current" ambiguous and computed twice: `cur` from the source only (Definitions); `is_current` column in migration 26 written with `view_group`; vanished rows never current (Task 1 tests, `test_exactly_one_current_row`).
3. Major, undo kept removed setup keys: mark bookkeeping planned per revision with `plan_submittal_derivation` (union, or replaced on undo); SQL stores planned values (Definitions, Task 1, Task 2a); `test_revision_mark_sticky` asserts keys after undo.
4. Major, no backfill path: the sync re-derives when `revision_rows_missing > 0` (Task 3, `test_missing_revision_rows_repaired`); Task 3 Step 6 is "Sync now", blocked on the probe; `revisionRows` kept in `apply_submittal_rules` and `_rederive_counts`.
5. Major, per-revision reads broke per-submittal callers: Try it scope / live items / party facts item-level via `item_rows_live`; `app_conditions.py` in Task 4 and the grep test.
6. Major, main listing path missed: `_ItemSnapshot`, `_kind_group_rows` fallback named in Task 4 Step 5.
7. Major, `find_items` could open an unlisted row: newest marked revision row, else current with group None.
8. Major, bare-id decide wrote a stray row: `_decide` raises `Conflict` before SQL; `test_decide_bare_id_refused`.
9. Minor, migration conventions: `lock_timeout` prefix and `test_migration_26_shape`.
10. Minor, migration-list asserts: 8 + the `db.migrate(pool)` assert; the "21: reserved" comment is left alone.
11. Minor, `first_seen_at` clock: no default, written from `%(now)s`; `test_new_revision_rows_not_new`.
12. Minor, `responseComment` / `sentToReviewAt` not per revision: overlay table corrected.
13. Minor, `SubmittalRow` defaults: no defaults on revision fields, separate item-level constructor, empty key raises.
14. Minor, row-key parsing: malformed key -> 404; source ids with `~` refused (`bad_source_id`).
15. Minor, decision lock: `FOR UPDATE OF s, r`.
16. Minor, void / inaccessible paths left revision rows stale: both pass revision rows (Task 2a, Task 3 tests).

Views, caches, decisions, internal columns:
1. Blocker, decisions keyed by `data["id"]` in `_place` / `_listed`: lookups use `ITEM_ACCESS.id`; `id` not overlaid; `test_decision_applied_in_group_build` (fresh build and memo hit). (Regression reviewer's alternative, overlaying `data["id"]`, not taken: search and examples keep the record id.)
2. Blocker, listing code read item values: every call site named in Task 4 Step 5; grep test widened (`r.item.*`, `s.view_group`, `app_conditions.py`) with the allow-list narrowed.
3. Major, `build_row` ignored the overlay: Task 4 Step 3; `test_build_row_superseded`.
4. Major, `is_current` source of truth: stored column (as data 2).
5. Major, `_SUB_VIEW_WHERE_REV` dropped the project filter: built by `.replace` from `_SUB_VIEW_WHERE`; `test_view_rows_per_project`.
6. Major, existing tests use bare ids: Task 0 Step 6 inventory; each task rewrites its own with `row_key()`.
7. Major, Try it: Task 4 Step 6, `test_try_kind_counts_revision_rows`.
8. Minor, `item_scope_ids` stays submittal ids.
9. Minor, unnumbered order: sort tuple includes the submittal id; test case added.
10. Minor, the `GET internal-values?rfiId=` length: widened to 96 and tested.
11. Minor, carry-forward on cleared cells and lock races: stored version passed, `CellLocked` -> `skippedLocked`, `forget_internal_stamp` once; tests.
12. Minor, superseding can stale decisions: stated in the Definitions, `test_supersede_stales_state_based_decision`, Open question 10 for the freeze alternative.
13. Minor, `find_items` current row with no part: as data 7.
14. Minor, audit numbers: `_item_number` returns the revision label.
15. Minor, `pending` counts items; `get_submittal_derived` takes the parsed id.
16. Minor, Task 5 routes: `/settings/review-days?kind=submittal`, `422 bad_review_days`.

UI/UX and export:
1. Blocker, a `boolean` catalog field would stop the backend: `isCurrentRevision` / `currentRevision` are row meta only.
2. Major, `build_row` overwrote the overlay and dropped `revision` when hidden: `ROW_META` extended; tested with `fields=None` and `["title"]`.
3. Major, export N and due values from two sources: rows `meta.reviewBusinessDays`; `view_layouts` sends `reviewBusinessDays` (Task 5); header test 21 vs 15.
4. Major, export order reversed vs the log: ascending regroup in the export, table stays descending.
5. Major, generic export could not tell revisions apart: number column = `numberLabel` for submittal views (not the required-column option, to avoid "rev 2" twice in the table).
6. Major, bare number in review lists, toasts, errors, find, zip: every `numberKey` identity use listed in Task 7.
7. Major, panel "current" marker on the focused revision: `currentRevision` / `focusRevision`; newest first kept; scroll with reduced motion; "This row" on file groups.
8. Major, superseded panel said "Nobody right now": earlier-revision ball text, "Open rev N", header badge, "rev" wording.
9. Major, two date columns with near-identical names: "NYA due (ACC)" and "NYA review due (business days)" in category `nya`; panel Fact with title.
10. Major, Find / link opened unlisted rows: newest listed row, `revisionRows`, `?submittal=&rev=`, "rev N" search.
11. Minor, left rule dropped; second line "Superseded by rev N"; NYA cells full contrast; `slate-600`, AA against the tint.
12. Minor, counts tooltip exists and was wrong: `GroupSwitch.jsx:33` changed by kind.
13. Minor, unexplained blanks: Days Held and missing-field reasons; "version" header note; the impossible "no NYA review time set" case dropped.
14. Minor, carry-forward toast and undo: `fromRevision` number, words in `lib/internalColumnsPanel.js`, zero clauses dropped, button names its scope, Undo route.
15. Minor, setup placement: `DocumentTypesSection` under NYA parties; `LogLayoutsSection` note replaces the old input; `reviewDaysHelp` updated.

Regression risk, task order, testability:
1. Blocker, decisions never found: as views 1.
2. Blocker, tasks could not each commit green: split into 2a (writes, reads item-level), 3 (sync), 4 (reads + views, one agent, one commit); Global Constraints corrected.
3. Major, bare-id test list too short: Task 0 Step 6.
4. Major, missed view-path reads: as views 2.
5. Major, item-level consumers: as data 5; `test_try_kind_counts_revision_rows` checks scope unchanged by a second revision.
6. Major, Step 6 not runnable / no repair: as data 4.
7. Major, local proofs need data no DB has: steps marked [blocked on the live probe]; log-shaped FakeSource fixture and CI reconcile test (Task 8 Step 3); per-revision probe checks.
8. Major, Task 5 route and N not sent: as UI 3 and views 16; broken tests listed in Task 5.
9. Major, staleness on bump overclaimed: as views 12.
10. Major, current stuck on a vanished row: as data 2.
11. Major, golden test needs a hook: one behaviour-neutral `before` parameter, diff limited.
12. Minor, assert count: 8 (grep count).
13. Minor, fourth `max_length=64`: as views 10.
14. Minor, `item_detail` derived read: as views 15; `test_detail_focus_revision` asserts files.
15. Minor, unused columns: `nya_seen_source`, `nya_seen_account`, `nya_observed_at` dropped from migration 26; `first_seen_at` from `now`.
16. Minor, unnumbered interleave: as views 9.
17. Minor, carry-forward errors: as views 11.
18. Minor, frontend test paths: corrected to `__tests__/`.
19. Minor, cache test on log text: asserts `_GroupResult.evaluated` and cached-object identity.
20. Minor, test DB and merge order: `cadocmgr_test_subrev`, no overlapping suites, base must have 25 merged.

### Convergence round 1 (2026-12-06; all major findings applied)

1. Major, the stale-scope fallback and `_live_items` contradicted each other (fallback at views.py:2287-2294 loops `self._live_items(gen)`, which Task 4 made item-level): split into `_live_rows(gen)` (revision rows; the fallback) and `_live_items(gen)` (item-level; value lists, party facts with the snapshot deduped by `row.item.id` plus items without a revision row). Both call sites named in Task 4 Step 5; `test_snapshot_listing_per_revision` widened (fallback with and without `gen`, two rows per item); the grep test checks the fallback calls `_live_rows(` and no listing site calls `_live_items(`. Review Focus 12.
2. Major, row order opposite to its test: the bucket sort is `reverse=True` (views.py:2662), so `order = (numbered, numberSort, item.id, revision_no)` with a **positive** revision (Definitions, Task 4 Step 5); `item.id` noted as only keeping a submittal's rows together. Review Focus 13.
3. Major (two reviewers), `reconcile-log --kind submittal` does not exist (snapshot_cli.py:1208-1266 and `log_reconcile.py` are RFI-only; parent Task 14 never built): scoped in as new **Task 8a** (sheet reader for (Submittal No., version) pairs with "(reopened)" folding, per-pair classes and words over revision rows, `bad_version`, exit 0/1/2, one bulk read each of `submittal_rederive_rows` and `submittal_revision_marks`, RFI output byte-identical test). Parent Task 14 keeps `take --kind`; its reconcile part is replaced by 8a (stop and report if it landed meanwhile). "Deleted in ACC" folds into `not_in_acc` (no hot-file read over deleted items). Task 8 Step 3 now only re-runs the 8a test; File structure, Review Focus 16 and Acceptance updated.
4. Major, per-revision `nya_seen_by` keys unspecified (the item-wide `ctx.seen_by(parties)` misses past revisions' managers and mixes revisions): binding `parties_in(r, ...)` in the Definitions, keys = `revision_seen_by(parties_in(r))`, undo per row on its own keys; `took_part_in = bool(parties_in)`. Tests `test_parties_in_per_revision`, `test_seen_by_keys_per_revision`, `test_setup_undo_per_revision` extended (past-revision-manager setup mark undone; another revision's setup party neither blocks nor triggers), `test_revision_mark_sticky` extended. Review Focus 14.
5. Major, superseded rows kept the open round's `statusLabel`, `respondedAt` (and ACC due dates): overlay table adds `statusLabel`, `respondedAt`, `dueDate`, `managerDueDate`, `submitterDueDate` -> None on superseded rows; item-level keys (`requiredOnSiteDate`, `requiredApprovalDate`, `leadTimeDays`, created / published / updated) stay current, listed. `SUPERSEDED_BLANK_KEYS` + row meta `_blank` reasons, shown as a table tooltip and as header notes in the log and generic exports. Pinned in `test_engine_data_overlays_revision` (incl. filters on Source status / Responded at), `test_build_row_superseded`, the export workbook and grid tests; Open question 4 names the round fields. Review Focus 15.

### Convergence round 2 (2026-12-06; all major findings applied)

1. Major, `_live_facts(gen)` would read all live submittals (`item_rows_live`) on every context build after a sync (views.py:2100-2107 is incremental today; `_kind_conditions_ctx` runs per generation), risking `INCREMENTAL_BUDGET_S = 0.150`: with `gen`, `_live_facts` stays snapshot-only over the revision rows (no dedupe; the frozenset union at views.py:2128 removes duplicates); `item_rows_live` only without `gen` or when `revision_rows_missing > 0`. `test_party_facts_and_live_items_item_level` takes its no-row case through that branch and asserts no `item_rows_live` call otherwise; Task 4 requires the incremental budget to pass at ~4,900 rows and the timing test's `every_id == N` asserts (lines 889, 908) to count rows. Review Focus 17.
2. Major, false `revision_vanished` on an ordinary bump before the detail read (`revisions` empty; any warning makes the run status `warning`, sync_submittals.py:1053): vanished only above `cur` or missing from a read detail's non-empty `revisions` (`revision_numbers(..., has_detail=)`); otherwise a plain superseded row, covered by the "not read in full yet" notice. `test_unread_detail_bump_no_vanished_warning` in Tasks 1 and 3. Review Focus 18.
3. Major, a Draft new revision hid every earlier row (`IGNORED_STATES = {draft, void}`, submittal_rules.py:39): ignore-by-state per row, `row_ignored(state, inaccessible, is_current)` (void / inaccessible -> all rows; draft -> current row only); `SubmittalRow.rev_ignored`, `_SUB_IGNORED_REV` in the view WHERE and `_LIVE_NOT_IGNORED`, every `.ignored` site named, Task 8a classes per row. Tests `test_group_per_revision` (draft / awaiting_submission cases), `test_draft_new_revision_keeps_earlier_rows` (Task 3), `test_draft_bump_keeps_closed_row` (Task 4); the live probe records which state ACC gives a new revision. Review Focus 19.
4. Major, the revision upsert overwrote the mark with `excluded.*` planned from a batch read outside the transaction: option (2) taken, the store keeps the safeguard (COALESCE mark, union keys; clear + replace only with `unmark` and a compare-and-set on `expected_seen_by`); `RevisionDerivation` gains `unmark` / `expected_seen_by`. Contract test `test_revision_mark_survives_stale_plan`. Review Focus 20. (Option (1), planning under `FOR UPDATE` in the store, not taken: it would move `derive_revisions` into every writer's transaction.)

### Build-time entries

- Task 0 Step 1-3 (build 2026-12-06): worktree `.claude/worktrees/subrev`, branch `feat/submittals-rev` (head `4ee53ad`, people-directory merged at `1837659`). `db.MIGRATIONS` ends at 25; this change takes 26. The migration-list assert count is **9** (people added one, at :8737), plus `db.migrate(pool) == [20, 22, 23, 24, 25]` (:6660). `cadocmgr_test_subrev` created (owner `cadocmgr_app`). Baseline fast suite: 4454 passed, 698 skipped.
- Task 0 Step 5 (old-shape and join inventory, line numbers at `4ee53ad`): views.py old-shape reads at 117, 221-271 (`_ItemSnapshot`), 1596, 1846, 2299-2346 (`_kind_group_rows` fallback), 3014-3040 (`item_detail`), 3174-3326 (find / current-view / listed-in-view) -> Task 4 (find / health item-level on purpose); app_conditions.py 67, 601, 1547 -> Task 4; submittal_rows.py 241-243 -> Task 4. pg_store.py `s.id =` / `v.item_id` joins at 684, 687 (`_LIVE_NOT_IGNORED`), 4520, 4533, 4661, 5015, 5473, 5572, 5647 -> Task 4 re-checks each (table-row id -> row key; submittal id -> unchanged). views.py `data.get("id")` / `decisions.get(` at 1609, 1767, 1853, 2231, 2439, 2508, 2513, 2545, 2644, 2765, 3051 -> Task 4.
- Task 0 Step 6 (bare-id tests): candidate sites (kind-addressed submittal calls) test_store_contract.py ~116, test_app_conditions_submittal.py 10, test_views_submittals.py 4, test_app_submittals.py 4; Tasks 1-3 rewrote none (every read stays item-level until Task 4, which rewrites what it breaks).
- Task 1 Step 5: `tests/test_submittal_rules.py::test_states_and_words` `STATES` and `TERMINAL_STATES` asserts gain `superseded` (no other edit). Build note: `took_part_in` / `parties_in` for the current revision with no stored revision manager use the listed `manager` parties first, then the record's `manager` (same party, already in stored shape).
- Task 2a (build): the CAS undo runs as its own `UPDATE ... FROM unnest` before the upsert (an `ON CONFLICT DO UPDATE` can't read the extra `unmark` / `expected` arrays); dates are kept when the plan saw no mark on a row the store has marked (stale snapshot), so a stale plan can't blank them either. The InMemoryStore's generation is a content digest (no xmin counter needed): the revision rows are in its rows part. Also updated: `test_migration_25_is_additive` (`MIGRATIONS[-1]` -> `dict(MIGRATIONS)[25]`, `DATA_TABLES[-5:]` -> `[-6:-1]`) and `test_detail_unread_counts_unmarked` (new `revision_rows_missing` key).
- Task 3 (build): `tests/fakes.py` gained one line (`submittal_revision_marks` in the generation-neutral read list; it belongs to 2a's new read, found by `test_submittal_scope_hash_separate`). The revision warnings are also counted by code (`revision_missing`, `revision_ahead`, `revision_vanished`, `bad_source_id`). The 403 path of `missing_by_id` passes revision rows too. The perf fixture reads every detail (`detail_cap=N`): 5,100 revision rows re-derived in 2.3 s locally.
- Tasks 4-8a (build, backend; commits `21b4d2b`, `b5020b9`, `f37228b`, `62872fd`, `8cce7db`): the incremental budget of `test_all_3000_submittals_within_budget` (`INCREMENTAL_BUDGET_S = 0.150`) is over on the build machine (~165 ms at ~4,900 rows; the base commit `4ee53ad` measured 182 ms there too), the full build passes (1361 ms of 1500). Task 8 Step 2: a strict byte match with Submittals on is impossible because turning Submittals on (`set_item_kinds`, pre-existing) changes the project row, which moves the opaque `viewStamp` in RFI responses; the new golden test checks the RFI payloads with that stamp set aside (see the test's docstring). The reconcile fixture lives at `tests/submittal_log_sample.py` (not `tests/fixtures/`).
- Task 5 frontend (build, commit `bcd4d0b`): "NYA review time" is its own block (`NyaReviewTime`) under the NYA parties picker in Document types: number input (1-90) + "business days (Mon-Fri)", help line as specified, Save / Discard only when changed, toast "NYA review time saved: N business days. Everyone on this project sees the new due dates.", `bad_review_days` and load failures in words. Log formats: no layout has a review-days column any more (backend `SUBMITTAL_LOG.review_days_default = None`), so the section's whole review-days input path was removed (not just hidden) and the submittal layout shows "Due dates use the project's NYA review time (Document types)."; `lib/api.js` `logReviewDays` / `setLogReviewDays` stay (the backend route stays). Rewritten test: `logLayoutsSection.kind.render.test.jsx` (the three review-days cases -> line shown / formats-only save / no line on RFIs). `reviewDaysHelp` and `REVIEW_DAYS_LABEL` / `REVIEW_DAYS_INVALID` were deleted with the input (no test read them); `parseReviewDays` is reused by the setting. `exportButton.kind.test.jsx` needed no edit (the due-header regex accepts both "Due (+N days)" and "Due (+N business days)").
- Task 7 (build, commit `07f7dce`): as specified, with these build notes.
  - `numberLabel(row, ui)` (`lib/itemKinds.js`): a submittal row without `revision` (older answer, Find stub) reads as its number; RFIs unchanged. Also `isSuperseded(row)` (= `isCurrentRevision === false`) and `splitRevision(text)`.
  - Superseded tint `#f1f5f9` (slate-100); record cells `#475569` (slate-600) = 6.9:1 on it (AA). The " rev N" suffix and the blank dash use slate-600 too: slate-500 is 4.3:1 on the tints (below AA). Muting is CSS (`.ag-row.row-superseded .ag-cell:not(.nya-cell)`), so NYA cells keep full contrast.
  - Blank open-round cells: `TextCell` shows "—" with `title="Blank: <reason>"` and a screen-reader text when the value is empty and `_blank[field]` is set (any non-NYA column, dates included).
  - Detail panel: `ItemDetailShell` gained a generic `bodyProps` pass-through (the submittal body's `onOpenRevision`, `carry`, `wantRevision`, `reviewDays`); RFIs pass none. "Open rev N" appears on each review round whose row is listed (the revision switcher) and in the earlier-revision ball-in-court line. The "NYA review due" fact's title names N from the rows' `meta.reviewBusinessDays` (the detail payload has no N).
  - Carry-forward: the button names the previous listed revision from `detail.revisionRows` (highest listed below the focus; the server re-checks); hidden without `edit_internal`, on cached data, on a row opened by number that the view doesn't list, or without a previous listed row. After a copy or Undo the page re-reads the NYA fields (remount) and reloads the view quietly. Toast words in `lib/internalColumnsPanel.js`; the Undo toast reads "Copy undone: 2 NYA values cleared (1 changed since, kept)."
  - Find / link: `?submittal=<number>&rev=<r>`; Find and the link accept "03 30 00-12 rev 2" (the number is searched, then the panel switches to that revision's row once `revisionRows` names it). **Not built: "rev N" in the view search box** (the search is server-side; it would need a backend change). Listed as an open issue.
  - Log export: rows regrouped oldest revision first by `submittalId` (rows without one keep their place); due cell = the server's `nyaReviewDue`; header N from `meta.reviewBusinessDays`, else the layout's `reviewBusinessDays`, else 21; a missing `nyaReviewDue` key with Rec'd set -> blank "the server sent no NYA review due date; update the app"; an earlier row's blank Approval Response carries the row's `_blank.response` reason; "version" header note as specified.
  - Generic export: `buildSheets(meta.kind)` writes the number column through `numberLabel` and adds the "Blank on earlier revisions ..." header note on a column some row leaves blank by `_blank`.
  - Tests: `rfiTable.grid.render.test.jsx` mounts one row per case (jsdom has no layout; AG Grid drops the second row shortly after drawing it). Rewritten existing cases (expected words only): `submittalDetailPanel.render.test.jsx` (header "Submittal 033100-01 rev 1" without the "Revision 1" badge, "No number rev 1", file groups "· rev N", the Accept label), `submittalDetail.test.js` (group labels), `itemKinds.test.js` (legend 3 entries, `superseded` tint), `submittalLogExport.test.js` (business-day header, server due dates, layout `reviewBusinessDays`).
  - Visual check: the app was not run (it needs Entra sign-in and a database with submittals; none holds any yet). Checks were the AA arithmetic above, the impeccable detector (no findings) and the render tests.
- Task 9 (build): `CLAUDE.md` (snapshot_cli `reconcile-log --kind`, `submittal_revisions.py` / `business_days.py`, frontend revision rows, Key Concepts "Submittals: one row per revision"); the parent plan created no submittals runbook, so a new `docs/runbooks/submittals-per-revision.md` holds the row key, orphaned keys, first-sync ball limitation, the sync's repair, decision staleness on supersede and rollback; `docs/TODO.md` Goal 3 entry.
- Task 8 Step 5 (reconcile explained counts): (to fill, blocked on the live probe)
- Live probe (state ACC gives an item when a new revision starts): (to fill, blocked on the live probe)
