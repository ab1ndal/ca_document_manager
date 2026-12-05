# Best-practices research for the TODO plans (2026-12-05)

Input for the plans of: status lists (one source), audit log protection (migration 17),
internal custom fields + internal assignee + people active/inactive, legacy-mode retirement.
Each topic: recommendations, pitfalls, sources. "Repo fit" lines tie them to this codebase.

## 0. Repo facts checked for these plans (2026-12-05)

- `audit_log` writes: `db.py:500` (migration-time insert) and `pg_store.py:670` (`_audit`). Reads:
  `pg_store.py:954`. No `UPDATE audit_log` anywhere in `backend/`.
- `unregister_existing` (`pg_store.py:657-663`) deletes from `_CAT_TABLES`, `views`,
  `highlight_rules`, `oauth_states`, `projects`. **Not** `audit_log` (it writes one afterwards).
- Platform-project change (`pg_store.py:753-760`) deletes `app_config` prefixes, `people`,
  `attachment_crawl`, `rfi_derived`, `history_attempts`, `attribute_labels`, `_CAT_TABLES`. **Not**
  `audit_log`.
- `local_db.py:194` `delete_sql` is used only for `SCRUB_TABLES` (`acc_credentials`,
  `oauth_states`, `local_db.py:532`), not every table. The refresh drops the dev database and runs
  `pg_restore` (COPY = INSERT path; triggers are restored in post-data, after the data), so an
  UPDATE/DELETE/TRUNCATE trigger does not block it.
- **Blocker for a TRUNCATE trigger:** `db.truncate_all` (`db.py:694-706`, tests only) TRUNCATEs every
  table in the schema, `audit_log` included. Each Postgres-variant test resets with it.
- `audit_log.project_id` is plain nullable `text`, no foreign key (`db.py:303-306`), so deleting a
  project row never cascades into `audit_log`.

## 1. PostgreSQL append-only audit table

Recommendations
1. One trigger function that `RAISE EXCEPTION` (own SQLSTATE, e.g. `'P0001'` with a clear message
   "audit_log is append-only"), attached twice: `BEFORE UPDATE OR DELETE ... FOR EACH ROW` and
   `BEFORE TRUNCATE ... FOR EACH STATEMENT`. TRUNCATE fires no DELETE triggers and TRUNCATE triggers
   can only be statement-level.
2. Defence in depth: the runtime role should not own the table; grant it `SELECT, INSERT` only on
   `audit_log` (`REVOKE UPDATE, DELETE, TRUNCATE`). The trigger still catches a grant that slips back.
   On Azure the app connects as an Entra principal; tables are owned by `cadocmgr_owner` (memory) -
   verify which role the API actually uses before relying on REVOKE (a table owner can
   `ALTER TABLE ... DISABLE TRIGGER`; `azure_pg_admin` members can access objects of any
   non-restricted role).
3. Test bypass: prefer a narrow, explicit path over a broad one. Options, best first:
   (a) `truncate_all` runs `ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_truncate` / `ENABLE`
   inside the same transaction (test DB role owns the tables locally; TRUNCATE is transactional);
   (b) the trigger function returns early when `current_setting('cadocmgr.audit_maintenance', true)
   = 'on'` set by `SET LOCAL` in that one transaction - simple, but any code holding a connection can
   set a custom GUC, so it is a convenience switch, not a security boundary; (c) leave TRUNCATE
   unguarded (weakest). `session_replication_role = replica` needs superuser (not available on Azure
   Flexible Server) - do not plan on it.
4. Migration: `CREATE OR REPLACE FUNCTION` + `CREATE TRIGGER` is expand-only (passes the migration
   lint rules after 16); it adds a brief `SHARE ROW EXCLUSIVE` lock on `audit_log` only.
5. Tests must run against a **non-empty** table: row triggers never fire when no row matches, so an
   UPDATE/DELETE test on an empty table passes with no protection. Assert on SQLSTATE/message, inside
   a rolled-back transaction. Also test that INSERT still works and that `truncate_all` still resets.
6. Optional later (tamper-evidence, not prevention): per-row hash chain / HMAC with a key outside the
   DB. Not needed for this app's threat model; note only.
7. The in-memory fake (`tests/fakes.py`) has no trigger: add a contract test that is Postgres-only
   (skip on the fake) rather than emulating the trigger in the fake.

Pitfalls
- A superuser or the table owner can still `DROP TRIGGER` / `DISABLE TRIGGER`: this is
  tamper-resistance against application bugs, not against admins. Say so in the plan.
- `TRUNCATE ... CASCADE` from another table referencing `audit_log` fires its TRUNCATE trigger too.
- Future data-retention / GDPR erasure needs a deliberate, audited maintenance path designed up front
  (not a quiet DELETE).

Sources
- https://faizahmed.in/append-only-audit-log-postgres-hash-chain/
- https://dev.to/gentlyding/stop-trusting-the-app-enforcing-append-only-at-the-database-layer-36om
- https://github.com/edly-io/sparkth/pull/660
- https://www.postgresql.org/docs/current/sql-createtrigger.html
- https://wiki.postgresql.org/wiki/Audit_trigger
- https://learn.microsoft.com/en-us/azure/postgresql/security/security-access-control
- https://learn.microsoft.com/en-us/answers/questions/2121605/azure-database-for-postgresql-flexible-server-sett

## 2. User-defined (internal) custom fields

Recommendations
1. Metadata table for field definitions (per project: key, label, type, options, order, archived_at,
   created_by) + values stored separately from ACC data. Adding a field = an INSERT, no migration.
2. Values: one row per (project, rfi, field) with typed columns or a JSONB value + `version` is the
   best fit here: per-cell edits and per-cell optimistic concurrency need per-cell rows (EAV's real
   strength: independent concurrent edits, small row locks), while a single JSONB blob per RFI
   would make two people editing different cells of one RFI conflict. Validate type on write in the
   app (the DB cannot type-check inside JSONB); keep the value as JSON (number stays a number).
3. Option lists: options get stable ids (never reuse, never positional); rows store the option id;
   label renames change one place. Display via the catalog, never the id (no ids in UI/exports).
4. Archive, never delete: an archived field/option is hidden from pickers but its values stay and
   still show by name in rows, history and exports (Jira's "disable option" keeps data; "delete"
   strips it from every issue and recreating does not re-link - the exact failure to avoid).
5. Person-typed fields reference a person id (not initials text) so renames/initials changes do not
   orphan values.
6. Import (Excel log): map by RFI number, dry-run report, never overwrite an app edit (compare the
   cell's version/updated_by: only fill empty or import-written cells).
7. Index (project_id, field_id) and (project_id, rfi_id); filter/sort on a field at < 100k rows is
   fine without promoted columns.

Pitfalls
- EAV text values compare as text ("100" < "90"): sort/filter by type, not string.
- Unique labels per project should be checked folded (case/space), as `named_fields.py` does.
- A field the UI hides but which holds values violates "never hide a field holding data": archived
  fields with values must still be reachable (e.g. "Archived fields" section, export column).

Sources
- https://www.devtutorials.ai/learn/system-design/hld/b2b-saas/custom-fields
- https://kopra.dev/blog/multi-tenant-custom-fields-architecture
- https://www.razsamuel.com/postgresql-jsonb-vs-eav-dynamic-data/
- https://coussej.github.io/2016/01/14/Replacing-EAV-with-JSONB-in-PostgreSQL/
- https://leapcell.io/blog/storing-dynamic-attributes-sparse-columns-eav-and-jsonb-explained
- https://community.atlassian.com/forums/Jira-questions/Whats-the-difference-between-Delete-and-Disable-a-Custom-Fields/qaq-p/2036766
- https://support.atlassian.com/jira/kb/how-to-retrieve-a-deleted-custom-field-context-scheme-in-jira/
- https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-custom-field-options/

## 3. Optimistic concurrency for per-cell edits

Recommendations
1. Per-cell integer `version` (not a body hash, not a timestamp with clock issues). Write =
   `UPDATE ... SET value=..., version=version+1 WHERE ... AND version=:expected RETURNING ...`
   (atomic check-and-write in one statement); first write = `INSERT ... ON CONFLICT DO NOTHING`
   with expected version 0.
2. Status code: the version travels in the JSON body, so **409 Conflict** (RFC 9110: 412 is for
   failed conditional headers like If-Match). Pick one per endpoint family and keep it. Body of the
   409: current value, its version, who changed it and when (so the UI can show it without a refetch).
3. 0 rows updated: distinguish "row/field gone or archived" (404 / 409 with a reason code) from
   "version mismatch".
4. Make a resend of the same edit harmless: if the stored value already equals the sent value,
   return 200 with the stored version (no audit row, no version bump).
5. If ETags are used later: strong validators only, expose `ETag` via CORS
   `Access-Control-Expose-Headers` and allow `If-Match` in `Access-Control-Allow-Headers`;
   gzip middleware must not weaken them.

Pitfalls
- Compare-in-Python-then-UPDATE re-creates the race.
- Silent last-write-wins on an approved / reviewed value is the real bug; per-field-type rules may
  differ (a note vs a status).

Sources
- https://www.dev-toolbox.tech/tools/http-status-codes/examples/http-409-vs-412-conflict-vs-precondition-failed
- https://matheuspalma.com/blog/optimistic-concurrency-http-apis-etags-if-match-and-conflict-design
- https://restfulapi.net/optimistic-concurrency-etag-if-match/
- https://iotools.cloud/journal/if-match-and-412-stop-lost-updates-with-optimistic-concurrency-over-http/

## 4. AG Grid (v34 in repo; docs read at v36.3) inline cell editing

Recommendations
1. Use `readOnlyEdit` + `onCellEditRequest`: the grid never mutates row data; the app saves, then
   applies the confirmed value with `api.applyTransaction({update})` (needs `getRowId` - the RFI id).
   This fits server-authoritative saves and rollback; plain `valueSetter` mutates data synchronously.
2. `editable` as a function per row/column (permission + archived + field type). Style editable cells
   (subtle affordance) so users can tell them apart from ACC (read-only) cells.
3. Keyboard (grid defaults, matches WAI-ARIA APG): Enter/F2 start, printable key starts and replaces,
   Escape cancels, Enter/Tab commit, Backspace clears (Windows; `enableCellEditingOnBackspace` on
   macOS). Keep these; do not override Enter for row-open on editable cells.
4. Row-click opens the review panel today: avoid conflicts with `suppressClickEdit` on editable
   columns + an explicit edit affordance, or keep double-click/Enter = edit and single click = select
   cell only on editable columns (row open via the RFI# cell or a dedicated button). Decide one rule
   and make it visible.
5. `stopEditingWhenCellsLoseFocus` so clicking a toolbar button commits rather than strands an editor.
6. Custom editors (person picker, select with archived options) as popup editors; they must trap and
   release focus correctly, close on Escape, and return focus to the cell.
7. Accessibility: AG Grid sets `role=grid`/`gridcell`; set `aria-readonly` on non-editable cells
   when the grid offers editing; screen readers may miss changes to the focused cell, so announce
   save results/conflicts via an `aria-live` region; test with virtualisation (DOM order). No
   keyboard trap in editors (WCAG 2.1.2).

Pitfalls
- With `readOnlyEdit`, forgetting to apply the update looks like "editing doesn't work".
- `onCellValueChanged` does not fire with `readOnlyEdit`; undo/redo needs immutable values.
- Grid version upgrade 34 -> 36 is on the later list: write against APIs present in both
  (`readOnlyEdit`, `cellEditRequest`, `startEditingCell`, `stopEditing(true)`).

Sources
- https://www.ag-grid.com/react-data-grid/cell-editing/
- https://www.ag-grid.com/react-data-grid/cell-editing-start-stop/
- https://www.ag-grid.com/react-data-grid/value-setters/
- https://www.ag-grid.com/react-data-grid/cell-editors/
- https://www.ag-grid.com/react-data-grid/undo-redo-edits/
- https://www.ag-grid.com/javascript-data-grid/accessibility/
- https://www.ag-grid.com/javascript-data-grid/keyboard-navigation/
- https://www.w3.org/WAI/ARIA/apg/patterns/grid/

## 5. Optimistic UI with rollback/retry (React 19)

Recommendations
1. Per-cell pending map in a reducer (keyed by rfiId+fieldId, with a client mutation id): states
   `saving`, `saved`, `failed(reason)`, `conflict(server value, who, when)`. `useOptimistic` rolls
   back implicitly when the transition ends, which loses the "failed, keep my draft, Retry" state -
   so use a reducer (or `useOptimistic` only for the display layer plus explicit error state).
2. Never leave an optimistic value looking saved: show Saving... -> Saved (brief), Not saved +
   Retry on failure; a failed draft stays visible and is never silently discarded (loud failures).
3. Conflict: show the other person's value with name/time, options "Keep theirs" / "Use mine"
   (re-send with the new version). Never auto-overwrite.
4. Serialize edits per cell (second edit waits for or supersedes the first); otherwise rollback
   targets the wrong base.
5. Validate before applying the optimistic value.
6. Warn before leaving the page while any cell is saving/failed (`beforeunload`).
7. Background refreshes (views/refresh, generation changes) must not overwrite a cell with a pending
   or failed local edit.

Pitfalls
- `useOptimistic` setters outside a transition warn and flash; unhandled rejections when the action
  throws.

Sources
- https://react.dev/reference/react/useOptimistic
- https://www.machinelearningx.com/reactjs/react-19-useoptimistic-rollback-error
- https://letsbuildsolutions.com/blog/web-engineering/implementing-optimistic-updates-in-react-mutation-strategies-rollback-patterns-and-server-reconciliation/
- https://www.saasui.design/blog/saas-inline-editing-ux-patterns
- https://github.com/ericthayer/solving-ux/pull/16
- https://pixso.net/articles/editable-table-row-ux/
- https://envydesign.jp/patterns/en/safe-edit-conflict/
- https://rv-grid.com/blog/build-collaborative-datagrid

## 6. People directory, soft-delete, reserved identifiers

Recommendations
1. Never delete people: `left_at` (firm level) and per-project `active` flag; assignments reference
   the person's surrogate id (never reused).
2. Initials reserved forever: a **full** unique index over all rows (not partial
   `WHERE active`) - drawDB: identifiers that were printed/exported must not be reissued. Fold case.
3. Do not add `left_at` to a unique key (NULLs are distinct: live duplicates slip through).
4. Pickers show active people by default; "Show inactive/former" for PM/Admin, audited; inactive
   people always render by name/initials (with a muted "former"/"inactive" cue) wherever referenced.
5. Person kinds: staff (sign-in, Entra upn), outside person (name, company, optional email),
   company/group (label + initials) - one table with a `kind`, same id space, so an assignment is one
   foreign key.
6. Employment status is personal data: kept in the DB only, never in git/fixtures; changes audited.
7. Erasure requests (if ever): anonymize in place (keep the row and id), never delete.

Pitfalls
- Restoring a person after the identifier was reused fails - which is why reuse is forbidden.
- Soft-deleted rows leaking into counts/pickers: filter centrally (one query helper).

Sources
- https://www.drawdb.app/blog/soft-delete-unique-constraint
- https://dev.to/tbson87/soft-delete-vs-archive-table-which-one-keeps-your-foreign-keys-working-2k4a
- https://www.phparch.com/2026/02/advanced-unique-index-patterns-for-soft-deletes-mysql-and-postgresql/
- https://news.ycombinator.com/item?id=23008227

## 7. FastAPI PATCH with versions; audit in the same transaction

Recommendations
1. Request model with explicit optional fields; `model_dump(exclude_unset=True)` so omitted fields
   are not written as None. For a cell edit prefer a narrow body: `{value, expected_version}`
   (`value: null` = clear, distinct from "not sent").
2. Whitelist writable fields/columns server-side (never build SQL from client keys).
3. In one transaction: permission check (`project_access("edit_internal")` style), versioned
   UPDATE/INSERT, audit row (`_audit` with old value, new value, version, field label), generation
   bump - commit together or not at all (as the repo's other write routes do).
4. Return the stored value + new version + updated_by/at; on conflict 409 with the current one.
5. Rate/size limits on text values; reject unknown fields with 422.

Pitfalls
- Audit written after commit (or in a separate pool connection) can be lost or written for a
  rolled-back change.
- Audit detail must use labels/names, not ids, when shown in the UI.

Sources
- https://fastapi.tiangolo.com/tutorial/body-updates/
- https://oneuptime.com/blog/post/2026-01-27-rest-api-patch-partial-updates/view
- https://github.com/fastapi/fastapi/discussions/8258

## 8. Feature retirement (legacy increment mode), expand-contract

Recommendations
1. Expand -> migrate -> contract, each its own release; the contract (deleting `fieldList.json`
   path, legacy axes) only after every project is off the legacy path and old code is no longer
   deployed (rolling App Service restarts can run old and new side by side briefly).
2. Single routing point for the mode switch (the per-project `conditions_mode` /
   `FIELD_CATALOG_SOURCE`); no scattered checks.
3. Retire one axis at a time (catalog first), each gated by the existing proof tools
   (`snapshot_cli prove --axis catalog|conditions`, `moves`, `gate`) on a refreshed local copy.
4. Rollback must stay possible until the contract step: keep the legacy path authoritative-capable
   (rollback config mirror) until then; once contracted, rollback = redeploy + restore.
5. New projects start in the target mode (conditions) so the legacy population only shrinks.
6. Set a removal ticket the day the last project switches; a half-finished retirement (two paths
   forever) is the common failure.
7. Migrations stay expand-only (lint after 16); dropping legacy config keys is data cleanup in the
   contract release, never in the same release as the code switch.

Pitfalls
- Data written only by the new path is lost on rollback unless the legacy path can read it.
- Deleting code before a full business cycle on the new path (here: a full nightly sync + a week of
  use).

Sources
- https://www.tim-wellhausen.de/papers/ExpandAndContract/ExpandAndContract.html
- https://www.prisma.io/dataguide/types/relational/expand-and-contract-pattern
- https://www.bigiron.cc/guides/zero-downtime-schema-migrations-the-expand-contract-pattern
- https://stevekinney.com/courses/enterprise-ui/strangler-fig-introduction
- https://www.featureflow.com/blog/feature-flags-strangler-fig-refactor
- https://thecodeforge.io/system-design/strangler-fig-pattern/
