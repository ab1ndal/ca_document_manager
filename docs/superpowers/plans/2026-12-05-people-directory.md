# People Directory (NYA firm list from Microsoft Entra) + Person Column Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

Date: 2026-12-05, **revision 1: 2026-12-06 (firm list first, user decision 2026-12-05)**.
Status (revision 3, 2026-12-06): the review council's round-1 findings are applied in the binding
"Revision 2" section and round 2's in "Revision 3" (which wins over Revision 2); read both before
any task. Earlier status: the hardened parts
of rounds 0 - converge r4.2 are kept (Tasks 1, 5, 5b, 7, 9, 9b, 9c and the
hardening logs, each with a short binding "Revision deltas" block in front); the firm-list parts
(Tasks 0, 1b, 2, 2b, 3, 4, 6, 8, 8b, 10, the UI/UX pass, rollout, questions Q13-Q24) are new and not
yet through the review council. The earlier project-first text is kept in **Appendix S (superseded,
not to be built)** for the reasoning it holds.
Builds on: `docs/superpowers/specs/2026-12-04-internal-columns-design.md` ("Phase 2"),
`docs/superpowers/plans/2026-12-04-internal-columns.md` (phase 1, merged into `release/next2`),
`docs/superpowers/plans/2026-12-05-response-dashboard.md` and `2026-12-05-admin-portal.md` (both
merged into `release/next2`).

## Revision 1 (2026-12-06): what changed and why (read first)

User decision 2026-12-05: *"We will have an imported NYA employee list (active/inactive) for the firm
and then for each project we can assign people if they are active/inactive for the project."* The list
comes from **Microsoft Entra** (Microsoft Graph); the user prunes it **once** at the start; after that
the **app's firm list is the master** (active / inactive at the firm). Projects assign people **from
the firm list**, active / inactive **per project**. Outside (non-NYA) people and companies stay
project-level.

| Topic | Earlier plan (project first, superseded) | This revision (firm list first) |
|---|---|---|
| Master list of NYA staff | none; each project's `project_members` | `firm_people` (one row per NYA person; Entra object id, UPN, email, name, initials, firm status, review state) |
| Where staff come from | a PM types an email on the setup page | one-time Entra import (Graph, or the Entra admin center's "Download users" CSV), then a daily refresh; Admins prune once; PMs pick from the list |
| New hires | appear when a PM invites them | appear in the firm list as **"Not yet reviewed"**; never added to any project automatically |
| Disabled / deleted Entra accounts | n/a | flagged ("Entra account disabled", "Not in Entra any more"); never deleted; firm status changes only by an Admin |
| Firm statuses | `firm_people.left_at` only, keyed by email | `firm_status` = `active` / `inactive` (at NYA, e.g. on leave) / `left` (left the company) |
| Project assignment | directory row kind `member` linked by `member_user_key` | directory row kind `staff` linked to `firm_people.id`; `project_members` keeps sign-in role and gains `firm_person_id` |
| Initials | unique per project, reserved forever | **firm initials** (one per NYA person, unique firm-wide, reserved forever) + per-project reservations (outside people, companies, and the rare project-only override); every value still names exactly one person in a project |
| Firm admin UI | a "firm people sheet" inside Project setup | Admin portal **People** tab (`?page=admin&tab=people`): import, review queue, statuses, refresh state |
| Admin portal People tab (admin plan §2.6, `GET /api/admin/members`, `PeopleAcrossProjects.jsx`) | built here as specified there | **superseded** by the firm People tab (Task 8b), which lists each person's projects |

Kept unchanged in substance: never delete people; initials reserved forever; "Remove member" becomes
"Mark inactive"; the Person column (ordered team, first = lead; Q9), its overlay, picker, Text ->
Person convert, the INC 3 log "Engr", the tally strip and the dashboard's per-engineer hand-over; no
ids in the UI; loud failures; the deploy-skew fallbacks.

**Goal:** One NYA firm list (imported from Microsoft Entra, pruned once by an Admin, then kept as the
app's master with active / inactive / left statuses and a daily Entra refresh that only flags
changes), per-project assignment of firm people (active / inactive per project) plus project-level
outside people and companies, initials unique and reserved forever, "Mark inactive" instead of
"Remove", a read route for pickers, and the **Person** internal-column type ("Engr" = a project-scope
Person column, an ordered team, first = lead) with a picker that hides inactive / former people unless
a PM/Admin asks (audited), exported as name + initials, feeding the INC 3 log "Engr", the Engr tally
strip and the response dashboard's per-engineer table.

**Architecture:** One expand-only migration (**25**; 21 was reserved, but 22-24 (submittals, cell
locks) merged first, so Task 0 took the next free number) adds `firm_people` (the master), `firm_initials` (firm-wide reservations, primary key =
the reservation), `firm_directory_sync` (one row: the refresh lease and last result, so two app
instances never refresh at once), `directory_people` (per project: kind `staff` -> `firm_people.id`,
or `outside_person` / `company` with their own name and initials), `directory_initials` (per-project
reservations, primary key = the reservation) and `project_members.firm_person_id` (nullable link). A
data step builds the firm list from today's `project_members` (so the app works before any Entra
import) and reserves every existing member's initials. A pure module (`backend/entra_people.py`) turns
Graph users or the Entra CSV into a refresh plan; a small Graph client (`backend/entra_directory.py`,
`requests` + the existing `azure-identity` credential, no new dependency) lists users with
`$select`/`$top=999` (no `$filter`; guests dropped client-side, R2.3) and follows a validated
`@odata.nextLink` (R2.8); a refresher applies
the plan idempotently under a lease row, daily and on an Admin's "Refresh now". Access
(`member_access`) learns project-inactive, firm-inactive and left in the same single query it runs
today. Person values stay JSON arrays of per-project directory ids in `internal_values` (no schema
change), resolved per response through one `internalPeople` map. None of the new tables is a
`view_generation` input. Nothing here reads ACC: ACC is one RFI source of several (Procore, email /
PDF, Excel logs), and the firm list and Person values are source-independent.

**Tech Stack:** FastAPI, psycopg 3 / Postgres, `requests`, `azure-identity` (`DefaultAzureCredential`:
managed identity on Azure, Azure CLI locally), pytest (+ `tests/fakes.py` InMemoryStore, contract tests
in `tests/test_store_contract.py`), React 19 + AG Grid + shadcn/ui + ExcelJS, vitest.

---

## Consistency pass (revision 1, 2026-12-06; binding; supersedes the 2026-12-05 pass in Appendix S)

- **State of `release/next2` at revision time** (worktree
  `C:/Users/abindal/Documents/00_Python/CA_document_manager/.claude/worktrees/release-next2`, head
  `f5c8211` "Merge feat/user-answers"): stages 1-6 are merged: `db.MIGRATIONS` ends at **20** (17
  audit append-only, 18 internal columns, 19 `sync_runs`, 20 audit search); `backend/nya_ball.py`,
  `backend/dashboard.py`, `backend/dashboard_metrics.py`, `backend/app_dashboard.py`,
  `backend/app_admin.py`, `backend/admin_portal.py`, `backend/app_internal.py`,
  `backend/internal_columns.py` (`TYPES` holds `"person"`, `AVAILABLE_TYPES = TYPES[:-1]` refuses it),
  `backend/internal_overlay.py`, `backend/log_layouts.py` exist; `Store.internal_stamp`,
  `Store.internal_column_values`, `Store.conditions_since` exist in `backend/pg_store.py`. So the
  "built before this plan" items of the earlier pass are all present; Task 0 re-checks them by symbol.
- **One integration branch: `release/next2`.** This plan's branch `feat/people-directory` is cut from
  its latest head (or from `main`, if `release/next2` has merged to `main` by then) and merges back
  into it. PRs to `main` are user steps.
- **Migration numbers (Task 0 deviation, 2026-12-06, orchestrator):** 25 = this plan. The branch was
  cut from `release/next2` after submittals (22, 23) and cell locks (24) merged; 21 stays an unused gap
  (the `db.MIGRATIONS` comment "21: reserved ..." is replaced by a note pointing at 25), and this plan
  **appends** `(25, ...)` after `(24, ...)`. Every "21" below that names this plan's migration reads 25
  (the hardening logs keep their history).
  **Lock / presence tables** (the per-cell edit lock + live push plan, TODO answer 25) take the next
  free number **after** the submittals plan's: **23** (`2026-12-06-cell-lock-live-updates.md`, `_MIGRATION_CELL_LOCKS`). **This plan adds no lock or presence
  table** (checked in Task 0 Step 2: the cell-lock table is migration 24, `_MIGRATION_CELL_LOCKS`).
- **Advisory lock classes:** 1 = RFI sync (session), 3 = initials (xact), 4 = submittal sync (submittals
  plan). This plan claims **no new class**: firm-wide initials use class 3 with the key
  `_lock_key("#firm")` (`#` cannot occur in a project id, `store.PROJECT_ID_RE =
  ^[a-z0-9][a-z0-9-]{1,39}$`), and the Entra refresh uses a lease row (`firm_directory_sync`), not an
  advisory lock. The submittals plan's line "the people-directory plan claims no new class" stays true.
- **Hot files** (`backend/db.py`, `backend/pg_store.py`, `backend/store.py`, `tests/fakes.py`,
  `tests/test_store_contract.py`) are shared with the submittals plan: whichever plan starts its hot
  tasks first finishes them (merged into `release/next2`) before the other starts its own. Inside this
  plan: Tasks 2, 3, 5 (its [HOT] step), 5b (store part) and 9b (its store step) run one after the
  other, never in parallel with anything touching those files.
- **Live and deploy:** no live database, deploy, merge to `main`, Azure setting change or Graph
  permission grant without the user. The Graph permission is an IT / user step (Task 10 Step 5); until
  it exists the app works from the firm list the migration builds plus the CSV import.
- **Scale-out:** one Azure App Service instance today; every part works with several: the refresh is
  claimed through a compare-and-set lease row (one run at a time across instances), every refresh
  write is idempotent (insert `ON CONFLICT DO NOTHING ... RETURNING`, updates guarded by `IS DISTINCT
  FROM`, so a second instance writes nothing and audits nothing twice), access is read from Postgres on
  every request (`member_access`, one statement; no per-process cache of statuses, so a "left" mark
  applies on the next request on every instance), and the frontend keeps the directory in memory only.
- **ACC is one source:** nothing in this plan calls ACC or reads the ACC `people` table (the ACC user
  id -> name lookup, a view input, untouched). Person values are directory ids, independent of where
  an RFI came from; a later Procore / email / Excel intake maps its names to directory people through
  `people_directory.match_person_text` / `match_person_cell` (Task 1).

**Execution order (one task at a time unless marked parallel-safe):**
Task 0 -> 1 -> 1b (parallel-safe with 1: pure, own files) -> 2 [HOT] -> 3 [HOT] -> 2b -> 4 -> 5 ([HOT]
step) -> 5b ([HOT] store part) -> 6 -> 7 -> 8 -> 8b -> 9 -> 9b ([HOT] store step first) -> 9c -> 10.
Task numbers of the kept tasks are unchanged so cross-plan references ("people-directory Task 9b")
stay valid.

## Revision 2 (2026-12-06, review council round 1): binding deltas (read before every task)

Four reviews (correctness / data model / concurrency; security / access / privacy; UI/UX and
accessibility; ops / Azure / failure modes) checked revision 1 against `release/next2` `f5c8211`.
Every blocker and major finding, and the cheap minors, are applied here. **Where this section and a
task's text differ, this section wins** (each affected task carries a one-line pointer). Finding ids
(`C` correctness, `S` security, `U` UI/UX, `O` ops) are listed in the Hardening log (revision 2).

### R2.0 Task 0 additions (Step 0 gates)

- **Step 2 (migration ids by name, C20):** besides the version list, run
  `grep -n "_MIGRATION_CELL_LOCKS\|_MIGRATION_SUBMITTALS" backend/db.py` and record which constant holds
  22 / 23. Found at Task 0 (2026-12-06): 22 = `_MIGRATION_SUBMITTALS`, 23 =
  `_MIGRATION_SUBMITTAL_FILES_ATTEMPTS`, 24 = `_MIGRATION_CELL_LOCKS`; this plan takes **25**
  (`_MIGRATION_PEOPLE_DIRECTORY`, appended; orchestrator deviation) and adds **no** lock / presence
  table.
- **Step 9 (new, read-only, on `cadocmgr_dev` after a fresh `scripts/local_db_refresh.py`; live only with
  the user's OK and `SET default_transaction_read_only = on`):** the backfill-risk counts, recorded in
  the commit message:
  ```sql
  -- C1/O1: oid-less member rows whose email belongs to a person who signed in on another project
  SELECT count(*) FROM project_members m
  WHERE m.entra_oid IS NULL
    AND EXISTS (SELECT 1 FROM project_members o WHERE o.user_key = m.user_key AND o.entra_oid IS NOT NULL);
  -- O1(c): one email with two different oids (account re-created)
  SELECT count(*) FROM (SELECT user_key FROM project_members WHERE entra_oid IS NOT NULL
                        GROUP BY user_key HAVING count(DISTINCT lower(entra_oid)) > 1) x;
  -- C14: legacy initials that firm / project reservations cannot hold
  SELECT count(*) FILTER (WHERE char_length(initials) > 4 OR initials !~ '^[A-Za-z0-9]+$') AS not_firm,
         count(*) FILTER (WHERE char_length(initials) > 8) AS too_long
  FROM project_members WHERE initials IS NOT NULL AND initials <> '';
  ```
  Non-zero counts are expected and handled by R2.2; they are recorded so the backfill fixtures mirror
  real shapes (numbers only in the commit message, never emails).
- **Step 10 (new, O12, read-only):** the migrating role can alter the referenced tables:
  `SELECT tablename, tableowner FROM pg_tables WHERE tablename IN ('project_members','projects');` then
  `SELECT pg_has_role(current_user, '<owner from the first query>', 'MEMBER');` on `cadocmgr_dev` (as
  `cadocmgr_app`) and, with the user's OK, read-only on live (as the owner role:
  `SELECT pg_has_role('<the app identity's role>', 'cadocmgr_owner', 'MEMBER')`). Migrations 17-20
  already altered tables, so this is expected to pass; `false` -> stop and report (migration 25 would
  fail on every attempt, the same outage as C1).
- **Step 11 (new, O5 / S6, read-only, user's OK):** which identity the API runs as:
  `MSYS_NO_PATHCONV=1 az webapp identity show -g projectfinder -n nya-cadocmgr-api` (system-assigned
  `principalId`, any `userAssignedIdentities`) and
  `MSYS_NO_PATHCONV=1 az webapp config appsettings list -g projectfinder -n nya-cadocmgr-api --query "[?starts_with(name,'AZURE_')].name"`
  (names only, never values). A user-assigned identity, or any `AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET`
  / `AZURE_TENANT_ID` setting -> stop and report (the Graph grant in Task 10 Step 5 and
  `GraphDirectory`'s credential, R2.8, must name the same identity).
- `poetry.lock` holds `azure-identity` 1.27.0 (checked at revision 2); no dependency change.

### R2.1 Migration 25 schema additions (Task 2; expand-only, all inside the new tables)

- `firm_people` gains:
  - `oid_source text CHECK (oid_source IN ('graph', 'csv', 'token', 'member'))` with
    `CHECK ((entra_oid IS NULL) = (oid_source IS NULL))` (S9: where the object id came from; the
    backfill writes `member`);
  - `link_candidate_oid text CHECK (link_candidate_oid = lower(link_candidate_oid))` and
    `link_blocked boolean NOT NULL DEFAULT false` (S3 / C3a: a possible UPN re-use waiting for an
    Admin's "Same person / New person", R2.3; never shown).
- Initials invariants enforced by the database (C13):
  ```sql
  CREATE UNIQUE INDEX firm_initials_holder ON firm_initials (firm_person_id, initials);
  ALTER TABLE firm_people ADD FOREIGN KEY (id, initials)
      REFERENCES firm_initials (firm_person_id, initials) DEFERRABLE INITIALLY DEFERRED;
  CREATE UNIQUE INDEX directory_initials_holder ON directory_initials (project_id, person_id, initials);
  ALTER TABLE directory_people ADD FOREIGN KEY (project_id, id, initials)
      REFERENCES directory_initials (project_id, person_id, initials) DEFERRABLE INITIALLY DEFERRED;
  ```
  (How a clash is stored under these FKs: R3.3.) Deferred because the tables reference each other; NULL initials skip the checks (MATCH SIMPLE). A
  code bug that shows unreserved initials now fails the commit. The backfill satisfies them: firm
  initials are copied from `firm_initials`, and every override value is reserved for its own row in
  the same transaction (members of one project cannot share initials: migration 7's unique index).
  Contract test `test_initials_fk_refuses_unreserved_value` (Postgres).
- `firm_directory_sync` keeps its seed `INSERT`, but no code depends on the row existing (R2.4, O2).
- `DATA_TABLES` (C15; revision 1 misstated it: `project_members` comes **after** `projects` in
  `db.py:775-780`): **no order requirement** (`truncate_all` empties every table of the schema in one
  `TRUNCATE` statement; the existing `highlight_rules < projects` assert stays as it is). The five new
  tables are appended at the end: `..., "sync_runs", <submittals / cell-lock tables if they merged
  first>, "firm_people", "firm_initials", "firm_directory_sync", "directory_people",
  "directory_initials")`. `test_migration_25_is_additive` asserts membership only (revision 1's order
  asserts are dropped).

### R2.2 Migration 25 data steps (Task 2; C1 / O1 blocker, C14)

Replaces the link `UPDATE`, the firm initials filter and the check of the Task 2 text:

```sql
-- by oid (unchanged)
UPDATE project_members m SET firm_person_id = f.id
FROM firm_people f
WHERE m.firm_person_id IS NULL AND m.entra_oid IS NOT NULL AND f.entra_oid = lower(m.entra_oid);
-- oid-less member rows by email to ANY firm person with that UPN / email, with or without an oid
-- (our own invites; the UPN-re-use rule belongs to sign-in and refresh, not to this backfill).
-- Deterministic pick: a signed-in row first, newest, then id.
UPDATE project_members m SET firm_person_id = c.id
FROM project_members m2
CROSS JOIN LATERAL (
    SELECT f.id FROM firm_people f
    WHERE f.upn = m2.user_key OR f.email = m2.user_key
    ORDER BY (f.entra_oid IS NOT NULL) DESC, f.created_at DESC, f.id
    LIMIT 1) c
WHERE m2.project_id = m.project_id AND m2.user_key = m.user_key
  AND m.entra_oid IS NULL AND m.firm_person_id IS NULL;
```
("Signed in to A, invited only to B": row B now links to the firm person made from row A. The
`LATERAL ... LIMIT 1` makes the choice deterministic; a plain `UPDATE ... FROM` with several matches
picks an arbitrary one.)

(Reservation / override order of the backfill and clash storage: R3.2 / R3.3.) Firm initials: the inner `SELECT` adds `AND char_length(initials) <= 4 AND initials ~
'^[A-Za-z0-9]+$'` (C14). Other values stay project-only overrides; the override and reservation inserts
add `AND char_length(m.initials) <= 8`. A value over 8 characters is neither an override nor reserved
(counted below); the setup page shows that member under "Initials needed".

**`_CHECK_PEOPLE_BACKFILL` no longer raises (O1b):** a data anomaly must not become an outage
(`DbState` would retry forever, every authed route answering 503, migrations 22/23 blocked behind it).
The DO block becomes `RAISE NOTICE 'migration 25: % members not linked, % without directory row, %
initials not reserved', ...` with the three counts. The same counts are computed live by one read-only
statement for `/api/admin/health.peopleBackfillGaps {unlinked, noDirectoryRow, initialsNotReserved}`
(cached 60 s; not a view input); non-zero shows a line on the Admin portal Server tab ("N project
members aren't linked to the NYA list yet. They're linked when they sign in or when someone opens the
project's People list."). `_ensure_member_rows` (Task 3, R2.5) heals them on the next read.

Backfill tests (`test_migration_25_check_raises_on_foreign_reservation` is replaced):
- `test_migration_25_backfill_people` adds **"signed in to A, invited only to B, same email"** (one
  firm person, both rows linked), **"one email with two oids (account re-created) plus an invited-only
  row"** (two firm people; the invited row linked to the newer signed-in one), a member with initials
  of 5-8 characters (project override, no firm initials) and one with 10 (not reserved, counted).
- `test_migration_25_reports_gaps_without_failing` (Postgres: a planted foreign reservation and an
  unlinkable row -> the migration commits, the health counts show them).
- **Gate before merge (O1d; Task 10 Step 3 and Rollout step 1):** run the branch's backend against a
  freshly refreshed `cadocmgr_dev` (`poetry run python scripts/local_db_refresh.py --yes`, then
  `poetry run python -m backend.main`), assert `SELECT max(version) FROM schema_migrations` >= 25 and
  `/api/health` ready, and record the three gap counts.

### R2.3 Identity matching and UPN re-use (Tasks 1b, 2, 3, 4; C2, C3, C10, C11, S3, S9)

- **`find_firm_person` has two modes (C2):**
  - with an oid (sign-in): oid match first; else UPN / email match **only among rows with no oid** that
    are not `left`, not `excluded` and not `link_blocked`;
  - with `oid=""` (old `POST /members`, `projects_cli`, `people_cli import` / `reserve-from-audit`,
    the heal of an invite written by old code): UPN / email match among **all** rows; several -> prefer
    `firm_status <> 'left'`, then `entra_state <> 'missing'`; still several -> None + WARNING
    `ambiguous_firm_match` (counts only).
  Tests `test_find_firm_person_email_only_matches_row_with_oid`,
  `test_post_members_signed_in_employee_assigns` (old route, PM, someone who signed in elsewhere ->
  201, not `not_in_firm_list`), `test_add_firm_person_manual_finds_signed_in_person` (->
  `person_exists`), `test_heal_links_old_invite_to_signed_in_person` (no second firm person).
- **`plan_refresh` linking (C3a, S3, C10):** an Entra user without an oid match links by UPN / mail only
  to a stored row that has no oid **and** is not `left`, not `excluded`, not `link_blocked`:
  - the only candidate is `left` or `excluded` -> the user goes to `adds` with warning `upn_reused`
    (the new row is "To review"; Task 8b shows "Same email as an earlier entry (Left NYA / Not NYA
    staff)"); the old row is never touched;
  - the candidate qualifies but the Entra user's `createdDateTime` is more than 1 day after the row's
    `created_at` (both known) -> `ambiguous`, warning `upn_reused_candidate`; the apply writes
    `link_candidate_oid` on the row (guarded `IS DISTINCT FROM`, no `version` bump) and adds nothing.
    Task 8b lists it under the chip "Check: same person?" with **Same person** (store
    `resolve_firm_link(id, "same", *, expected_version, by)`: `entra_oid = link_candidate_oid`,
    `oid_source 'graph'`, candidate cleared, audit `firm_person_linked {person}`) and **New person**
    (`link_blocked = true`, candidate cleared, audit `firm_person_link_refused {person}`; the next
    refresh adds the Entra user as a new "To review" row). Route `POST /api/firm/people/{id}/link
    {version, decision: "same" | "new"}` (Admin). Without a decision nothing is linked or added for
    that user (the warning repeats in each run's counts);
  - one stored row claimed by two Entra users (UPN of one, mail of the other) -> `ambiguous` for all of
    them, warning `ambiguous_link` (C10).
  Tests `test_plan_never_links_new_oid_to_left_row`, `test_plan_upn_reuse_after_left_is_ambiguous`
  (left / excluded row -> `adds` + `upn_reused`), `test_plan_link_refused_when_entra_created_after_row`,
  `test_plan_row_claimed_twice_is_ambiguous`, `test_resolve_firm_link_same_and_new`.
- **CSV never links (S9):** a CSV import adds new rows (`oid_source 'csv'`) and updates rows already
  matched by oid. A CSV user whose UPN / mail matches a stored row without an oid is neither linked nor
  added (`skipped.matches_unlinked_row`, worded "12 people in the file match people already in the list
  who haven't signed in yet. They're linked when they sign in or at the next Entra refresh.").
  `parse_users_csv` refuses a non-GUID object id per row (`skipped.bad_object_id`). A sign-in whose
  token oid differs from a row with `oid_source 'csv'` and the same UPN, while no row holds the token
  oid, re-links that row (`oid_source 'token'`, audit `firm_person_relinked {person}`, WARNING); a
  Graph refresh does the same for a `csv` row whose oid is absent from a **complete** list while a
  listed user has its UPN (`relinks` in the plan). Rows linked by Graph, token or the backfill are never
  re-linked. Tests `test_csv_never_links_existing_row`, `test_sign_in_relinks_csv_oid`.
- **Assignment ids (C3b; key rule superseded by R3.4):** the backfill and the heal keep the deterministic ids (`member_person_id`,
  `firm_backfill_id`). New assignments use `secrets.token_hex(6)` for the directory id (one retry in a
  savepoint on a PK clash). `project_members.user_key` = the UPN (else email) unless a row of
  **another** firm person already holds that key in the project (a former holder of a re-used UPN);
  then `"oid:" || entra_oid`, or `"fp:" || firm_person_id` while the person has no oid. Test
  `test_assign_reused_upn_on_project_of_former_holder`.
- **[Superseded by R3.1 / R3.4]** **Sign-in never matches another person's old invite (C3c, S3):** in `member_access` and `firm_left`,
  an email-matched `project_members` row or firm row is ignored when its linked firm person has an oid
  different from the token's; the member match also accepts a row whose `firm_person_id` is the firm
  person matched by the token's oid (covers `oid:` / `fp:` keys). Still one statement. Tests
  `test_new_hire_not_refused_by_former_invite_row`, `test_member_access_matches_fp_key`.
- **Graph query (C11; O7 proposed `or userType eq null`, this wins because it also removes the 400
  risk):** no `$filter`: `GET /v1.0/users?$select=...&$top=999` (one or two pages for NYA). Guests are
  filtered only in `from_graph` (`userType == "Guest"` or `#ext#` in the UPN); a null `userType` counts
  as a member. `GRAPH_FILTER` is removed; tests `test_first_url_has_select_top_no_filter` and a fixture
  user with `userType: null` kept as a member. Rooms and shared mailboxes still arrive "To review" with
  suggestions.

### R2.4 Refresh lease, fencing, deadline, loop (Tasks 2, 2b; C6, C7, C9, C12, C17a, O2, O3, O4, O8-O11)

- **Claim is an upsert (O2):** `claim_firm_refresh` = `INSERT INTO firm_directory_sync (id,
  lease_holder, lease_until, last_trigger, last_started_at) VALUES (1, %s, now() + make_interval(secs
  => %s), %s, now()) ON CONFLICT (id) DO UPDATE SET lease_holder = EXCLUDED.lease_holder, lease_until =
  EXCLUDED.lease_until, last_trigger = EXCLUDED.last_trigger, last_started_at = now() WHERE
  firm_directory_sync.lease_until IS NULL OR firm_directory_sync.lease_until < now() RETURNING 1`.
  `firm_refresh_state()` treats a missing row as "never ran". Test `test_claim_after_truncate_works`.
- **Short lease renewed per page (O4b, C7):** `lease_seconds` default 120;
  `renew_firm_refresh(holder, lease_seconds=120) -> bool` (`UPDATE ... SET lease_until = now() + ...
  WHERE id = 1 AND lease_holder = %s AND lease_until > now() RETURNING 1`) after every Graph page and
  just before the apply; False -> stop with `lease_lost`, nothing applied. A run killed by an App
  Service restart blocks "Refresh now" for at most 2 minutes.
- **Total deadline (C7, O4a):** `list_users(..., deadline_s=240)`; a sleep or request that would pass
  the deadline -> `GraphError("graph_timeout")` (banner: "Microsoft Entra didn't answer in time ...",
  same sentence family as `graph_throttled`). Per-request timeout `(5, 30)` and the 60 s `Retry-After`
  cap stay.
- **Fenced apply (C7, O4c):** `apply_firm_refresh(plan, *, holder, source, by)` begins with `SELECT 1
  FROM firm_directory_sync WHERE id = 1 AND lease_holder = %s AND lease_until > now() FOR UPDATE`; no row
  -> roll back and return `{"status": "lease_lost"}`; the run then records a `warning` with code
  `lease_lost` through `record_firm_refresh_outcome(status, error)` (writes `last_*` without the holder
  check, never touches the lease). The writes themselves live in an internal `_apply_plan(conn, plan,
  ...)`. `run_csv` uses the same path. Tests `test_apply_refused_after_lease_lost`,
  `test_lease_renewed_per_page`, `test_graph_deadline_raises_graph_timeout`.
- **Row order and `version` (C12):** `_apply_plan` and `set_firm_review` lock / update firm rows sorted
  by `id`. The refresh **never bumps `firm_people.version`**: it writes only Entra-owned fields, Entra
  state, `entra_seen_at` and `link_candidate_oid`, none of which an Admin edits, so the daily refresh
  never stales an Admin's open review. Test `test_review_after_refresh_still_succeeds`.
- **Set-based quiet path (O9):** `entra_seen_at` moves with one `UPDATE firm_people f SET entra_seen_at
  = now() FROM unnest(%s::text[]) o(oid) WHERE f.entra_oid = o.oid AND (f.entra_seen_at IS NULL OR
  f.entra_seen_at < %s)` (Pacific midnight); field updates and audit rows use `executemany`. Timing test
  `test_apply_refresh_quiet_500_users_under_300ms` (`-m timing`, alone, full PG prefix, `-rs`).
- **Adds (C8, C9; R3.5: the whole `_apply_plan` takes the firm lock first):** the add path takes the firm advisory lock (class 3, `#firm`) first; each add runs
  in a nested `with conn.transaction():` savepoint so an `id` PK clash retries once without aborting
  the refresh.
- **`test_two_appliers_one_set_of_writes` (C6, O3):** two connections run `_apply_plan` (the fence is a
  separate first step, so the test exercises idempotence directly); the barrier sits **after both have
  read and planned, before the first write** (never before commit: applier 2 would block on applier
  1's unique-index entry and never reach the barrier, a Python-side wait Postgres cannot detect). Both
  commit freely; both connections `SET lock_timeout = '10s'`; barrier and joins time out at 20 s and
  fail the test. Asserts one row per person and one audit row per change. A second test,
  `test_two_fenced_appliers_one_applies`, runs the full `apply_firm_refresh` with two holders: exactly
  one applies, the other returns `lease_lost`.
- **Loop (C17a, O10):** `FirmRefreshLoop` owns `self._stop = threading.Event()`, waits with
  `self._stop.wait(every)`; `stop()` sets it and is called in the lifespan `finally` next to
  `scheduler.stop()`. Each tick first checks `app.state.db.ready` and skips (DEBUG log, no store call)
  until migrations succeeded, as `_prewarm_at_startup` (`app.py:293`) does. Tests
  `test_loop_stops_promptly`, `test_loop_skips_until_db_ready`.
- **CSV confirm re-plans (O11):** with `confirm`, `run_csv` claims the lease, re-plans from the uploaded
  bytes and the current rows, applies that plan and returns `{preview, applied}`; the UI says when they
  differ ("The list changed since you checked the file: 2 new instead of 3.").
- **Staleness alert (O8):** `/api/admin/health.firmDirectory.stale` = true when `source == "graph"` and
  `lastSuccessAt` is missing or older than 36 h; the People tab banner: "The NYA list hasn't been
  refreshed from Microsoft Entra since <time>." One structured INFO line per run:
  `firm_refresh status=<code> trigger=<t> pages=<n> adds=<n> links=<n> updates=<n> missing=<n> ms=<n>`
  (numbers and codes only). Both documented in `docs/runbooks/observability.md`, added to Task 10's
  Files.

### R2.5 Locks and races (Tasks 2, 3; C4, C5, C8)

- **One lock helper (C5):** `_lock_people(conn, project_ids: Iterable[str])` takes the firm initials lock
  (class 3, `#firm`), then the project initials locks in sorted project id order. Every path that reads
  initials for a decision or writes people goes through it: the sign-in name / initials fill in
  `member_access`, the `list_directory` heal, `_ensure_member_rows`, `assign_firm_person`,
  `set_firm_person`, `set_firm_review`, `set_firm_status`, `add_firm_person_manual`,
  `resolve_firm_link`, `_apply_plan` (R3.5), directory writes, `set_member_initials`, `fill_member_name`, the refresh's add
  path. `_lock_initials` is called only inside `_lock_people`; grep test
  `test_lock_initials_only_in_lock_people`. The sign-in fill joins
  `test_lock_order_no_deadlock_initials_and_assignment` (three threads: sign-in fill, firm initials
  change, assignment -> all finish, no `DeadlockDetected`).
- **Assign vs leave out / mark (C4):** under `_lock_people`, `assign_firm_person` runs `SELECT ... FROM
  firm_people WHERE id = %s FOR UPDATE` and re-checks `review_state` and `firm_status`;
  `set_firm_review` and `set_firm_status` lock their rows `FOR UPDATE ... ORDER BY id` before checking
  assignments (the FK check's `FOR KEY SHARE` does not conflict with `FOR NO KEY UPDATE`, so revision 1
  could commit both). Postgres test `test_leave_out_and_assign_race_one_refused` (barrier, `lock_timeout`
  10 s, join timeouts).
- **Creation under the firm lock (C8):** `add_firm_person_manual`, `_ensure_member_rows` creation and the
  refresh's add path take the firm lock; heal inserts use `ON CONFLICT (entra_oid) WHERE entra_oid IS
  NOT NULL DO NOTHING` and re-select. Test `test_concurrent_manual_adds_one_row`.

### R2.6 Initials rule relaxed (C18; Global Constraints "Initials", Tasks 2, 3, 5b)

Replaces "New outside / company initials are never a value in `firm_initials`; new firm initials are
never a value in any project's `directory_initials` held by another person". The invariant stays **one
person per value per project, reserved forever there**, plus **one firm person per firm initials**:
- outside person / company initials are checked against that project's `directory_initials` only;
- new firm initials are checked against `firm_initials` and the `directory_initials` of the projects
  where the person has a staff row **without** an override (held there by someone else: typed value ->
  `initials_taken` naming holder and project; derived value -> skipped to the next candidate);
- assigning a firm person to a project where their firm initials are held by someone else uses the
  existing project-only override path.
Test changes: `test_firm_initials_refused_when_held_in_a_project` applies only when the person is on
that project (new `test_firm_initials_allowed_when_held_in_unrelated_project`);
`test_firm_and_outside_initials_never_collide_concurrently` keeps the firm person on that project;
`add_directory_person`'s `taken` = this project's `directory_initials` only. Converted logs (Task 5b):
outside people keep the initials the log printed unless the project already holds them. The stricter
firm-wide rule is **Q25** for the user.

### R2.7 Access, "left", privacy (Tasks 2, 3, 4, 7; C16, S1, S2, S4, S5, S8, S10, S11)

- **Left check deny-by-default (S2):** `require_user` itself refuses a firm-`left` user (403
  `left_company`). To keep one statement per request, on routes whose path starts with
  `/api/projects/{pid}` the check is deferred to `project_access`, whose `member_access` already returns
  `left` (kept on `request.state.left`). `require_active_user` is not built. Tests:
  `test_every_api_route_refuses_left_user` walks `app.routes`: every `/api/*` route except `/api/health`,
  `/api/acc/connect/start` and `/callback` refuses a left env Admin and a left Staff user (403
  `left_company`; project routes 404 as Task 4 specifies), `POST /api/client-events` included;
  `test_every_project_route_has_project_access` (the deferral never skips the check). `/api/me` for a
  left user is 403 `left_company`; `App.jsx` (Task 7) then shows "Your NYA account no longer has access
  to this app. Ask an Admin if this is wrong." (replaces revision 1's `/api/me {left: true}` and
  `/api/projects {left: true}`). The Step 0 grep adds `auth.admin_user\|admin_user(`.
- **OAuth callback (C16, S2):** `_still_admin` (`app.py:613`) also requires `not
  store.firm_left(admin_oid, admin_emails)`; test `test_callback_refused_for_admin_marked_left`.
- **Cross-plan (S2):** the cell-lock plan's SSE re-check (every 60 s) uses `member_access` and closes
  the stream on `left` or a lost role; submittals routes are project routes (covered by the walk).
- **Viewer allow-list (S1):** `GET /people` returns to callers **without** `manage_members` only `{id,
  kind, name, initials, company, status}`, `status` collapsed to `active | inactive | former`
  (`firm_inactive` -> `inactive`); `manage_members` callers get the full shape. The same collapse applies
  to `people_map` / `internalPeople` entries for non-managers, and the 403 `person_inactive` body
  carries `scope` only for `manage_members` callers. Tests `test_people_list_viewer_allowlist`,
  `test_internal_people_never_firm_inactive_for_viewer`, `test_person_inactive_body_scope_managers_only`.
  Viewers see "(inactive)" for both; managers see "Inactive at NYA" vs "Inactive on this project".
- **No personal data in new audit details (S4):** new firm actions store `{person: <firm_people.id>}`
  plus non-personal fields: `firm_person_imported|linked|relinked|link_refused|added {person}`,
  `firm_person_entra_updated {person, fields}`, `firm_person_entra_disabled|enabled|missing_in_entra|
  back_in_entra {person}`, `firm_person_kept|left_out|back_to_review {person, via?}`,
  `firm_person_assigned_unreviewed {person, project}`, `firm_person_status_set {person, from, to,
  projects: n}`, `firm_person_renamed {person}` (no from / to), `firm_person_initials_set {person, from,
  to}` (initials only), `firm_directory_refreshed {source, counts, warnings}`. Project actions written by
  this plan store `{person: <directory id>, kind, initials?}` (`person_inactivated`, `person_reactivated`,
  `person_initials_override`, `inactive_person_assigned`) and the new path's `member_added {person, role,
  initials}` (no email). `admin_portal.py` resolves the **current** label at read time (firm id -> firm
  name, directory id -> project label, unknown -> "a person no longer listed"), so an override also
  anonymises the log view and no id reaches the UI. Old rows keep their shape and words. Tests
  `test_firm_audit_details_hold_no_personal_data` (no name, UPN, email or oid in any new action;
  replaces `test_apply_refresh_audit_has_no_oid_or_email`),
  `test_admin_portal_resolves_person_label_at_read_time`.
- **CSV upload is a capped raw body (S5, O6):** `POST /api/firm/people/import-csv?confirm=0|1` takes
  the file as the raw body (`Content-Type: text/csv` or `application/vnd.ms-excel`), never multipart; a
  declared `Content-Length` over 5 MB -> 413 `too_large` before reading; the route reads
  `request.stream()` into a `bytearray` and stops at 5 MB + 1 byte (413), as `client_events.py:164`
  does; never `request.form()` / `UploadFile` (Starlette spools file parts over 1 MB to a temporary
  file); nothing written to disk. The frontend sends `fetch(url, {method: "POST", body: file, headers:
  {"Content-Type": "text/csv"}})`, and the same file again on confirm. Test
  `test_firm_import_csv_streams_capped_no_tempfile` (patches `tempfile.SpooledTemporaryFile` and
  `tempfile.NamedTemporaryFile` to raise; a chunked 6 MB body without Content-Length -> 413).
- **No Admin lock-out (S8):** `set_firm_status` to `left` or `inactive` refuses the last env Admin who
  is not left (409 `last_admin`, "Another Admin must stay active."); the self-check uses the exact
  `member_access` matcher (oid, else email on rows without an oid) against **every** firm row the caller
  matches (`cannot_mark_self`). For env Admins / Principals the status sheet adds "Also remove them from
  FIRM_ADMINS (or FIRM_PRINCIPALS) in the app settings." Marking a row without an oid "Left NYA" adds:
  "They never signed in. If their email is reused, an Admin checks the new person before they can sign
  in." Tests `test_cannot_mark_last_env_admin_left`, `test_self_check_matches_unlinked_row`.
- **A PM's assignment does not review (S10; Q15 default changed):** `assign_firm_person` keeps
  `review_state 'new'` and audits `firm_person_assigned_unreviewed {person, project}`; such people stay
  in "To review" with "On 1 project (added by <PM name>)". A `new` person gets **no firm initials** on
  assignment: the derived value is a project-only override reserved in that project; when the Admin
  keeps them, firm initials are derived, preferring that value when it is free firm-wide. The
  candidates' second group says "Not reviewed yet. An Admin confirms new people." Tests
  `test_assign_new_person_stays_new_with_project_initials` (replaces
  `test_assign_new_person_marks_kept_audited`), `test_keep_prefers_project_initials`.
- **Local copies (S11):** `backend/local_db.py` `_scrub_and_count` adds, when `firm_people` exists:
  `UPDATE firm_people SET job_title = NULL, department = NULL, status_by = NULL, status_at = NULL,
  entra_created_at = NULL, firm_status = CASE WHEN firm_status = 'inactive' THEN 'active' ELSE
  firm_status END` (`status_at` goes with `status_by` because of the pair CHECK; keeps `left`, so access
  tests stay real); test in `tests/test_local_db.py`; named in `docs/runbooks/local-db.md` (Task 10).

### R2.8 Graph client hardening (Task 2b, 6, 10; S6, S7, O5, C17b)

- **Credential (S6):** `GraphDirectory`'s default credential is `ManagedIdentityCredential()` when
  `WEBSITE_HOSTNAME` is set (App Service), else `AzureCliCredential()`; never `DefaultAzureCredential`
  (a stray `AZURE_CLIENT_ID` / `AZURE_CLIENT_SECRET` setting would make Graph calls as another
  principal). Postgres keeps its own credential (`db.py`, unchanged). Test
  `test_graph_credential_managed_identity_on_app_service`. The architecture / Tech Stack lines naming
  `DefaultAzureCredential` for Graph are superseded.
- **nextLink validation (S7):** before each page, parse `@odata.nextLink`: scheme `https`, host
  `graph.microsoft.com`, path prefix `/v1.0/users`; else `GraphError("graph_bad_next_link")`, nothing
  applied. Every request `allow_redirects=False`. Test `test_next_link_other_host_refused_without_token`
  (no request reaches the other host). `test_follows_next_link_verbatim` stays for valid links.
- **Token cache (O5):** the cached token is dropped on a 403 as well as a 401 (one retry with a fresh
  token, then `graph_forbidden`).
- **Grant delay (C17b, O5):** Microsoft documents that managed-identity tokens are cached by Azure for
  up to about 24 hours per resource, and an app restart does not force a new one. After IT grants
  `User.Read.All`, `graph_forbidden` can persist up to a day; revoking also lags up to a day (the
  immediate kill switch is `FIRM_DIRECTORY_SOURCE=off`). Banner `graph_forbidden`: "The app can't read
  Microsoft Entra yet. IT needs to grant it the User.Read.All permission; if they granted it recently,
  it can take up to a day to work. Until then, upload the users file." Task 10 Step 5, Rollout step 3
  and Rollback say the same.
- **`people_cli graph-check` (O5, Task 6):** gets a Graph token with the same credential and prints only
  whether its `roles` claim contains `User.Read.All` and the token's issue time (Pacific); never the
  token. Exit 0 yes, 1 no, 2 no credential. Test `test_graph_check_prints_no_token`.
- **Runbook (S6):** `docs/runbooks/firm-directory.md` states that anyone with SCM / Kudu access or
  Website Contributor (or higher) on `nya-cadocmgr-api` can mint this token, and how to list them
  (`MSYS_NO_PATHCONV=1 az role assignment list --scope <app resource id> --include-inherited`).

### R2.9 Frontend deltas (Tasks 7, 8, 8b, 9, 9b; C19, U1-U19)

- **No cmdk (U1, blocker):** `cmdk` is not installed, and its `aria-selected` means "highlighted", so a
  multi-select team picker cannot meet APG with it. Move the listbox and keyboard logic of
  `frontend/src/components/conditions/ValuePicker.jsx` (already `role="combobox"`,
  `aria-activedescendant`, `aria-multiselectable`, `aria-selected={isChosen}`) into a shared
  `frontend/src/components/ui/ComboList.jsx` (no portal); `ValuePicker` uses it (its tests unchanged);
  `StaffPicker` (Task 8) and `PersonPicker` (Task 9) use it. Test `aria-selected follows team
  membership, not the highlight`. Every "cmdk" / "`Command`" in Tasks 8, 9 and the Sources reads
  `ComboList`.
- **Dependencies (U2, Task 7):** add `@radix-ui/react-popover`, `@radix-ui/react-dropdown-menu`,
  `@radix-ui/react-radio-group` through the shadcn generators (`npx shadcn@latest add popover
  dropdown-menu radio-group`), lockfile committed. The dropdown menu is used only outside the grid editor
  (setup row menu). **No virtualisation** (Tasks 8, 8b): 2,000 plain rows render fine and keep Ctrl+F;
  if a longer list is ever needed, pages of 100.
- **Team chips without a menu (U3):** no menu inside `PersonPicker` (a portalled DropdownMenu ends grid
  editing). Each chip has two inline buttons: "Make lead" (`aria-label="Make Ana Zhou the lead"`, absent
  on the first chip) and remove (`aria-label="Remove Ana Zhou from the team"`); the lead chip shows the
  visible text "Lead". A polite live region inside the editor announces "Ana Zhou added", "Ana Zhou
  removed", "Ana Zhou is now the lead" (Backspace removal included).
- **Tab saves (U4; reverses revision 1's call):** Tab saves (as Done) and moves to the next cell, like
  AG Grid's built-in editors; only Escape cancels. A visible hint under the list: "Enter adds or removes
  · Ctrl+Enter or Tab saves · Esc cancels".
  **Superseded by the review fix (2026-12-06, WCAG 2.1.1):** Tab saving made "Make lead", "Remove", the
  "Show inactive / former" switch and Cancel / Done unreachable from the keyboard. Tab / Shift+Tab now
  move through the picker's controls (focus wraps inside the grid editor; the grid keeps Tab while
  editing through `PERSON_KEYS`); Ctrl+Enter saves from anywhere in the picker, Escape cancels; the
  team is still never discarded (every change goes to the grid as it happens). Hint: "Enter adds or
  removes · Tab reaches the team and buttons · Ctrl+Enter saves · Esc cancels".
- **Keep Retry-from-keyboard (U5):** the Person colDef uses `suppressKeyboardEvent: (p) => retryKey(p)
  || (p.editing && PERSON_KEYS.has(p.event.key))` (`retryKey` from `internalColumnDef.js`, exported).
  Test `enter on a failed person cell retries, not opens the editor`.
- **Cell text for screen readers (U6):** grid chips `aria-hidden`; an `sr-only` span "Team: Eleanor Siow
  (lead), Ana Zhou, Jay Bell (inactive)" with every name; no content in `title` only. Muted inactive /
  former text at least `text-slate-600` on the `nya-cell` tint (4.5:1; `slate-400` fails). Test: the
  sr-only text holds every name and marker.
- **Firm People table (U7):** the Name cell is a `<Button variant="link">` named "Open Eleanor Siow" (the
  ProjectsHealth "Details for …" pattern); the row has no click handler; `useReturnFocus` returns focus
  to that button when the sheet closes; a header checkbox "Select all shown" (tri-state,
  `aria-checked="mixed"`).
- **Messages inside the sheet (U8):** `FirmPersonSheet` renders `<Toaster inline>` (as
  `RFIDetailPanel.jsx` does) for save, error, `cannot_mark_self` and `last_admin`. Test: a sheet error is
  in a live region inside the dialog.
- **Status radios stage only (U9):** the radios stage the choice; "Save status" applies it (Left NYA
  opens the confirm listing the projects). On the signed-in Admin's own row, Inactive and Left are
  disabled with the visible reason "You can't change your own status".
- **Bulk "Not NYA staff" applies what it can (U10):** the bar counts only eligible rows ("Not NYA staff
  7") and says below: "2 selected people are on projects and can't be marked: Eleanor Siow, Ana Zhou.";
  only the 7 ids are sent; the server 409 stays as a fallback with its words. Test: a mixed selection
  sends only eligible ids.
- **Focus after a row leaves the filter (U11):** after mark inactive (Task 8) or Keep / Not NYA staff
  (Task 8b) moves a row out of view, focus goes to the next row's action control, else the list heading
  (`tabIndex=-1`); the polite message says where it went ("Eleanor Siow marked inactive. She's under
  Inactive & former."). Test on `document.activeElement`.
- **CSV wording (U12):** `missing_columns` -> "The file has no Object ID column. In Microsoft Entra:
  Users > All users, add the Object ID, Account enabled, Job title and Department columns (Manage view >
  Edit columns), then Download users." A file without an account-enabled column previews with "This file
  has no Account enabled column, so disabled accounts can't be flagged." (`CsvResult.warnings` gains
  `no_account_enabled`, Task 1b).
- **Tally chips (U13, Task 9b):** each chip is a `<button aria-pressed>` named e.g. "Ana Garcia: 12
  awaiting, 3 overdue. Show these RFIs", the full name as a visible tooltip on hover and focus; the
  "Filtered: AG (12) ×" clear button is named "Clear filter Ana Garcia"; after filtering a polite region
  says "12 RFIs shown".
- **Staff search status (U14):** a polite status line "8 NYA staff, 2 new in the NYA list"; groups are
  `role="group"` with `aria-labelledby` (APG grouped listbox), not presentation items.
- **Words (U15):** the prune state is **"Not NYA staff"** (filter, bulk button "Not NYA staff (9)",
  action "Bring back to review"); it replaces "Left out" / "Leave out" in the UI (API value stays
  `excluded`). Cells and the picker show **"(left NYA)"** instead of "(former)", matching the lists:
  `lib/people.js` `displaySuffix` and Task 1's `display_suffix` change (exports stay without a marker).
- **Refresh progress (U16):** "Refresh now" uses `aria-disabled` (focus stays) plus a polite status
  "Reading Microsoft Entra…"; after the 2-minute poll cap: "Still refreshing. The list updates when it
  finishes; check back in a few minutes." with "Check again".
- **File names and tab allow-list (U17):** Task 9's file is
  `frontend/src/components/internal/InternalFields.jsx`. Task 8b adds `"people"` to **both**
  `ADMIN_TABS` in `frontend/src/lib/admin.js:131` (the allow-list `readAdminLocation` checks) and the
  label list in `frontend/src/pages/AdminPage.jsx:15`; test `readAdminLocation keeps tab=people for an
  Admin`.
- **Setup-page initials (U18, Task 8):** a staff row's initials become a read-only chip (sr-only
  "Initials ES, NYA-wide"); changes go through "Project-only initials…". Outside people and companies
  keep the inline `InitialsInput`. Test: no editable initials input on a staff row.
- **Undo toasts (U19):** mark-inactive and Not-NYA-staff toasts also name the lasting way back ("Make
  active again under Inactive & former"); `Toaster` pauses its timer while a toast has hover or focus
  (WCAG 2.2.1); test in `toaster.render.test.jsx`.
- **Open tabs refresh person labels (C19):** `views/refresh` answers also carry `peopleStamp` (count +
  sum(xmin) over the project's `directory_people` and all `firm_people`; one read-only statement,
  generation-neutral, `Store.people_stamp(pid)` in both stores and `_GENERATION_NEUTRAL`, [HOT] step in
  Task 3); a changed stamp makes the open view reload `GET /people` and re-resolve `internalPeople`
  labels (no row reload). Tests `test_people_stamp_moves_on_rename_and_status` (contract), `labels update
  after a people stamp change` (vitest).

### R2.10 Questions changed by revision 2

- **Q5 (rewritten, S4):** audit rows are append-only (migration 17). From this release on, people audit
  rows store person ids, not names or emails, and the admin portal shows the **current** name, so an
  erasure request is answered by a name override ("Former employee 12") that also changes what the log
  shows; initials and history stay. Entra keeps the real name while the account exists there (the
  override wins in the app). Audit rows written **before** this release keep emails (`member_added
  {email}` etc.); scrubbing them needs a documented maintenance procedure (temporarily lifting the
  append-only trigger), run only with your OK. **Default:** accept this.
- **Q15 (default changed, S10):** a PM may add a not-yet-reviewed person to a project, but that does
  **not** review them: they stay "To review" for the Admin, with project-only initials until kept.
- **Q25 (new, C18):** outside people and companies may use initials an NYA person holds on another
  project (checked per project only; default), or must they avoid every NYA person's initials firm-wide
  (stricter; converted logs could then print different initials than the Excel log did)?
- **Q16 note (S3):** an Entra account that reuses a departed person's email is never linked on its own;
  an Admin answers "Same person / New person" on the NYA people tab.

## Revision 3 (2026-12-06, review council round 2): binding deltas (read before Tasks 2, 3, 4, 8, 8b)

Five major findings of round 2 on revision 2 (code checked on `release/next2` `f5c8211`:
`_member_view` `pg_store.py:256-260`, `_derive_initials` `pg_store.py:886-903`, the member match
`pg_store.py:1001-1005`). **Where this section and Revision 2 or a task's text differ, this section
wins.** Ids R3-1 .. R3-5 are listed in the Hardening log (revision 3). No migration number changes:
everything below is inside migration 25's new tables (`firm_people`, `directory_people`), so 25 stays
this plan's and 22-24 stay the submittals / cell-lock plans' (R2.0 Step 2 unchanged; any lock /
presence table takes the first free number after the submittals plan's, checked there); this plan
still adds no lock / presence table.

### R3.1 The token's object id is authoritative at sign-in (R3-1; replaces R2.3 "Sign-in never matches another person's old invite")

`me` = the firm row with `entra_oid = lower(token oid)` (at most one: unique index). Both
`member_access` and `firm_left` (still one statement each; `me` is a CTE / scalar subquery):
- **`me` exists:** "left" = `me.firm_status = 'left'` only; no email branch is evaluated against any
  other firm row, with or without an oid. The member match accepts a `project_members` row when
  `lower(entra_oid) = oid`, or `firm_person_id = me.id`, or (email match on `user_key`) **and**
  `firm_person_id IS NULL` (an invite written by old code during the deploy / rollback window; the
  heal then links it to `me`). An email-matched row whose `firm_person_id` is another firm person is
  never matched, whether that person has an oid or not.
- **no `me`:** the email branches run, but only against firm rows with no oid that are not
  `link_blocked` (left check) and member rows whose firm person has no oid and is not `link_blocked`,
  `excluded` or `left` (member match; a `left` match still answers `left = true` through the left
  check).
- **`link_blocked` is set** (guarded `IS DISTINCT FROM`, no `version` bump, audit
  `firm_person_link_refused {person}` also when the refresh sets it) on the old oid-less row when
  (a) a refresh / CSV apply adds an Entra user with warning `upn_reused` (this replaces R2.3's "the old
  row is never touched": `link_blocked` is the only field touched), (b) an Admin answers **New person**
  (R2.3, unchanged). Every email match in the code excludes `link_blocked` rows: `member_access`,
  `firm_left`, `memberships`, `find_firm_person` (both modes), `plan_refresh` linking, the S8
  self-check. The same transaction re-keys the blocked person's member rows (R3.4).
- **oid fill:** the sign-in fill writes the token oid on a `project_members` row only when that row's
  `firm_person_id` is `me.id`, or (no `me`) the row's firm person has no oid and is not
  `link_blocked` / `excluded` / `left`, in which case the same transaction also links that firm row
  (`entra_oid`, `oid_source 'token'`, guarded `entra_oid IS NULL`). Never on a row of another firm
  person; a `firm_person_id IS NULL` row is first linked by the heal (`_ensure_member_rows` with the
  token oid), then filled.
- **S8 wording (R2.7) changes to:** "They never signed in. If their email is reused, the new person can
  sign in after the next Microsoft Entra refresh lists them as a new person, or after an Admin answers
  Same person / New person." Until then the new hire gets 403 `left_company` (loud and worded; the
  People tab's "To review" / "Check: same person?" chips are the Admin's way to clear it; "Refresh
  now" shortens the wait).
- Tests (both stores unless marked):
  `test_new_hire_with_reused_upn_of_left_unsigned_person_not_locked_out_after_refresh` (left oid-less
  row, new hire signs in -> 403; refresh adds the new hire `upn_reused` and blocks the old row; Admin
  keeps the new row and assigns it -> sign-in answers the new hire's own role, `left = false`),
  `test_sign_in_never_binds_oid_to_other_firm_persons_member_row` (former holder not left, member row
  keyed by the re-used UPN, new hire's token with its own firm row -> no role from that row,
  `project_members.entra_oid` unchanged), `test_email_match_skips_link_blocked_rows`,
  `test_member_access_matches_firm_person_id_of_token_oid` (replaces `test_member_access_matches_fp_key`),
  `test_new_hire_not_refused_by_former_invite_row` (kept).

### R3.2 Effective initials are always reserved (R3-2; extends R2.2, R2.6 and Task 3's heal)

**Invariant (binding):** a staff row's *effective initials* are its override, else its firm person's
initials **if reserved for that row in its project**. Every staff row either has its effective
initials reserved for itself in `directory_initials`, or shows **no** initials and is flagged
(`conflict_initials`, R3.3; listed under "Initials needed"). Two people never show one value in a
project. `directory_labels`, `list_directory`, `people_map`, cells, exports and the tally read the
effective value by this rule (a firm value not reserved for the row is never shown there).
- **Backfill (`_BACKFILL_DIRECTORY`, order binding):** (1) staff rows inserted with `initials NULL`;
  (2) reservations of the members' own stored initials (non-NULL, <= 8 characters, `ORDER BY
  upper(m.initials), m.added_at`, `ON CONFLICT DO NOTHING RETURNING`), and the override set **only**
  from the returned rows whose value differs from the firm initials (R3.3); (3) **then**, for staff
  rows still without a reservation and without an override, reserve the firm initials `f.initials`
  (`ON CONFLICT DO NOTHING RETURNING`); (4) rows whose wanted value was not returned get
  `conflict_initials` = that value. Explicit member values win over firm fallbacks because step 2 runs
  first. Rows left in step 4 without stored member initials are healed by the first
  `_ensure_member_rows` of that project (below).
- **Heal (`_ensure_member_rows`), sign-in fill (`_derive_initials` / `_fill_name`),
  `assign_firm_person`, `set_firm_person`, `set_firm_review` keep:** under `_lock_people`, for a staff
  row with no override: reserve the firm initials in the project (`RETURNING`); when they are held by
  another person and the member row carries **no** stored initials of its own, derive a project-only
  override with `unique_initials(name, <all of the project's directory_initials>)`, reserve it
  (`RETURNING`), set the override, audit `person_initials_override {person, kind, initials}`, clear
  `conflict_initials`; when no value is derivable, set `conflict_initials` and keep the override NULL.
  `set_firm_person` with a typed value still refuses `initials_taken` per R2.6, and a reservation that
  is not returned under the lock (a bug) raises before commit, never writes half. Mirroring into
  `project_members.initials` is guarded `AND NOT EXISTS (another member of the project with that
  upper(initials))` (migration 7's unique index `(project_id, upper(initials))`); a skipped mirror is
  a WARNING (counts only) and never fails the write.
- **Checks count effective initials:** the heal's cheap check treats "staff row without override whose
  firm initials exist and are not reserved for it, and `conflict_initials IS NULL`" as work, and
  `peopleBackfillGaps.initialsNotReserved` = staff rows whose effective initials are not reserved for
  them + rows with `conflict_initials` (never `m.initials`).
- Tests: `test_migration_25_backfill_people` adds **"invited-only in B, `project_members.initials`
  NULL, firm initials ES from A, ES held in B by another member Q"** (Q keeps ES; straight after the
  migration P has `conflict_initials = 'ES'` and shows no initials, after the first heal a derived
  project-only override; never two ES in B) and **"invited-only in B, NULL initials, ES free in B"**
  (ES reserved for P's row in B). Contract tests `test_effective_initials_reserved_after_heal` (both
  stores) and `test_outside_person_cannot_take_staff_effective_initials` (PM adds "Ed Smith" in B ->
  derived initials skip ES; typed ES -> `initials_taken` naming P).

### R3.3 How an initials clash is stored under the deferred FKs (R3-3; replaces Task 3's "both rows `initialsConflict: true`" mechanics)

- **Migration 25** adds `directory_people.conflict_initials text CHECK (conflict_initials =
  upper(conflict_initials)) CHECK (kind = 'staff' OR conflict_initials IS NULL)` (new table, so
  expand-only).
- **A clash never writes an unreserved override.** Every path sets a staff override only from a
  reservation `INSERT ... RETURNING` for that row (the backfill: reservation first, then
  `UPDATE directory_people ... FROM <returned rows>`). When the reservation is held by someone else, the
  override stays NULL (the C13 FK is satisfied: MATCH SIMPLE skips NULL), the wanted value goes into
  `conflict_initials`, WARNING (project, counts) once per value. `initialsConflict` in `list_directory`
  = `conflict_initials IS NOT NULL` for that row, and for the holder = its reserved value equals some
  other row's `conflict_initials` (one join). The setup page (Task 8) lists the flagged staff row under
  **"Initials needed"** ("Eleanor Siow's initials AB are used by Ann Brown on this project. Pick
  project-only initials."); "Project-only initials…" clears `conflict_initials` when it saves.
- Example (deploy / rollback window): old code's `_derive_initials` gives member M "AB" in
  `project_members` while outside person Ann Brown holds AB in `directory_initials`. The heal tries to
  reserve AB for M (not returned), keeps M's override NULL, writes `conflict_initials = 'AB'` and
  commits; `list_directory`, the sign-in fill and member writes in that project keep working (no
  deferred-FK failure at COMMIT, no 500 loop). M's member row has stored initials, so the heal does
  **not** derive for M (a PM picks); R3.2's derivation is only for rows without stored initials.
- `test_migration_25_reports_gaps_without_failing` now plants a foreign reservation of a member's
  stored initials: the migration commits, that row has override NULL and `conflict_initials` set, the
  gap count shows it. New Postgres tests `test_heal_initials_clash_commits_and_flags` (the old-code AB
  case above; `list_directory` twice, both succeed, both rows flagged) and
  `test_migration_25_override_clash_commits` (two members' overrides wanting one value: one reserved,
  the other in `conflict_initials`; the migration commits). `test_heal_reports_initials_clash` asserts
  the same shape on both stores.

### R3.4 No synthetic member keys reach email readers (R3-4; replaces R2.3 "Assignment ids" key rule)

- **No `oid:` / `fp:` keys.** The new person always gets the plain UPN (else email) as
  `project_members.user_key`. When that key is held in the project by a member row of **another** firm
  person (the former holder of a re-used UPN), that row is re-keyed to `former:<its directory id>`
  (12 hex, no identity data) in the same transaction, under `_lock_people`, audit
  `member_key_retired {person: <directory id>}`. The same re-key runs when `link_blocked` is set (R3.1)
  for every member row of the blocked person keyed by the re-used UPN / email. Directory ids are
  unchanged (the deterministic backfill id is not recomputed from the key). Grep test: no `"oid:"` /
  `"fp:"` key literal in `backend/`.
- **`email` keeps meaning an email.** `_member_view` and `list_members` return `email` = the firm
  person's UPN, else email, else (no firm person) `user_key` when it contains `@`, else `""`; never a
  `former:` key. New key `addressable: bool` (false for a `former:` row). Old `PATCH` / `DELETE
  /members/{email}` and `upsert_member` refuse a non-addressable row with 409 `member_not_addressable`
  ("This person's email now belongs to someone else. Change them in the project's People list.");
  `lib/setup.js` words the code. Readers of `list_members` (`app_highlights._Authors`,
  `projects_cli backfill_member_names`, `app_admin` PM list until Task 9b) get emails or `""` only.
  Old-shape audit details written by this plan carry no keys (R2.7, unchanged).
- **Sign-in and `memberships` also match through `firm_people`:** token emails -> a firm row with no
  oid that is not `left` / `excluded` / `link_blocked` -> `project_members.firm_person_id` (with an oid:
  R3.1's `me`). So a manually added or not-yet-refreshed person whose member key differs from the
  email they sign in with is still found, and their projects are listed.
- Tests: `test_list_members_never_returns_synthetic_key`, `test_fp_key_member_signs_in_by_email`
  (name kept from the council: the member row's key is not the sign-in email, the firm row's email is
  -> role returned, project in `memberships`), `test_assign_reused_upn_on_project_of_former_holder`
  (now: former row re-keyed `former:<id>`, new row keyed by the UPN, both directory rows intact),
  `test_old_patch_member_refuses_not_addressable_row`.

### R3.5 Refresh apply takes the firm lock first (R3-5; extends R2.4 and R2.5)

- `_apply_plan(conn, plan, ...)` calls `_lock_people(conn, [])` (firm advisory lock, class 3, `#firm`)
  as its **first statement after the lease fence**, before the set-based `entra_seen_at` UPDATE, the
  field updates, `link_candidate_oid` / `link_blocked` writes, re-keys and adds (R2.4's "the add path
  takes the firm lock first" now means the whole apply). Lock order everywhere stays: firm lock ->
  project locks (sorted) -> rows by `id`. The fence row (`firm_directory_sync`) is taken before the firm
  lock and no path takes the firm lock and then that row (claim / renew / `record_firm_refresh_outcome`
  never take the firm lock), so no cycle.
- `_apply_plan` joins R2.5's list of paths through `_lock_people`;
  `test_lock_initials_only_in_lock_people` also asserts (AST scan) that every function writing
  `firm_people` (`_apply_plan`, `set_firm_review`, `set_firm_status`, `resolve_firm_link`,
  `set_firm_person`, `add_firm_person_manual`, `_ensure_member_rows`, the sign-in fill) calls
  `_lock_people` before its first `firm_people` write.
- Postgres test `test_refresh_apply_and_bulk_review_no_deadlock`: thread 1 runs `apply_firm_refresh`
  over 200 rows (updates + adds), thread 2 runs `set_firm_review` (bulk Keep / Not NYA staff) over an
  overlapping 50 rows, released at a barrier; both connections `SET lock_timeout = '10s'`; barrier and
  joins time out at 20 s and fail the test; both finish, no `DeadlockDetected`, and the review's
  versions are not moved by the refresh (R2.4 C12).

## 0. What exists today (re-verified 2026-12-06 on `release/next2` `f5c8211`)

Additions to the inventory below (the table after this list is the earlier inventory; its line
numbers were read on `main` `4d92ff4`; every task's Step 0 re-greps by symbol):
- `backend/auth.py`: `User(oid, upn, name, is_admin, emails, is_principal)`; `oid` = the token's
  `oid` claim = the Entra object id = Microsoft Graph `user.id` (same tenant); `emails` =
  lower-cased `preferred_username` + `upn` (never the mutable `email` claim); guests refused
  (`is_guest`: `acct == 1` or `#ext#`); `is_admin` / `is_principal` from `FIRM_ADMINS` /
  `FIRM_PRINCIPALS` emails (env). `current_user` in dev auth mode returns `User("dev",
  "dev@localhost", "Dev", True, ...)`.
- `backend/api_deps.py`: `require_user`, `require_admin` (`is_admin` else 403), `project_access(action)`
  calls `store.member_role(pid, user.oid, user.emails, user.name)` then `resolve_access`;
  `backend/app_admin.py:195` `require_firm_viewer` (Admin or Principal).
- `backend/pg_store.py` member code moved: `_MEMBER_COLS` / `_member_view` `:253-260`, `list_members`
  `:865`, `_lock_initials` `:880`, `_derive_initials` `:886` (taken = other members' initials only),
  `_fill_name` `:906`, `upsert_member` `:918`, `set_member_initials` `:951`, `fill_member_name` `:975`,
  `remove_member` `:986` (**still `DELETE FROM project_members`**), `member_role` `:997` (returns before
  any other check when no member row matches), `memberships` `:1028`; `SYNC_LOCK_CLASS = 1`,
  `INITIALS_LOCK_CLASS = 3` `:118-119`; `_lock_key` `:215` (crc32 of the project id).
- `backend/db.py`: `project_members` `:296-302` (+ `initials` and unique index
  `(project_id, upper(initials))` from migration 7 `:336-342`); `DefaultAzureCredential()` already used
  for the Postgres token (`:29-40`), so the same credential type can ask for
  `https://graph.microsoft.com/.default` (managed identity on Azure, Azure CLI locally).
- Dependencies (`pyproject.toml`): `requests`, `azure-identity`, `pyjwt`; no Microsoft Graph SDK. This
  plan adds **no dependency** (plain `requests` calls; the Graph SDK would add an async stack for two
  GET calls).
- `backend/scheduler.py:48` `Scheduler` (per process; RFI syncs only; runs only when
  `SYNC_EVERY_SECONDS > 0`). The firm refresh gets its own small loop (Task 2b), independent of RFI
  sync settings.
- `backend/runtime.py:400` `_NO_PREWARM` (project write routes only; `PrewarmOnWrite` matches
  `_PROJECT_WRITE` first, so `/api/firm/...` routes never kick a pre-warm).
- Admin page tabs (`frontend/src/pages/AdminPage.jsx:15`): `projects`, `activity`, `settings`,
  `server`; `frontend/src/components/admin/`. Setup page People: `frontend/src/components/setup/PeopleSection.jsx` (506 lines).
- `backend/admin_portal.py:235-495` words the member audit actions (`member_added`, `member_removed`,
  `role_changed`, `member_initials_set`); new actions get words there (Task 8b).
- `backend/app_admin.py:430` builds the Projects overview `pms` from `list_members(pid)` role `pm`
  (switched to active directory PMs in Task 9b).
- `tests/test_store_contract.py`: `[*range(1, 21), 22, 23, 24]` at 8 places (+ `migrate(pool) == [20, 22, 23, 24]`; Task 0) (`grep -n 'list(range(1, '`), plus
  the `[:9] == list(range(1, 10))` prefix check (unchanged).

| Thing | Where | What it is | This plan |
|---|---|---|---|
| ACC people | table `people`, `merge_people` / `get_people` | ACC user id -> display name (ranked sources), a view input (`_GEN_CONTEXT`) | **Untouched.** Never read or written here. The new tables are deliberately not named `people` / `project_people`, so `grep people` stays unambiguous. |
| Project members | `project_members (project_id, user_key = lower email, entra_oid, display_name, role pm|staff, added_at/by, initials)` | who may sign in to a project, with which role | Kept as the **sign-in / role** record of staff on a project; gains nullable `firm_person_id`; its `initials` becomes a compat mirror of the effective initials (old code reads it during the deploy window). Never deleted again. |
| Member store code | `pg_store.py:865-1036`, fake `tests/fakes.py` (grep `def remove_member`) | | `remove_member` marks inactive; `member_role` -> `member_access`; every member write resolves / links the firm person first. |
| Member routes | `app.py` `GET/POST /members`, `PATCH /members/{email}`, `DELETE /members/{email}` (`manage_members`) | | Kept for the old bundle: `DELETE` marks inactive; `POST` resolves the email through the firm list. New routes in Task 4. |
| Initials rules | `backend/initials.py` (`default_initials`, `unique_initials` ES -> ESI -> ES2, `check_initials` 1-4 letters) | | Reused for firm and outside people; companies 1-8 letters (converge r4.2). |
| Other readers of members | `app_highlights.py` `_Authors` (`list_members`), `projects_cli.py` `backfill_member_names`, `app_admin.py:430` (`pms`), `client_events.py:179` / `app.py:675` (`memberships`), `local_db.COUNT_TABLES` | | `list_members` keeps its shape (adds keys only); `memberships` skips inactive; `pms` switched in Task 9b. |
| Audit | `audit_log` (append-only since migration 17), `_audit` | | All new writes audited in the same transaction; firm events with `project_id NULL`; nothing updates or deletes audit rows. |
| Migrations | 1-20 on `release/next2`; lint `tests/test_migrations_lint.py` (after 16: no DROP / RENAME / SET NOT NULL / ADD COLUMN NOT NULL without DEFAULT) | | Migration 25 (Task 0 decides append vs insert-before-22). |

## Microsoft Graph research (2026-12-06) and the decisions taken

Facts (sources at the end) and what the plan does with them:

1. **Permission.** `GET /users`: delegated `User.ReadBasic.All` (least) ... `Directory.ReadWrite.All`;
   application `User.Read.All` (least) ... `Directory.ReadWrite.All`. `User.ReadBasic.All` does not
   return `accountEnabled` or `userType`, which the refresh needs to flag disabled accounts and skip
   guests. Application permissions always need **admin consent**. For a **managed identity** there is
   no consent screen: an Entra **Privileged Role Administrator** assigns the Microsoft Graph app role
   `User.Read.All` to the identity's service principal (Entra PowerShell
   `New-EntraServicePrincipalAppRoleAssignment` / Graph PowerShell
   `New-MgServicePrincipalAppRoleAssignment`, or `POST /servicePrincipals/{id}/appRoleAssignments`).
   **Decision (call; Q13):** application permission `User.Read.All` on the API App Service's
   **system-assigned managed identity** (the identity that already gets the Postgres token): no client
   secret to store or rotate, background refresh possible, read-only. Rejected default: delegated
   `User.Read.All` through an Admin's sign-in (also needs admin consent, works only while an Admin
   clicks, no daily refresh). Fallback that needs **no consent at all**: the Entra admin center's
   *Users > All users > Download users* CSV ("Both admin and standard users can download user lists";
   columns include `objectId`, `userPrincipalName`, `displayName`, `givenName`, `surname`, `mail`,
   `userType`, `jobTitle`, `department`, `accountEnabled`), uploaded by an Admin (Task 4 / 8b) or
   given to the CLI (Task 6).
2. **Query.** `GET https://graph.microsoft.com/v1.0/users?$select=id,displayName,givenName,surname,userPrincipalName,mail,accountEnabled,userType,jobTitle,department,createdDateTime&$filter=userType eq 'Member'&$top=999`.
   Default page 100, maximum 999; `$skip` unsupported; follow `@odata.nextLink` **verbatim** until it is
   absent; `accountEnabled` is returned only when selected. No `ConsistencyLevel: eventual` (no
   advanced query is used). Guests are filtered by Graph and again client-side (`#EXT#` UPN).
3. **Refresh: full list, not delta (call; Q19).** `GET /users/delta` exists (state tokens in
   `@odata.deltaLink`; `$select` fixed by the first call; `$filter` only by object id, so guests
   cannot be filtered out; tokens for directory objects valid **7 days**; `410 Gone` forces a full
   resync; replays and repeated entities possible; deletions as `@removed` with reason `changed`
   (restorable) or `deleted`). NYA's tenant lists one page (hundreds of users, `$top=999`), so a full
   list each refresh is one or two calls, stateless, cannot lose changes to an expired token, and is the
   only way to notice a user that vanished without a token ("missing" = not in a **complete** list).
   Delta is recorded as the path if the tenant ever exceeds ~5,000 users (Q19).
4. **Throttling.** Identity and access limits per app + tenant pair (S < 50 users: 3,500 resource
   units / 10 s; M: 5,000; L: 8,000), a `GET /users` page costs a few units (`$select` lowers it).
   On `429` / `503` / `504` honour `Retry-After` (cap 60 s), at most 4 tries; background calls send
   `x-ms-throttle-priority: low`, an Admin's "Refresh now" `high` (header changes only which requests
   are throttled first, never the limits).
5. **Mapping to the existing Entra sign-in (`backend/auth.py`).** Token `oid` == Graph `id` for the
   same tenant (stable for the life of the account; a re-created account gets a new id).
   `preferred_username` is normally the UPN; `mail` can differ from the UPN; both are stored. Match
   order everywhere (sign-in, refresh, CSV): **object id first; UPN / mail only for a firm person who
   has no object id yet.** So a UPN re-used for a new hire never links to, or locks out through, the
   old person's row.
6. **Privacy.** `User.Read.All` can read every user property; the app selects and stores only the
   fields above (no phone, address, manager, photo, sign-in activity). The CSV path reads only the same
   columns, ignores the rest (phones, addresses), and never stores the file. Employment status (firm
   status, review decisions) lives only in the database, never in git (user rule, project memory).

## Global Constraints (revision 1; the earlier list is in Appendix S)

- **Step 0 gate (Task 0, re-checked before every hot-file task):** the numbers after 20 are `[22, 23, 24]`
  (Task 0, 2026-12-06): append 25; anything else -> stop and report, never another number.
- **Own test database:** `cadocmgr_test_people`, created once as the app role (it has `CREATEDB`):
  `PGPASSWORD=<PG_PASSWORD from C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local>
  psql -h localhost -p <PG_PORT> -U cadocmgr_app -d postgres -c "CREATE DATABASE cadocmgr_test_people"`
  (or `createdb` when on PATH). Plan worktrees have no `.env.local`, so **every** Postgres command
  names both variables inline, never exported: `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest <files> -rs` (no `-n`). The fast suite:
  `ENV_FILE=<same path> poetry run pytest -n auto`. Never written into the shared `.env.local`.
- **PG run rule:** every Postgres variant and every `-m timing` run uses the full prefix above, `-rs`,
  never `-n`; a skipped `db` or `timing` test in the `-rs` summary is a **failed step** (without the
  prefix the `pg_store` fixture skips quietly).
- **Migration 25:** expand-only, first statement `SET LOCAL lock_timeout = '5s';` (it adds a column and
  a foreign key to `project_members` and foreign keys to `projects`); self-contained; every full-list
  `list(range(1, N))` in `tests/test_store_contract.py` bumped in the same commit (found by grep; `N`
  per Task 0); `test_migration_25_objects_exist` proves the objects exist; `DATA_TABLES`
  (`backend/db.py`) gains the five new tables appended at the end, no order requirement (revision 2,
  R2.1: `truncate_all` empties every table in one statement; revision 1 misstated the current order); `PROJECT_DATA_TABLES` (`backend/store.py`) gains
  `directory_initials`, `directory_people` (firm tables have no `project_id`); `COUNT_TABLES`
  (`backend/local_db.py`) gains `firm_people`, `directory_people`.
- **Never delete people:** no code path deletes `firm_people`, `firm_initials`, `directory_people`,
  `directory_initials` or (from now on) `project_members` rows. Entra refresh never deletes, never
  changes `firm_status` or `review_state`, never adds anyone to a project. `unregister_existing`
  refuses while directory rows exist.
- **Initials:** stored uppercase. A firm person has at most one **current firm initials** (1-4 letters
  typed, digits possible when derived), reserved firm-wide forever in `firm_initials` (primary key =
  the initials). A project reserves, in `directory_initials` (primary key `(project_id, initials)`),
  every initials value any of its people ever showed there: a staff person's effective initials (firm
  initials, or a project-only override), an outside person's (1-4) and a company's (1-8). New outside /
  company initials are checked against that project's `directory_initials` only; new firm initials
  avoid `firm_initials` and the reservations of projects the person is on (revision 2, R2.6; Q25). A person can take back their own old
  initials; no one else can. Every initials write takes the firm initials lock (class 3, key
  `_lock_key("#firm")`) first, then project initials locks in sorted project id order, then rows.
- **Statuses** (one word in the API): firm `firm_status` `active | inactive | left`; per project
  `status` = `former` (firm `left`) > `firm_inactive` (firm `inactive`) > `inactive`
  (`directory_people.inactive_at`) > `active`. Review state `new | kept | excluded` is separate (a
  person "left out" of the app is not a status, they are not offered anywhere). Sign-in state stays
  `signIn: signed_in | invited`.
- **Assignability:** pickers list `active` people with a name. `inactive` / `firm_inactive` / `former`
  are assignable only by `manage_members` users who sent `allowInactive: true` (audited
  `inactive_person_assigned`); the check applies only to ids **added** by a write.
- **Access:** project role removed when the person is project-inactive or firm-inactive; **all** access
  removed (env Admins / Principals included) when the person is firm `left`; one query per request
  (`member_access`); the left check sits in `require_user` (deny by default; deferred to `project_access` on project routes; revision 2, R2.7).
- **No ids in UI or export:** no Entra object id, firm person id, directory id or option id is shown;
  emails only to `manage_members` (project) and Admins (firm list). Unknown id -> "Unknown person" +
  WARNING, never the id, never blank.
- **Loud failures:** a refresh that could not read Entra shows a banner on the firm People tab with the
  reason in words and the last good refresh time; a partial list never marks anyone missing; a CSV with
  unknown columns names them; nothing is dropped quietly.
- **Not view inputs:** none of the new tables is in `view_generation`; their write routes go in
  `_NO_PREWARM` by **appending** alternatives (never restating the literal); the fake lists every new
  method in `_GENERATION_NEUTRAL` (or `_GENERATION_SELF` where a method rewrites `views`, Task 5b).
- **Frontend:** every frontend task invokes the **impeccable** and **taste** skills before writing JSX;
  toasts through `frontend/src/hooks/useToast.js`; words in `lib/*.js`, sentence case.
- **Commit only on a green fast suite**; Postgres variants of touched test files on
  `cadocmgr_test_people`; review tier: feature release -> one Codex + one Claude whole-branch review in
  parallel, one fix round; full Postgres suite once, in the background during the review.

## Review Focus (what reviewers must try to break)

1. Initials can never be handed to a second person: concurrent adds defaulting to "ES" (two outside
   people; an outside person and a new firm person kept at the same time); a firm initials change
   ES -> ESI (ES stays theirs everywhere); an old app instance writing member initials during the deploy
   (heal + `test_initials_reserved_across_kinds_and_time`, `test_concurrent_adds_get_distinct_initials`,
   `test_firm_and_outside_initials_never_collide_concurrently`).
2. Access: project-inactive or firm-inactive loses the **project role** on the next request (env
   Principal keeps firm view/export, env Admin keeps everything); firm `left` loses **all** access, env
   roles included, on project routes and every `/api/admin/*` and `/api/firm/*` route; one statement
   per request (`test_member_access_single_query`, `test_left_firm_user_refused_on_firm_routes`).
3. Nobody locks the firm out: you cannot mark yourself left, firm-inactive, project-inactive (unless
   Admin, project only) or leave yourself out; last active PM warning counts active PMs only.
4. Person values never show an id and never disappear (inactive / former shown with a marker; a Staff
   user cannot assign an inactive person even with a hand-crafted request).
5. Old frontend bundle calling `DELETE /members/{email}` marks inactive, never deletes; `POST /members`
   with an email outside the firm list never creates a silent half-member.
6. **Entra refresh:** never deletes, never changes `firm_status` / `review_state`, never adds anyone to
   a project, never marks anyone missing from a partial or suspicious list, never links by UPN to a row
   that already has another object id (UPN re-use), and is idempotent (`test_refresh_twice_writes_once`).
7. **Scale-out:** two instances refreshing at once -> one run (lease), and even if both apply the same
   plan, one set of writes and one audit row per change (`test_two_appliers_one_set_of_writes`).
8. Graph unavailable / consent missing / throttled: the app keeps working on the stored list, the firm
   People tab says why in words, the CLI exits non-zero with the reason; no token, name or email in logs.

---

### Task 0: Step 0 gates (branch, migration number, anchors, test database)

> **Revision 2:** binding over this task where they differ: R2.0 (section "Revision 2" above).

**Files:** none changed except the branch's first commit message.

- [ ] **Step 1: Branch.** From the main checkout:
  `git -C C:/Users/abindal/Documents/00_Python/CA_document_manager worktree add .claude/worktrees/people-directory -b feat/people-directory release/next2`
  (or from `main` if `release/next2` is merged there; record which).
- [ ] **Step 2: Migration number.** In the new worktree:
  `poetry run python -c "from backend import db; print([v for v, _ in db.MIGRATIONS])"`.
  - **Found 2026-12-06:** `[1..20, 22, 23, 24]` -> orchestrator deviation: Task 2 **appends** `(25, ...)`
    after `(24, ...)`; full-list asserts become `[*range(1, 21), 22, 23, 24, 25]` (the branches
    below are the original rule, kept for reference).
  - 21 absent and the numbers after 20 are exactly `[22]`, `[22, 23]` or `[23]` (submittals' 22 and / or
    the cell-lock plan's 23, `2026-12-06-cell-lock-live-updates.md`, merged first) -> Task 2 **inserts**
    `(25, ...)` right after `(20, ...)`; every full-list assert becomes the full sorted list
    (`list(range(1, 23))` or `list(range(1, 24))`; with only 23 present: `[*range(1, 22), 23]`); also
    read any note those plans left in this file's Task 2.
  - 21 already present (whatever it creates), or any other shape -> **stop and report** to the
    orchestrator; never pick another number. Check that no lock / presence table holds 21:
    `grep -n "presence\|cell_lock\|edit_lock" backend/db.py` must show nothing numbered 21.
- [ ] **Step 3: Lock classes.** `grep -n "_LOCK_CLASS *=" backend/*.py`: expect 1 and 3 (and 4 if
  submittals merged). This plan adds none. A class-3 use other than member initials -> stop and report.
- [ ] **Step 4: Anchors by symbol** (record file:line in the commit message): `def member_role`,
  `def remove_member`, `def _derive_initials`, `def upsert_member`, `def memberships`,
  `def require_admin`, `def require_firm_viewer`, `def project_access`, `_NO_PREWARM =`,
  `_GENERATION_NEUTRAL =`, `_GENERATION_SELF =`, `COUNT_TABLES =`, `DATA_TABLES =`,
  `PROJECT_DATA_TABLES =`, `MIGRATIONS = [`, `def get_internal_values`, `def internal_stamp`,
  `def internal_column_values`, `def conditions_since`, `AVAILABLE_TYPES`, `ADMIN_TABS`,
  `list(range(1, `, `class Scheduler`, `PROJECT_ID_RE`.
- [ ] **Step 5: Test database** `cadocmgr_test_people` (Global Constraints), then one PG run of
  `tests/test_db.py -rs` with the full prefix: no skipped `db` test.
- [ ] **Step 6: Release cut** (Task 5b rule): phase 1 is on `release/next2`; record `release cut:
  phase 1 first` unless the user answered Q12 "together" and phase 1 is not on `main`.
- [ ] **Step 7 (you, optional, read-only, needs your OK):** probe what your own Azure CLI sign-in can
  read, to know whether local rehearsal can use Graph (Task 2b) or must use the CSV:
  `az rest --method get --url "https://graph.microsoft.com/v1.0/users?\$select=id,userType,accountEnabled&\$top=5"`.
  Expected: five users with `accountEnabled` present. Absent `accountEnabled` or a 403 -> local
  rehearsal uses the CSV path; production is unaffected (managed identity + app role, Task 10).
- [ ] **Step 8: Commit** (empty allowed) `chore(people): step 0 gates` with the recorded values.

**What can go wrong**
- *Submittals merges between Step 2 and Task 2:* Task 2 re-runs Step 2 before editing `db.py`
  (hot-file rule) and follows the matching branch of Step 2.
- *A database already recorded 25 for something else* (a local experiment): `migrate()` would skip
  ours silently; `test_migration_25_objects_exist` catches it; recovery = recreate `cadocmgr_test`,
  `cadocmgr_test_people`, `cadocmgr_dev` (`scripts/local_db_setup.py`, then `scripts/local_db_refresh.py`).

---

#### Revision deltas for Task 1 (binding over the Task 1 text below)

- `KINDS = ("staff", "outside_person", "company")` (`member` renamed `staff`: a firm person on this
  project). `check_person_input` refuses `staff` with `kind_not_allowed` (staff are assigned from the
  firm list, Task 3 `assign_firm_person`).
- `STATUSES = ("active", "inactive", "firm_inactive", "former")`; `status_of(inactive_at, firm_status)`:
  `former` when `firm_status == "left"`, else `firm_inactive` when `"inactive"`, else `inactive` when
  `inactive_at`, else `active`. `display_suffix`: `""`, `" (inactive)"` for both `inactive` and
  `firm_inactive`, `" (former)"`. `assignable`: `firm_inactive` -> `person_inactive` (the route adds
  `scope: "firm"` so the words say "inactive at NYA").
- New `firm_name(f: dict) -> str`: `nameOverride` or Entra `displayName` or `"{given} {surname}"`;
  never the email or UPN; empty -> `""` (callers word it "Name not set").
- New `default_firm_initials(given, surname, display) -> str`: `initials.default_initials(f"{given}
  {surname}")` when both are present (so "Siow, Eleanor" with given Eleanor / surname Siow -> "ES"),
  else `initials.default_initials(display)`; and `pick_firm_initials(given, surname, display, taken,
  typed) -> str` (typed -> `check_initials` 1-4 and `initials_taken` when in `taken`; else
  `unique_initials(...)` over `taken`; nothing derivable -> `PersonInputError("initials_required")`).
- `person_label` for `staff`: `firm_name` + `" (INI)"`; no name -> `"Invited member"` (never the email).
- `match_person_text` / `match_person_cell` run over `list_directory` people of every kind; a staff
  person's `initialsHistory` includes their firm reservations and their project reservations.
- Added tests: `test_status_precedence_left_over_firm_inactive_over_project`,
  `test_firm_name_never_email`, `test_default_firm_initials_uses_given_and_surname`,
  `test_pick_firm_initials_skips_taken`, `test_check_person_input_refuses_staff`.

### Task 1: Pure people rules (`backend/people_directory.py`)

**Files:**
- Create: `backend/people_directory.py`
- Test: `tests/test_people_directory.py`

**Interfaces (Produces):**
- `KINDS = ("member", "outside_person", "company")`; `STATUSES = ("active", "inactive", "former")`
- `MAX_NAME = 200` (same as `MAX_MEMBER_NAME_LENGTH`, `store.py:229`), `MAX_COMPANY = 120`,
  `MAX_PEOPLE_PER_PROJECT = 2000`
- `check_person_input(kind: str, *, name, company=None, email=None, initials=None) -> dict`
  (outside_person: name required, company optional, email optional and validated with
  `store.check_email` rules; company: name required = the label, company/email must be empty;
  member: refused here (members are added through `upsert_member`); raises `PersonInputError(code)`
  with codes `name_required|name_too_long|company_too_long|bad_email|kind_not_allowed|bad_initials`)
- `COMPANY_MAX_INITIALS = 8` (converge r4.2) and `check_company_initials(value) -> str`: trimmed,
  uppercased, 1-8 letters A-Z, else `ValueError` (same message shape as `initials.check_initials`;
  `check_person_input` maps it to `bad_initials`). Members and outside people keep
  `initials.check_initials` (1-4) unchanged.
- `default_person_initials(kind, name) -> str`: company whose label is **one token** (no whitespace)
  of 1-`COMPANY_MAX_INITIALS` letters A-Z after folding ("HDR", "OTIS", "CDC", "SCHUFF", "PACIFIC")
  -> the folded label itself; otherwise `initials.default_initials(name)` ("Side Plate" -> "SP",
  "Hennebery Eddy Architects" -> "HEA", "Eleanor Siow" -> "ES"). Converge r4.2: the old 1-4 limit
  turned "SCHUFF" into "S", and the INC 3 log "Engr" (Task 9), the tally chips (Task 9b) and
  `display_initials` (Task 5) all print the initials.
- `pick_initials(kind, name, taken: set[str], typed: str | None) -> str`: typed -> `check_initials`
  (company: `check_company_initials`) and raise `PersonInputError("initials_taken")` when in `taken`;
  else the company's one-token label when free, otherwise `unique_initials` (the standard default +
  extension rules, at most 4 characters); "" when nothing can be derived ->
  `PersonInputError("initials_required")`
- `status_of(inactive_at, left_at) -> str` (`former` wins)
- `person_label(p: dict) -> str`: `"Eleanor Siow (ES)"`; company `"HDR"` when the label equals the
  initials, else `"Hennebery Eddy (HBW)"`; member without a name -> `"Invited member"` (never the email)
- `display_suffix(status) -> str`: `""`, `" (inactive)"`, `" (former)"`
- `search_key(p) -> str` (casefolded name + initials + company, accents folded) and
  `sort_key(p)` (status active first, then kind member/outside/company, then name casefold)
- `assignable(p, *, allow_inactive: bool) -> str | None`: `None` when assignable, else the refusal
  code `person_inactive|person_former|person_unnamed`
- `match_person_text(people: list[dict], text: str) -> tuple[str | None, str]`: maps **one part**
  ("ES", "es ", "Eleanor Siow") to a person id. Order: exact initials match (folded, current
  initials **or** any `initialsHistory` entry, since reservations are forever and a reservation
  names exactly one person), else exact folded full-name match, else `None`. Returns
  `(id, "initials"|"name")` or `(None, "unmatched"|"ambiguous"|"empty")` (two people with the same
  folded name = ambiguous; never guesses). Status is not considered here (an inactive match is
  reported as such by the caller).
- `MAX_PERSONS_PER_VALUE = 8` (the real log's longest team is 4: "CB, YH, HDR, SCHUFF").
- `match_person_cell(people, text) -> CellMatch(ids: list[str] | None, result, parts: list[tuple[str,
  str]])`: maps one whole typed / imported **cell** to an ordered person list (round 2: 1,929 of the
  INC 3 log's 4,136 "Engr" cells name a team). First the whole trimmed cell as one part (so a name
  such as "J. Smith" or a company label with "&" still matches whole); if that does not resolve,
  split on `,`, `;`, `/`, `+`, `&`, ` w/ `, ` and `, and `. ` / a `.` between letters
  ("YH. AM", "YH.AM"; case-insensitive, whitespace collapsed), drop empty parts, match each part.
  `result = "matched"` only when **every** part resolves (ids in cell order, duplicates dropped,
  first = lead); otherwise `"unmatched"` / `"ambiguous"` for the **whole** cell (never a partial
  list) with `parts` = each part and its own result, so the report names the part that failed
  ("JB w/ XQ: XQ matches nobody"). More than `MAX_PERSONS_PER_VALUE` parts -> `"too_many"`. Empty ->
  `"empty"`. Used by the Text -> Person conversion (Task 5b) and later by the Excel-log import.

- [ ] **Step 1: Write failing tests** in `tests/test_people_directory.py`:
  `test_company_label_is_default_initials` ("HDR" -> "HDR", "Side Plate" -> "SP", "Hennebery Eddy
  Architects" -> "HEA"), `test_company_label_up_to_eight_letters_is_initials` (converge r4.2: "SCHUFF" -> "SCHUFF",
  "PACIFIC" -> "PACIFIC", "AECOM-SF" -> "AECOMSF"; a 9-letter one-token label "SKANSKAUS" and a
  multi-word label -> name rule), `test_company_label_taken_falls_back_to_name_rule` ("HDR" taken ->
  `unique_initials` of the label), `test_check_company_initials` ("schuff" -> "SCHUFF"; 9 letters, a
  digit, "" refused; outside person typed "SCHUFF" -> `bad_initials`), `test_pick_initials_typed_taken_refused`, `test_pick_initials_auto_skips_reserved`
  (taken {"ES","ESI"} -> "ESIO"), `test_pick_initials_no_letters_requires_typed`,
  `test_check_person_input_rules` (parametrized per code), `test_status_former_wins`,
  `test_person_label_never_shows_email`, `test_assignable_matrix` (3 statuses x allow flag x unnamed),
  `test_search_key_folds_accents_and_case`, `test_match_person_text` (parametrized: current
  initials, old reserved initials, full name, case/space folding, same-name ambiguity, empty),
  `test_match_person_cell_real_log_shapes` (parametrized from the INC 3 log's real cells: "AG, AZ"
  -> [AG, AZ]; "AM, HDR" -> [AM, HDR company]; "YH. AM" -> [YH, AM]; "CB, YH, HDR, SCHUFF" -> 4
  ids in order; "JB w/ ES" -> [JB, ES]; "SJ/CB" -> [SJ, CB]; "AG, AG" -> [AG]; "JB w/ XQ" ->
  unmatched whole cell with parts naming XQ; "J. Smith" (a person named so) -> [that person] whole;
  9 parts -> too_many; "" -> empty).
- [ ] **Step 2: Run** `poetry run pytest tests/test_people_directory.py -q` -> FAIL (module missing).
- [ ] **Step 3: Implement** (pure; imports only `backend.initials` and `backend.store.check_email`).
- [ ] **Step 4: Run** same -> PASS; `poetry run pytest -n auto` green.
- [ ] **Step 5: Commit** `feat(people): pure directory rules`.

**As built (2026-12-06):** `check_person_input` returns `{kind, name, company, email, initials}`
(`initials` None = derive later); a company with a company or email field is refused with the new
code **`field_not_allowed`** (Task 4 / `lib/setup.js` word it); an unknown kind (incl. the old
`member`) -> `kind_not_allowed`. `person_label` of a named outside person / company without
initials is the bare name; an unnamed non-staff row -> "Unnamed person". `firm_name` reads both the
API keys (`nameOverride`, `displayName`, `givenName`) and the row keys (`name_override`, ...).
`match_person_cell` returns `CellMatch(ids, result, parts)`; `too_many` lists the parts with result
`""`; when a split part is unmatched and another ambiguous, the cell is `unmatched`.

**What can go wrong**
- Company label "AECOM-SF" folds to "AECOMSF" (7 letters, one token): becomes the initials (converge
  r4.2); the log then shows "AECOMSF" (initials are letters only); the PM can type "AECOM" instead (the
  dialog shows the proposal before saving). A label over 8 letters or of several words uses the name
  rule ("Side Plate" -> "SP"); the PM can type up to 8 letters.
- Initials with digits from `unique_initials` ("ES2") can't be typed back (`check_initials` letters
  only): same contract as members today (`store.py:1866-1871`); the UI never resubmits an unchanged
  value.
- Name folding differs between server and client search: the client mirrors `search_key` in
  `frontend/src/lib/people.js` with a shared fixture table (Task 7 test uses the same cases).
- *Splitting a name that holds a separator* ("Smith & Jones" company, "J. Smith"): the whole cell is
  tried as one part first, so a directory entry with that exact label wins over the split; a
  split is only used when the whole cell matches nobody, and every part must then resolve.
- *A company label longer than four letters in a team cell* ("SCHUFF"): matches by its initials,
  which equal the label (converge r4.2; before, it matched by folded name and the stored initials "S"
  then replaced "SCHUFF" in the log, the tally and the comparison); covered by the real-shape test and
  `test_company_label_up_to_eight_letters_is_initials`.


### Task 1b: Pure Entra mapping and refresh plan (`backend/entra_people.py`)

> **Revision 2:** binding over this task where they differ: R2.3, R2.9 (U12 `no_account_enabled`) (section "Revision 2" above).

Parallel-safe with Task 1 (own files, pure: imports only `backend.people_directory`, `backend.initials`
and the standard library).

**Files:**
- Create: `backend/entra_people.py`
- Test: `tests/test_entra_people.py`, fixtures `tests/data/entra_users_page1.json`,
  `tests/data/entra_users_page2.json`, `tests/data/entra_users_download.csv` (invented people only:
  "Ada Example", room "Conference Room 3", a guest `ada_other.com#EXT#@...`, a disabled account, a user
  with no given / surname; never real NYA data in git)

**Interfaces (Produces):**
- `GRAPH_SELECT = ("id", "displayName", "givenName", "surname", "userPrincipalName", "mail",
  "accountEnabled", "userType", "jobTitle", "department", "createdDateTime")`,
  `GRAPH_FILTER = "userType eq 'Member'"`, `GRAPH_PAGE_SIZE = 999`.
- `@dataclass(frozen=True, slots=True) class EntraUser: oid: str; upn: str; mail: str; display_name:
  str; given_name: str; surname: str; job_title: str; department: str; account_enabled: bool | None;
  user_type: str; created_at: datetime | None` (`upn` / `mail` lower-cased and trimmed; strings capped
  at 200 characters; `account_enabled` None when the source did not carry it).
- `from_graph(obj: dict) -> tuple[EntraUser | None, str | None]`: `(user, None)` or `(None,
  reason)` with reasons `no_id` (missing / not a GUID), `guest` (`userType == "Guest"` or `#ext#` in
  the UPN), `no_upn`.
- `CsvFormatError(code, columns)`; `CSV_ALIASES`: header folded (lower-case, `[...]` suffix removed,
  spaces / underscores removed) -> field: `objectid|id -> oid`, `userprincipalname -> upn`,
  `displayname|name -> display_name`, `givenname|firstname -> given_name`, `surname|lastname ->
  surname`, `mail|email -> mail`, `usertype -> user_type`, `jobtitle -> job_title`, `department ->
  department`, `accountenabled|blocksignin -> account_enabled` (`blocksignin` is inverted; `Yes/No`,
  `True/False` accepted). `parse_users_csv(data: bytes, *, max_rows=20000, max_bytes=5_000_000) ->
  CsvResult(users: list[EntraUser], skipped: list[tuple[int, str]], ignored_columns: list[str])`:
  UTF-8 with or without BOM; a leading `version:` line is skipped; requires `oid` and `upn` columns else
  `CsvFormatError("missing_columns", [...])`; too big -> `CsvFormatError("too_large")`; a duplicate
  object id -> later row skipped (`duplicate`); only the aliased columns are read, every other column
  name is listed in `ignored_columns` (so the Admin sees "Phone and address columns were ignored")
  and its values are never kept.
- `suggest_review(u: EntraUser, *, domains: frozenset[str]) -> tuple[str, str] | None`:
  `("leave_out", code)` with `code` in `no_person_name` (no given name and no surname),
  `disabled` (`account_enabled is False`), `outside_domains` (`domains` set and neither UPN nor mail
  domain in it), else None. **Suggestions only**; never applied by code.
- `@dataclass class FirmRow`: the subset of a stored firm person the plan needs (`id, oid, upn, mail,
  display_name, given_name, surname, job_title, department, entra_state, source`).
- `plan_refresh(existing: list[FirmRow], users: list[EntraUser], *, complete: bool, domains:
  frozenset[str], now: datetime) -> RefreshPlan` with
  `RefreshPlan(adds: list[EntraUser], updates: list[tuple[str, dict]], links: list[tuple[str,
  EntraUser]], disabled: list[str], enabled: list[str], missing: list[str], back: list[str],
  skipped: dict[str, int], ambiguous: list[EntraUser], warnings: list[str])`:
  - match an Entra user to a stored row by `oid`; else by `upn` or `mail` **among rows with no oid**
    (exactly one -> `links`; several -> `ambiguous`, nothing linked or added for that user, warning
    `ambiguous_link`); else `adds`;
  - for a matched row: `updates` = Entra-owned fields that differ (`display_name, given_name, surname,
    upn, mail, job_title, department`; never `name_override`, initials, review state or firm status);
    `account_enabled` False on a row not `disabled` -> `disabled`; True on a `disabled` row ->
    `enabled`; a matched row in state `missing` -> `back`;
  - `missing` (only when `complete`): rows with an `oid` not in `users` and `entra_state != "missing"`;
    **guard**: when `missing` would exceed `max(5, 50 %)` of the stored rows that have an oid, `missing`
    is emptied and warning `missing_guard` added (a wrong filter or a half-empty tenant answer must
    never flag the whole firm);
  - guests and rows `from_graph` refused are counted in `skipped` by reason, never added.
- `plan_counts(plan) -> dict` (for logs, audit and the UI: numbers only, never names).

**As built (2026-12-06; binding for Tasks 2, 2b, 6, 8b; folds in R2.3, R3.1(a), R2.9 U12):**
- No `GRAPH_FILTER` (R2.3). `plan_refresh(existing, users, *, complete, domains=frozenset(),
  source="graph" | "csv", fields: frozenset | None = None, skipped: Mapping | None = None)`; no
  `now` (nothing in the plan depends on the clock: the UPN re-use check compares the Entra
  `createdDateTime` with the row's `created_at`). `run_csv` passes `source="csv"`,
  `fields=CsvResult.fields` (a CSV without a column never blanks it) and `complete=False`; the
  Graph path passes `ListResult.skipped` as `skipped`.
- `FirmRow` adds `firm_status`, `review_state`, `link_blocked`, `oid_source`, `created_at`,
  `link_candidate_oid` (defaults `active`, `new`, False, None, None, None).
- `RefreshPlan` adds `relinks: [(row id, EntraUser)]` (Graph + complete only, `oid_source 'csv'` rows),
  `states: {row id: new entra_state}` (every state write, incl. the quiet `unknown -> enabled` of a
  linked backfill row; `disabled` / `enabled` / `missing` / `back` stay the audited events),
  `link_candidates: [(row id, oid)]` (`upn_reused_candidate`: write `link_candidate_oid`),
  `blocks: [(old row id, new user's oid)]` (`upn_reused`: set `link_blocked` on the old row, R3.1(a)),
  `suggestions: {added oid: code}`, `seen_oids` (sorted oids of matched + added users, for the
  set-based `entra_seen_at` update). `updates` keys are `FirmRow` names (`mail` = `firm_people.email`).
- `CsvFormatError(code, columns, found)`: `columns` = the missing required columns in the admin
  center's words ("Object ID", "User principal name"), `found` = the header it has; codes
  `missing_columns | too_large | bad_encoding` (not UTF-8: loud, never guessed). `CsvResult` adds
  `warnings` (`no_account_enabled`) and `fields`; `skipped` reasons `bad_object_id | no_upn | guest |
  duplicate` with the file's line number. Alias `createddatetime -> created_at` added.
- `plan_counts` keys: `adds, links, relinks, updates, disabled, enabled, missing, back, ambiguous,
  linkCandidates, blocks, suggestions, skipped {reason: n}`.

- [ ] **Step 1: Failing tests** (`tests/test_entra_people.py`): `test_from_graph_lowercases_and_caps`,
  `test_from_graph_refuses_guest_and_missing_id`, `test_csv_parses_download_users_headers` (fixture
  headers as the admin center writes them, incl. `objectId` and the preview's spaced names "User
  principal name"), `test_csv_ignores_and_lists_other_columns` (phone / address columns listed in
  `ignored_columns`, values absent from every `EntraUser`), `test_csv_missing_columns_named`,
  `test_csv_bom_and_version_line`, `test_csv_block_sign_in_inverted`, `test_csv_too_large`,
  `test_suggest_review_codes` (parametrized; room "Conference Room 3" with no given / surname ->
  `no_person_name`), `test_plan_matches_by_oid_first`, `test_plan_links_by_upn_only_without_oid`,
  `test_plan_upn_reuse_never_links_to_row_with_other_oid` (stored row oid A, UPN x; Entra user oid B,
  UPN x -> `adds`, not `links`), `test_plan_ambiguous_link_skips_user`,
  `test_plan_updates_entra_fields_only` (name override / initials / statuses never in `updates`),
  `test_plan_disabled_enabled_missing_back`, `test_plan_partial_list_marks_nobody_missing`
  (`complete=False`), `test_plan_missing_guard` (60 % missing -> none marked, warning),
  `test_plan_is_deterministic` (same input, any order -> same plan), `test_plan_counts_have_no_names`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_entra_people.py -q` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** -> PASS; fast suite green.
- [ ] **Step 5: Commit** `feat(people): pure Entra user mapping and refresh plan`.

**What can go wrong**
- *Display name in "Last, First" form or with a suffix ("Eleanor Siow (NYA)"):* initials come from
  given name + surname when both exist (Task 1 delta); the shown name is the Entra display name until an
  Admin sets a name override (Task 8b).
- *Shared mailboxes, rooms and service accounts are `userType Member`:* they arrive as "Not yet
  reviewed" with a `no_person_name` / `disabled` suggestion; the Admin's one-time prune leaves them out
  (Task 8b "Apply suggestions"); they never reach a project picker (only kept people do, plus new
  people found by search; Task 4 candidates).
- *CSV exported with a filter on* (the admin center exports the filtered list): CSV imports are never
  `complete`, so nobody is marked missing from a filtered file.
- *Header names change in the admin center's preview download:* aliases cover both known forms; an
  unknown required header fails loudly naming the columns it found.

### Task 2: Migration 25 + firm store (hot files, part 1)

> **Revision 2:** binding over this task where they differ: R2.1, R2.2, R2.3, R2.4, R2.5, R2.6, R2.7 (section "Revision 2" above).

**Files:**
- Step 0: re-run Task 0 Step 2 (append or insert-before-22).
- Modify: `backend/db.py` (`_MIGRATION_PEOPLE_DIRECTORY` = DDL + `_BACKFILL_FIRM_PEOPLE` +
  `_BACKFILL_DIRECTORY` + `_CHECK_PEOPLE_BACKFILL`, the `(25, ...)` entry, `DATA_TABLES`, helpers
  `firm_backfill_id(oid, key)` and `member_person_id(pid, key)`), `backend/store.py` (protocol,
  `PROJECT_DATA_TABLES`, exceptions `PersonConflict(code, person)`, `StalePerson(current)`,
  `FirmRefreshBusy`), `backend/pg_store.py` (firm methods, `FIRM_LOCK_KEY = _lock_key("#firm")`,
  `_lock_firm_initials(conn)`), `tests/fakes.py` (`InMemoryStore` + `_GENERATION_NEUTRAL`),
  `backend/local_db.py` (`COUNT_TABLES` += `firm_people`, `directory_people`)
- Test: `tests/test_store_contract.py`, `tests/test_migration_25_lock.py`

**Migration (expand-only; a comment block above it says why `lock_timeout`: the foreign keys to
`projects` and the new column + FK on `project_members` take locks that wait for the old instance's
transactions; with `statement_timeout = 0` during `migrate` they would queue every later write behind
them with no limit; same rule as migrations 17 and 20):**
```sql
SET LOCAL lock_timeout = '5s';
CREATE TABLE firm_people (
    id               text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{12}$'),
    entra_oid        text CHECK (entra_oid = lower(entra_oid)),
    upn              text CHECK (upn = lower(upn)),
    email            text CHECK (email = lower(email)),
    display_name     text,
    given_name       text,
    surname          text,
    job_title        text,
    department       text,
    name_override    text,
    initials         text CHECK (initials = upper(initials)),
    review_state     text NOT NULL DEFAULT 'new' CHECK (review_state IN ('new', 'kept', 'excluded')),
    firm_status      text NOT NULL DEFAULT 'active' CHECK (firm_status IN ('active', 'inactive', 'left')),
    status_at        timestamptz,
    status_by        text,
    source           text NOT NULL CHECK (source IN ('entra', 'csv', 'member', 'manual')),
    entra_state      text NOT NULL DEFAULT 'unknown'
                     CHECK (entra_state IN ('enabled', 'disabled', 'missing', 'unknown')),
    entra_seen_at    timestamptz,
    entra_changed_at timestamptz,
    entra_created_at timestamptz,
    version          int NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL,
    CHECK ((status_at IS NULL) = (status_by IS NULL))
);
CREATE UNIQUE INDEX firm_people_oid ON firm_people (entra_oid) WHERE entra_oid IS NOT NULL;
CREATE INDEX firm_people_upn ON firm_people (upn) WHERE upn IS NOT NULL;
CREATE INDEX firm_people_email ON firm_people (email) WHERE email IS NOT NULL;
CREATE TABLE firm_initials (
    initials       text PRIMARY KEY CHECK (initials = upper(initials) AND initials <> ''
                                           AND char_length(initials) <= 4),
    firm_person_id text NOT NULL REFERENCES firm_people (id),
    reserved_at    timestamptz NOT NULL,
    reserved_by    text NOT NULL
);
CREATE INDEX firm_initials_person ON firm_initials (firm_person_id);
CREATE TABLE firm_directory_sync (
    id               int PRIMARY KEY CHECK (id = 1),
    lease_holder     text,
    lease_until      timestamptz,
    last_trigger     text,
    last_started_at  timestamptz,
    last_finished_at timestamptz,
    last_status      text CHECK (last_status IN ('ok', 'warning', 'error')),
    last_error       text,
    last_counts      jsonb NOT NULL DEFAULT '{}',
    last_success_at  timestamptz
);
INSERT INTO firm_directory_sync (id) VALUES (1) ON CONFLICT DO NOTHING;
CREATE TABLE directory_people (
    project_id     text NOT NULL REFERENCES projects (id),
    id             text NOT NULL CHECK (id ~ '^[0-9a-f]{12}$'),
    kind           text NOT NULL CHECK (kind IN ('staff', 'outside_person', 'company')),
    firm_person_id text REFERENCES firm_people (id),
    name           text,
    company        text,
    email          text,
    initials       text CHECK (initials = upper(initials)),   -- staff: project-only override, else NULL
    inactive_at    timestamptz,
    inactive_by    text,
    version        int NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL,
    PRIMARY KEY (project_id, id),
    CHECK ((kind = 'staff') = (firm_person_id IS NOT NULL)),
    CHECK (kind = 'staff' OR (name IS NOT NULL AND initials IS NOT NULL)),
    CHECK (kind <> 'staff' OR (name IS NULL AND company IS NULL AND email IS NULL)),
    CHECK ((inactive_at IS NULL) = (inactive_by IS NULL))
);
CREATE UNIQUE INDEX directory_people_staff ON directory_people (project_id, firm_person_id)
    WHERE firm_person_id IS NOT NULL;
CREATE INDEX directory_people_firm ON directory_people (firm_person_id) WHERE firm_person_id IS NOT NULL;
CREATE TABLE directory_initials (
    project_id  text NOT NULL,
    initials    text NOT NULL CHECK (initials = upper(initials) AND initials <> ''
                                     AND char_length(initials) <= 8),  -- companies up to 8 (converge r4.2)
    person_id   text NOT NULL,
    reserved_at timestamptz NOT NULL,
    reserved_by text NOT NULL,
    PRIMARY KEY (project_id, initials),
    FOREIGN KEY (project_id, person_id) REFERENCES directory_people (project_id, id)
);
CREATE INDEX directory_initials_value ON directory_initials (initials);
ALTER TABLE project_members ADD COLUMN firm_person_id text REFERENCES firm_people (id);
CREATE INDEX project_members_firm ON project_members (firm_person_id) WHERE firm_person_id IS NOT NULL;
```
Data steps (separate constants, appended to the DDL string; precedent `_PIN_LEGACY_RECEIVED` /
`_BACKFILL_CLOSED_RFIS`, run directly by the backfill test; rerunnable):
```sql
-- _BACKFILL_FIRM_PEOPLE: one firm person per signed-in account (by object id), then one per email that
-- has never signed in and is not already a firm UPN/email. Ids are deterministic (db.firm_backfill_id;
-- the Python helper and this SQL must agree, drift-guard test). Existing members are known staff:
-- review 'kept', source 'member', Entra state 'unknown' until the first refresh links them.
INSERT INTO firm_people (id, entra_oid, upn, email, display_name, review_state, firm_status, source,
                         created_at, created_by, updated_at, updated_by)
SELECT DISTINCT ON (lower(m.entra_oid))
       substr(md5('firm/oid/' || lower(m.entra_oid)), 1, 12), lower(m.entra_oid), m.user_key, m.user_key,
       NULLIF(m.display_name, ''), 'kept', 'active', 'member', m.added_at, m.added_by, now(), 'migration-25'
FROM project_members m WHERE m.entra_oid IS NOT NULL
ORDER BY lower(m.entra_oid), (m.display_name IS NULL OR m.display_name = ''), m.added_at
ON CONFLICT DO NOTHING;
INSERT INTO firm_people (id, upn, email, display_name, review_state, firm_status, source,
                         created_at, created_by, updated_at, updated_by)
SELECT DISTINCT ON (m.user_key)
       substr(md5('firm/key/' || m.user_key), 1, 12), m.user_key, m.user_key, NULLIF(m.display_name, ''),
       'kept', 'active', 'member', m.added_at, m.added_by, now(), 'migration-25'
FROM project_members m
WHERE m.entra_oid IS NULL
  AND NOT EXISTS (SELECT 1 FROM firm_people f WHERE f.upn = m.user_key OR f.email = m.user_key)
ORDER BY m.user_key, (m.display_name IS NULL OR m.display_name = ''), m.added_at
ON CONFLICT DO NOTHING;
UPDATE project_members m SET firm_person_id = f.id
FROM firm_people f
WHERE m.firm_person_id IS NULL
  AND ((m.entra_oid IS NOT NULL AND f.entra_oid = lower(m.entra_oid))
       OR (m.entra_oid IS NULL AND f.entra_oid IS NULL AND f.upn = m.user_key));
-- firm initials: each firm person's initials from their earliest membership that has some; a value
-- already reserved by another firm person stays a project-only override for this one (reported)
INSERT INTO firm_initials (initials, firm_person_id, reserved_at, reserved_by)
SELECT DISTINCT ON (upper(m.initials)) upper(m.initials), m.firm_person_id, now(), 'migration-25'
FROM (SELECT DISTINCT ON (firm_person_id) firm_person_id, initials, added_at FROM project_members
      WHERE firm_person_id IS NOT NULL AND initials IS NOT NULL AND initials <> ''
      ORDER BY firm_person_id, added_at) m
ORDER BY upper(m.initials), m.added_at
ON CONFLICT DO NOTHING;
UPDATE firm_people f SET initials = i.initials
FROM firm_initials i WHERE i.firm_person_id = f.id AND f.initials IS NULL;

-- _BACKFILL_DIRECTORY: every membership gets its staff directory row (id = db.member_person_id(pid,
-- key) = md5(pid || '/' || key)[:12], unchanged from the earlier plan), an override when the member's
-- project initials differ from the firm initials, and a project reservation of the member's initials
INSERT INTO directory_people (project_id, id, kind, firm_person_id, initials,
                              created_at, created_by, updated_at, updated_by)
SELECT m.project_id, substr(md5(m.project_id || '/' || m.user_key), 1, 12), 'staff', m.firm_person_id,
       CASE WHEN m.initials IS NOT NULL AND m.initials <> ''
                 AND upper(m.initials) IS DISTINCT FROM f.initials THEN upper(m.initials) END,
       m.added_at, m.added_by, now(), 'migration-25'
FROM project_members m JOIN firm_people f ON f.id = m.firm_person_id
ON CONFLICT DO NOTHING;
INSERT INTO directory_initials (project_id, initials, person_id, reserved_at, reserved_by)
SELECT m.project_id, upper(m.initials), d.id, now(), 'migration-25'
FROM project_members m JOIN directory_people d
  ON d.project_id = m.project_id AND d.firm_person_id = m.firm_person_id
WHERE m.initials IS NOT NULL AND m.initials <> ''
ON CONFLICT DO NOTHING;

-- _CHECK_PEOPLE_BACKFILL: fail loudly (the migration's transaction rolls back, DbState retries and
-- logs) when any member is left without a firm person or a directory row, or a member's initials are
-- reserved in their project by someone else
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM project_members WHERE firm_person_id IS NULL)
     OR EXISTS (SELECT 1 FROM project_members m WHERE NOT EXISTS (
                  SELECT 1 FROM directory_people d
                  WHERE d.project_id = m.project_id AND d.firm_person_id = m.firm_person_id))
     OR EXISTS (SELECT 1 FROM project_members m
                JOIN directory_people d ON d.project_id = m.project_id AND d.firm_person_id = m.firm_person_id
                JOIN directory_initials i ON i.project_id = m.project_id AND i.initials = upper(m.initials)
                WHERE m.initials IS NOT NULL AND m.initials <> '' AND i.person_id <> d.id)
  THEN RAISE EXCEPTION 'migration 25: people backfill incomplete'; END IF;
END $$;
```
(Two member rows of one person with different emails and no object id stay two firm people; the
first Entra refresh links one by UPN and the other stays unlinked; Task 8b's "Possible duplicates"
filter lists rows sharing a folded name where at least one has no object id; nothing is merged
automatically: the Admin marks the stray assignment inactive and leaves the stray row out.
Merging firm people is out of scope (Q23).)

**Interfaces (Produces, Store protocol; every write audited in the same transaction, `project_id NULL`
for firm events; `version` compare-and-set on every row an editor changes; firm initials lock
first whenever initials are read for a decision or written):**
- `list_firm_people() -> list[dict]`: every firm person (all review states and statuses) with keys
  `id, name (firm_name), displayName, nameOverride, givenName, surname, upn, email, jobTitle,
  department, initials, initialsHistory, reviewState, firmStatus, statusAt, statusBy, source,
  entraState, entraSeenAt, entraCreatedAt, suggestion ({code} or null, computed by
  `entra_people.suggest_review` from the stored fields and the configured domains), projects
  ([{projectId, name, role, projectStatus}] from `directory_people` + `project_members`; the project id
  is a key for links, never shown), version`. Two queries (people + memberships), no N+1.
- `firm_person(id) -> dict | None`; `find_firm_person(*, oid: str = "", emails: Iterable[str] = ())
  -> dict | None` (oid match first; email / UPN match only among rows with `entra_oid IS NULL`; several
  -> None + WARNING `ambiguous_firm_match` with counts only).
- `apply_firm_refresh(plan: RefreshPlan, *, source: Literal["entra", "csv"], by: str) -> dict` (one
  transaction): adds via `INSERT ... ON CONFLICT (entra_oid) WHERE entra_oid IS NOT NULL DO NOTHING
  RETURNING id` (id = `secrets.token_hex(6)`, retried once on a PK clash) with `review_state 'new'`,
  `entra_state` from `account_enabled` (`unknown` when None), no initials (given when kept, below);
  links `UPDATE ... SET entra_oid = %s WHERE id = %s AND entra_oid IS NULL RETURNING id`; updates guarded
  `WHERE (cols) IS DISTINCT FROM (new)`; state changes guarded the same way; `entra_seen_at` moves at
  most once per Pacific day per row (so a quiet refresh writes almost nothing). One audit row per
  **returned** change (`firm_person_imported {name, upn}`, `firm_person_linked {name}`,
  `firm_person_entra_updated {name, fields: [...]}`, `firm_person_entra_disabled {name}`,
  `firm_person_entra_enabled {name}`, `firm_person_missing_in_entra {name}`,
  `firm_person_back_in_entra {name}`) and one summary `firm_directory_refreshed {source, counts,
  warnings}`. Returns the counts actually written (a second concurrent applier of the same plan writes
  and audits nothing but the summary with zero counts).
- `set_firm_review(changes: Sequence[dict], *, by: str) -> list[dict]` (`changes = [{id, state:
  "kept" | "excluded" | "new", version}]`, at most 2,000; all or nothing): any version mismatch ->
  `StalePerson([current...])`; leaving out (`excluded`) a person with an active or inactive project
  assignment -> `PersonConflict("person_on_projects", person)` ("Mark them inactive on their projects
  instead"); keeping a person without initials derives firm initials (`pick_firm_initials`, taken = all
  `firm_initials` + every `directory_initials` value held by another person) and reserves them (no
  derivable initials: kept without initials, listed under "Initials needed"); audit
  `firm_person_kept`, `firm_person_left_out`, `firm_person_back_to_review` (`{name, initials?}`).
- `set_firm_status(id, status: "active" | "inactive" | "left", *, expected_version, by) -> dict`
  (`SELECT ... FOR UPDATE`; no-op when unchanged: no audit); audit `firm_person_status_set {name, from,
  to, projects: n}`. Never touches project rows (statuses are derived).
- `set_firm_person(id, *, expected_version, by, name_override: str | None = None, initials: str | None
  = None) -> dict`: name override (trimmed, max 200; `""` clears; audit `firm_person_renamed {from,
  to}`); initials (typed, `check_initials` 1-4): held by another firm person (current or old) or by
  another person in any project's `directory_initials` -> `ValueError(INITIALS_TAKEN)` with the holder's
  label and project name; else reserve in `firm_initials`, set `firm_people.initials`, and for every
  staff row of this person **without** an override reserve the value in that project and mirror it into
  `project_members.initials`; old values stay reserved (audit `firm_person_initials_set {name, from,
  to}`).
- `add_firm_person_manual(*, email, name, initials=None, by) -> dict` (Admin, for someone not yet in
  Entra or when Graph is off): `source 'manual'`, `review_state 'kept'`, email must not match a firm
  person's UPN / email -> `PersonConflict("person_exists", existing)`; audit `firm_person_added`.
- `claim_firm_refresh(holder: str, *, lease_seconds: int = 600, trigger: str) -> bool`: `UPDATE
  firm_directory_sync SET lease_holder = %s, lease_until = now() + make_interval(secs => %s),
  last_trigger = %s, last_started_at = now() WHERE id = 1 AND (lease_until IS NULL OR lease_until <
  now()) RETURNING 1`; `finish_firm_refresh(holder, *, status, counts, error=None) -> None` (writes the
  result and clears the lease **only** `WHERE lease_holder = %s`; `last_success_at = now()` on
  `ok`/`warning`); `firm_refresh_state() -> dict` (`running` = lease held and not expired, `lastTrigger,
  lastStartedAt, lastFinishedAt, lastStatus, lastError (code), lastCounts, lastSuccessAt`).
- `firm_initials_taken() -> set[str]` (helper for the CLI dry run; read-only).

- [ ] **Step 1: Write failing contract tests** (both stores unless marked):
  `test_migration_25_is_additive` (word scan as the neighbours; the backfill and check constants are in
  the migration string; `"directory_people" in PROJECT_DATA_TABLES`; `DATA_TABLES` order:
  `directory_initials < directory_people < projects`, `firm_initials < firm_people`,
  `project_members < firm_people`, `directory_people < firm_people`),
  `test_migration_25_sets_lock_timeout` (the `(25, ...)` entry starts with `SET LOCAL lock_timeout = '5s';`),
  `test_migration_25_objects_exist` (Postgres: `to_regclass` of the five tables and the indexes
  `firm_people_oid`, `directory_people_staff`, the column `project_members.firm_person_id` in
  `information_schema.columns`, the `firm_directory_sync` row with id 1, `schema_migrations` has 25),
  `test_migration_25_backfill_people` (pattern of `_migrate_12`: Postgres clears the new tables and
  `project_members.firm_person_id`, inserts members: two projects, one person signed in to both (same
  oid, different `user_key` casing), one invited only, one with initials ES in project A and ESI in
  project B, two different people both "ES" in different projects; executes the three constants
  directly; asserts one firm person per oid / per never-signed-in email, every member linked, a
  directory row per membership, firm initials ES for the earlier member, the other "ES" person with
  no firm initials but a project override "ES" in their project, every member's initials reserved in
  its project by its own row; a rerun adds nothing; the fake gets `_migrate_25()` doing the same),
  `test_migration_25_check_raises_on_foreign_reservation` (Postgres: a planted reservation of a member's
  initials held by another row -> the DO block raises), `test_firm_backfill_id_matches_sql_md5`,
  `test_member_person_id_matches_sql_md5` (drift guards),
  `test_apply_refresh_adds_new_people_unreviewed_without_initials`,
  `test_apply_refresh_links_member_by_upn_and_keeps_review_state`,
  `test_apply_refresh_never_changes_status_or_review` (a `left` person disabled in Entra stays `left`;
  a `kept` person stays `kept`),
  `test_apply_refresh_updates_entra_fields_only_when_changed` (second apply of the same plan: zero
  writes, zero audit rows except the summary), `test_refresh_twice_writes_once`,
  `test_two_appliers_one_set_of_writes` (Postgres: two connections apply the same plan with a barrier
  before commit: each person added once, one audit row per change),
  `test_apply_refresh_audit_has_no_oid_or_email` (audit details name people by display name only),
  `test_set_firm_review_keep_derives_initials`, `test_set_firm_review_stale_all_or_nothing`,
  `test_leave_out_person_on_projects_refused`, `test_set_firm_status_audited_noop_when_same`,
  `test_set_firm_person_initials_reserved_firm_and_projects` (ES -> ESI: both reserved to them; ESI
  mirrored into each project without an override; another person typing ES -> `initials_taken`),
  `test_firm_initials_refused_when_held_in_a_project` (outside person "Ann Brown" holds "AB" in project
  A; a firm person typing AB -> `initials_taken` naming Ann Brown and project A),
  `test_add_firm_person_manual_duplicate_email`,
  `test_claim_firm_refresh_lease` (second claim refused while held; reclaimable after `lease_until`;
  finish by another holder does not clear the lease), `test_claim_firm_refresh_concurrent` (Postgres, two
  connections claim at once: exactly one wins),
  `test_firm_writes_do_not_move_view_generation`, `test_find_firm_person_oid_first_email_only_without_oid`
  (UPN re-use: row A has oid 1 and UPN x; `find_firm_person(oid=2, emails={x})` -> None),
  `test_list_firm_people_projects_two_queries`; bump every full-list range per Task 0
  (`[*range(1, 21), 22, 23, 24, 25]`: 21 is a gap; `db.migrate(pool) == [20, 22, 23, 24, 25]` in the migration 20 scratch test; the `[:9]` prefix check stays).
  Scratch-database lock test `tests/test_migration_25_lock.py` (`with make_scratch_db(23, "m25") as
  pool:` from `tests/scratch_db.py`; `upto` cuts the list by index: 23 entries = through 24): connection A holds `LOCK project_members IN ROW EXCLUSIVE MODE` in an open transaction; on B
  the migration string raises `psycopg.errors.LockNotAvailable` within ~6 s and leaves no new table and
  no `schema_migrations` row 25.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -k "migration_25 or firm or refresh" -n auto -q` -> FAIL.
- [ ] **Step 3: Implement** migration (in the position Task 0 decided), protocol (docstrings state the
  rules above), Postgres store, fake (`_GENERATION_NEUTRAL` += every firm method above),
  `PROJECT_DATA_TABLES`, `DATA_TABLES`, `COUNT_TABLES`.
- [ ] **Step 4: Run** fast suite green; Postgres: `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_store_contract.py tests/test_migrations_lint.py
  tests/test_db.py tests/test_migration_25_lock.py -rs` green, no skipped `db` test.
- [ ] **Step 5: Commit** `feat(people): migration 25 and firm store`.

**As built (2026-12-06; binding for Tasks 2b, 3, 4, 6, 8b):**
- Migration 25 = `_PEOPLE_DIRECTORY_DDL` (R2.1 + R3.3 columns, the C13 deferred FKs) +
  `_BACKFILL_FIRM_PEOPLE` + `_BACKFILL_DIRECTORY` + `_CHECK_PEOPLE_BACKFILL` (RAISE NOTICE only).
  Backfill details beyond R2.2 / R3.2: `user_key` is lower-cased into `upn` / `email`; an empty
  `entra_oid` counts as none; a member value over 8 characters gets `conflict_initials` (so it is
  counted and listed under "Initials needed"); step 3 (firm initials for a row) runs only for
  members **without** stored initials (a member whose own value clashed keeps NULL + its conflict:
  a PM picks, R3.3).
- Pure rules shared by both stores: `backend/firm_rules.py` (`FIRM_COLS`, `firm_view`,
  `firm_row`, `derive_firm_initials`, `check_review_changes`, `pick_match`, `seen_cutoff`,
  `AUDIT_ACTIONS`, ...). `backend/store.py` holds the exceptions: `PersonConflict(code, person)`,
  `StalePerson(current)` (a dict, or a list for a batch), `InitialsTaken(holder, project)` (a
  `ValueError` whose text is `initials_taken`: callers matching the old error keep working; the
  holder is a label, never an id or email; `project` None = NYA-wide), `FirmRefreshBusy`.
- Store methods (both stores, all in `_GENERATION_NEUTRAL`): `list_firm_people(*, domains)`,
  `firm_person(id, *, domains)`, `find_firm_person(*, oid, emails)` (R2.3 two modes, link-blocked
  rows never match), `firm_refresh_rows()` (the `FirmRow` list for `plan_refresh`),
  `firm_initials_taken()`, `people_backfill_gaps()` (for `/api/admin/health.peopleBackfillGaps`,
  Task 4), `apply_firm_refresh(plan, *, holder, source, by)` (fenced; returns `{status: "applied",
  counts, warnings}` or `{status: "lease_lost"}`), `_apply_plan` (Postgres, internal),
  `claim_firm_refresh` / `renew_firm_refresh` / `finish_firm_refresh` (returns bool) /
  `record_firm_refresh_outcome` / `firm_refresh_state`, `set_firm_review`, `set_firm_status`,
  `set_firm_person`, `add_firm_person_manual`, `resolve_firm_link` (R2.3, store part).
  `firm_view` adds `linked` and `linkCheck` (booleans; the object id is never returned).
- `pg_store._lock_people(conn, project_ids, *, firm_person_ids=())`: firm lock, then the project
  locks of `project_ids` plus the projects where those firm people have staff rows (read under the
  firm lock), sorted. Task 3 moves every `_lock_initials` caller onto it and adds
  `test_lock_initials_only_in_lock_people`.
- **Left for Task 3:** R3.4's re-key of a blocked person's member rows to `former:<directory id>`
  (Task 2's apply sets `link_blocked` + audit only), `unregister_existing`'s directory check, the
  heal, `member_access` / `firm_left`.
- The refresh audit summary `firm_directory_refreshed.counts` holds the **written** counts
  (`firm_rules.WRITE_COUNTS`); planned-but-not-written numbers (ambiguous, skipped) stay in the
  run's `finish_firm_refresh(counts=...)` (Task 2b).
- Admin portal: every firm action has a label (group "Members and access"); summaries that
  resolve `{person}` to the current name are Task 4.
- Local copies (R2.7 S11): `local_db.FIRM_SCRUB_SQL` runs in the refresh when `firm_people`
  exists; `COUNT_TABLES` += `firm_people`, `directory_people`.

**What can go wrong**
- *Migration number clash / skipped migration:* Task 0 Step 2; `test_migration_25_objects_exist`;
  recovery = recreate the local databases.
- *Deploy blocked by a long transaction on the old instance:* `lock_timeout = '5s'`; the attempt rolls
  back whole, `DbState` logs and retries, the old instance keeps serving.
- *Two firm people for one human* (signed in under two emails before oids were recorded, or a typo
  invite): the backfill never guesses; Task 8b lists "Possible duplicates" (same folded name) and the
  Admin leaves the stray one out (refused while it holds project assignments: mark it inactive there
  first; Q23).
- *Two different people with the same initials in two projects* (allowed before): the earlier member
  keeps them as firm initials; the other keeps them as a **project-only override** in their project
  and gets no firm initials ("Initials needed" in Task 8b); logs and exports keep printing what they
  printed before.
- *md5 id collision in the backfill:* the PK makes the migration fail loudly inside its transaction;
  probability ~n²/2^49; the backfill test asserts counts.
- *Old app instance during the deploy* inserts a member without `firm_person_id` / directory row or
  gives initials without reservations: every member path and `list_directory` heal first (Task 3
  `_ensure_member_rows`); sign-in never hits an FK error.
- *A refresh applied twice* (two instances, a retry): idempotent writes + lease; the summary audit with
  zero counts is the only trace of the second.
- *Excluding a person who is assigned somewhere* would hide a live assignee: refused
  (`person_on_projects`).
- *Firm initials lock contention:* initials writes are rare (keeping people, adding outside people,
  manual edits); the lock is an xact advisory lock held for one short transaction.
- *Local refresh* (`scripts/local_db_refresh.py`) copies `firm_people` into `cadocmgr_dev` on the user's
  machine (not git): consistent with "employment status not in git"; noted in the runbook (Task 10).

### Task 3: Project directory, assignment and member lifecycle on the firm list (hot files, part 2; after Task 2)

> **Revision 2:** binding over this task where they differ: R2.3, R2.5, R2.6, R2.7, R2.9 (C19 `people_stamp`) (section "Revision 2" above).

**Files:**
- Modify: `backend/store.py` (protocol), `backend/pg_store.py` (`_member_view`, `list_members`,
  `upsert_member`, `_derive_initials`, `_fill_name`, `set_member_initials`, `fill_member_name`,
  `remove_member`, `member_role` -> `member_access`, `memberships`, new directory methods,
  `unregister_existing`), `tests/fakes.py`
- Test: `tests/test_store_contract.py`

**Interfaces (Produces; lock order everywhere: firm initials lock -> project initials lock(s) in sorted
project id order -> project row -> column rows -> directory rows -> member rows -> value rows):**
- `_ensure_member_rows(conn, pid, key=None)` (caller holds the initials locks): for the member `key`
  (or every member of the project, the heal) with no `firm_person_id`: link to `find_firm_person(oid,
  {key})`, else create a firm person (`source 'member'`, `review_state 'kept'`, id
  `firm_backfill_id`); then insert the missing staff directory row (`member_person_id(pid, key)`) and
  reserve the member's initials (R3.2 / R3.3 win over the rest of this item; `ON CONFLICT DO NOTHING RETURNING`; a reservation not returned and
  not the member's own = an **initials clash**: WARNING with both labels, both rows `initialsConflict:
  true`, never dropped).
- `list_directory(pid) -> list[dict]`: heal first (lock taken only when the cheap check "member
  without link / directory row / own reservation" finds work, so normal reads stay lock-free); then one
  query: every directory row of the project, every status, sorted by `people_directory.sort_key`; keys
  `id, kind, name, initials, initialsOverride (bool, staff), company, email, memberEmail, role,
  signIn, status, firmStatus, reviewState, inactiveAt, inactiveBy, version, initialsHistory,
  initialsConflict, memberRowMissing, firmPersonId` (`firmPersonId` and emails are stripped by the route
  for callers without `manage_members`; a staff row whose `project_members` row is gone (old code's
  hard delete during a rollback window) is listed with `memberRowMissing: true`, `status: "inactive"`,
  WARNING, never dropped).
- `assign_firm_person(pid, firm_person_id, role, *, by, initials: str | None = None, reactivate: bool =
  False) -> dict`: the firm person must exist and not be `excluded` (`person_left_out`), `firm_status`
  `active` (`person_firm_inactive` / `person_former`); `review_state 'new'` -> set to `kept` in the
  same transaction (audit `firm_person_kept {via: "project", project}`: a PM vouching for a new hire);
  no firm initials yet -> derive and reserve them first (Task 2 rules). Effective initials = typed
  `initials` (project-only override; 1-4 letters; must be free in this project and in `firm_initials`
  held by another) or the firm initials; firm initials held in this project by another person ->
  `PersonConflict("initials_taken", holder)` unless an override is typed. Existing staff row: inactive
  -> `PersonConflict("person_inactive", person)` unless `reactivate` (then reactivates, audited
  `person_reactivated`, applies the role); active -> role change only (as `upsert_member`). Writes
  `project_members` (insert or link: `user_key` = the firm person's UPN, else email; `entra_oid`;
  `display_name` = firm name; `role`; `firm_person_id`; `initials` mirror = effective), the staff
  directory row (deterministic id) and the project reservation, all in one transaction; audit
  `member_added {email, role, initials, name}` (the action the admin portal already words) plus
  `person_initials_override {name, initials}` when an override is used.
- `upsert_member(pid, email, role, by, name="", *, create_firm_person: bool = False)` (old routes and
  `projects_cli`): resolves the email through `find_firm_person`; found -> `assign_firm_person`; not
  found and `create_firm_person` -> `add_firm_person_manual` then assign (Admin path, Task 4); not
  found otherwise -> `PersonConflict("not_in_firm_list")`. Return shape unchanged (+ keys).
- `add_directory_person(pid, kind, *, name, company=None, email=None, initials=None, by,
  confirm_duplicate=False) -> dict` (outside / company): as the earlier plan (Appendix S Task 2), with
  `taken` = this project's `directory_initials` + every `firm_initials` value; typed initials equal to a
  firm person's -> `initials_taken` naming that person ("Eleanor Siow at NYA").
- `update_directory_person`, `set_directory_initials` (outside / company; for staff it sets or clears
  the project-only override: equal to the firm initials clears it), `set_directory_active(pid,
  person_id, active, *, expected_version, by)` (any kind; staff -> project inactive; audit
  `person_inactivated` / `person_reactivated {name, kind, initials}`; no-op when unchanged),
  `directory_person(pid, id)`, `directory_labels(pid, ids) -> {id: {label, initials, status}}` (one
  query; status includes `firm_inactive` / `former`): as the earlier plan's Task 2 interfaces.
- `list_members(pid)` adds keys `personId`, `projectStatus`, `firmStatus`, `signIn`; keeps `status`
  ("Active" / "Invited") for the old bundle; inactive members are listed (the old bundle shows them;
  the new bundle filters).
- `_derive_initials` / `_fill_name` (sign-in name fill): derive **firm** initials when the firm person
  has none (taken = Task 2 rule), mirror into `project_members.initials`, reserve in the project; audit
  `member_name_filled {email, nameSet, initials}` (converge r2: sign-in derivation is audited).
- `set_member_initials(pid, email, initials, by)` (old `PATCH /members/{email}`): sets the
  **project-only** override for that staff row (firm initials change only on the firm People tab);
  conflict check against `directory_initials` + `firm_initials`; `INITIALS_TAKEN` carries the holder's
  label.
- `remove_member(pid, email, by) -> bool`: **marks inactive** (`set_directory_active(..., False)`),
  never deletes; True when the member exists (already inactive -> True, nothing written).
- `member_access(pid, oid, emails, display_name="") -> tuple[str | None, bool]` = `(role, left)`:
  **one statement**: outer `SELECT` holds the scalar `EXISTS` "left" subquery (a firm person with
  `firm_status = 'left'` matching by `entra_oid = oid`, or by UPN / email **only when that row has no
  oid**) and reads the member through a `LEFT JOIN LATERAL` (today's member match + the directory row
  + the firm person's status, `LIMIT 1`); `role` is None when the member's staff row is inactive or the
  firm status is `inactive` / `left`. The oid is lower-cased before every comparison (tokens and
  Graph carry lower-case GUIDs; `firm_people.entra_oid` has a lower-case CHECK; `project_members.entra_oid`
  is compared through `lower()`, test `test_member_access_oid_case_insensitive`). The oid / name fill
  branch keeps its writes (+ audit).
  `member_role` stays as a thin wrapper (`member_access(...)[0]`).
- `memberships(oid, emails)`: skips project-inactive rows and firm-inactive / left people.
- `firm_left(oid, emails) -> bool` (same matching rule as `member_access`).
- `unregister_existing`: refuses while directory rows exist ("project has people").

- [ ] **Step 1: Failing contract tests** (both stores unless marked): from the earlier plan, renamed to
  the staff kind: `test_list_directory_heals_member_without_row` (member inserted behind the store's
  back with no firm link: healed, linked to an existing firm person by oid, or a new one),
  `test_heal_reports_initials_clash`, `test_list_directory_keeps_member_without_member_row`,
  `test_add_outside_person_and_company_default_initials`,
  `test_initials_reserved_across_kinds_and_time`, `test_concurrent_adds_get_distinct_initials`
  (Postgres), `test_add_duplicate_name_needs_confirm`, `test_update_person_stale_version`,
  `test_set_directory_active_round_trip_audited`, `test_inactive_person_keeps_initials_reserved`,
  `test_directory_writes_do_not_move_view_generation`, `test_directory_labels_one_query`,
  `test_unregister_existing_refuses_with_directory_people`,
  `test_remove_member_marks_inactive_keeps_row_and_initials` (replaces `test_remove_member`),
  `test_inactive_member_has_no_role`, `test_firm_inactive_member_has_no_role_on_any_project`,
  `test_left_member_has_no_role_anywhere`, `test_member_access_nonmember_left_returns_none_true`,
  `test_member_access_left_matches_email_only_without_oid` (UPN re-use: left row with oid A and UPN x;
  new hire oid B signs in as x -> not left), `test_member_access_single_query` (Postgres: one
  statement for a member matched by oid), `test_memberships_skip_inactive_and_firm_inactive`,
  `test_member_access_and_firm_left_do_not_move_view_generation`,
  `test_sign_in_derives_firm_initials_for_member_without_directory_row`,
  `test_sign_in_name_fill_audits_initials`, `test_sign_in_derived_initials_skip_reserved` (outside
  person holds "ES" in the project -> member Eleanor Siow gets "ESI" firm-wide);
  new: `test_assign_firm_person_creates_member_directory_row_and_reservation`,
  `test_assign_new_person_marks_kept_audited`, `test_assign_left_out_or_firm_inactive_or_former_refused`,
  `test_assign_initials_taken_needs_override` (firm initials AB held in the project by an outside
  person -> `initials_taken`; with override "ABX" -> assigned, override audited, ABX reserved in the
  project only), `test_assign_inactive_needs_reactivate`,
  `test_upsert_member_email_not_in_firm_list_refused` and `..._admin_creates_manual_firm_person`,
  `test_set_member_initials_sets_project_override_only`,
  `test_firm_and_outside_initials_never_collide_concurrently` (Postgres, barrier: keeping a firm person
  who derives "AB" while a PM adds outside "Ann Brown" in a project -> different initials),
  `test_lock_order_no_deadlock_initials_and_assignment` (Postgres: a firm initials change and a project
  assignment of the same person run concurrently -> both finish, no `DeadlockDetected`).
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -k "directory or member or assign or initials or left" -n auto -q` -> FAIL.
- [ ] **Step 3: Implement.** Fake: `_GENERATION_NEUTRAL` += every new method plus `member_access`,
  `firm_left` (next to `member_role`, `memberships`; `member_access` runs on every request, the fake
  bumps the generation for any unlisted method). Update every test that asserted deletion (grep
  `member_removed`, `remove_member`).
- [ ] **Step 4: Run** fast suite green; `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_store_contract.py -rs`; timing on its own
  (same prefix, `-m timing -k member_access -rs`, `test_member_access_under_3ms_p95`, 500 members, 2,000
  firm people); a skipped `db` / `timing` test fails the step.
- [ ] **Step 5: Commit** `feat(people): project directory on the firm list; mark inactive instead of removing`.

**What can go wrong**
- *UPN re-use* (a new hire gets a former employee's UPN): email / UPN matching only for firm rows without
  an oid, in sign-in (`member_access`, `firm_left`), refresh (Task 1b) and lookups (`find_firm_person`);
  tests above.
- *Firm-inactive vs project-inactive confusion:* one derived `status` word with a fixed precedence
  (Task 1 delta), shown with distinct words ("Inactive on this project", "Inactive at NYA", "Left NYA").
- *Lockout:* self-marking refused in the routes (Task 4); Admins can always manage.
- *Rollback to the previous app version:* old code ignores the new tables; its `remove_member` deletes
  `project_members` rows again (the directory and reservations stay; `memberRowMissing` after
  re-deploy); old `member_role` ignores inactive / firm statuses (inactive and left people regain access
  until re-deploy). Stated in the release note and Q4.
- *Removed-before-this-release members* (UCSF NR, JP): no row to mark; `people_cli reserve-from-audit`
  and `import` (Task 6) re-add them as inactive staff assignments linked to firm people.

**As built (2026-12-06; binding for Tasks 4, 5, 5b, 6, 7, 8):**
- Pure rules in `backend/firm_rules.py`: `DIR_COLS`, `directory_view` (keys `id, kind, name, initials,
  initialsOverride, company, email, memberEmail, role, signIn, status, firmStatus, reviewState,
  inactiveAt, inactiveBy, version, initialsHistory, initialsConflict, memberRowMissing,
  firmPersonId`), `member_view` (the old keys + `personId, projectStatus, firmStatus, signIn,
  addressable`), `effective_initials` (R3.2: override, else firm initials reserved for that row in
  the project, else ""), `member_email` (R3.4: firm UPN, else email, else the key when it is an
  email and not `former:`), `firm_refusal` (`person_left_out` / `person_former` /
  `person_firm_inactive`), `content_stamp`, `PROJECT_AUDIT_ACTIONS`. `people_directory.py` adds
  `check_typed_initials`, `find_duplicate` (folded name + company).
- Member rows keep the sign-in role; the key is the firm UPN, else its email; a re-used key held by
  another person's row is retired to `former:<directory id>` (audited `member_key_retired`, also by the
  refresh's link blocks and `resolve_firm_link('new')`). A new member row never copies the firm object
  id: `entra_oid` is filled at the person's first sign-in (`signIn: invited` until then).
- `assign_firm_person` refuses (409 codes) left out / former / NYA-inactive people, an inactive
  assignment without `reactivate`, and a firm-initials clash in the project (`InitialsTaken`: the UI
  asks for project-only initials, Task 8). `upsert_member` (the old route) and the heal / sign-in
  derive a project-only override instead (R3.2). `upsert_member` of an email not on the list raises
  `PersonConflict("not_in_firm_list")` unless `create_firm_person=True` (Admins: a manual, kept firm
  person). A `new` (unreviewed) person gets project-only initials and a firm audit
  `firm_person_assigned_unreviewed {person, project}`; keeping them later prefers those initials.
- `set_member_initials` sets a project-only override (audited `person_initials_override {person, kind,
  initials}`; the firm initials clear it), never the firm initials. `remove_member` marks the
  person inactive (`person_inactivated`; row, initials and history kept; a second call writes nothing).
  `update_directory_person` on a staff row: `PersonInputError("staff_fields_on_firm_list")` (their
  name / email live on the NYA list). New audits carry ids only; `member_added` is
  `{person, role, initials?}`, `role_changed` `{person, from, to}`. Admin portal labels added.
- The heal (`list_directory`, `directory_person`, sign-in) links old-code invites (to the firm person
  holding the oid, else UPN/email, else a new `member`-source firm person), adds missing staff rows and
  settles initials: a clash is stored in `conflict_initials` (never an unreserved override, R3.3), one
  WARNING per value; a flagged row without stored initials gets a derived project-only override.
- Sign-in (`member_access`) is one statement in the usual case (a member row already bound to the
  token's oid whose firm person holds it, `_MEMBER_ACCESS_FAST_SQL`), else the full R3.1 statement
  (candidates from indexed branches, then the match); measured p95 well under 3 ms at 500 members /
  2,000 NYA people on the local database (`test_member_access_under_3ms_p95`). Object ids are matched
  exactly or in upper case in the full statement's index branch (Entra issues lower case).
- Old `POST/PATCH/DELETE /members` routes bridged (Task 4 replaces them): `PersonConflict` -> 409
  `{error: code}`; Admins may add someone not on the list. `unregister_existing` refuses while the
  project has directory people. The fake store mirrors a rollback (`_people_tx`).

### Task 2b: Microsoft Graph client, refresher and refresh loop (after Task 3)

> **Revision 2:** binding over this task where they differ: R2.3 (no `$filter`), R2.4, R2.8 (section "Revision 2" above).

**Files:**
- Create: `backend/entra_directory.py` (`GraphDirectory`, `GraphError`), `backend/firm_refresh.py`
  (`FirmDirectoryRefresher`, `due`, `FirmRefreshLoop`)
- Modify: `backend/settings.py` (three settings), `backend/app.py` lifespan (start / stop the loop;
  `app.state.firm_refresher`), `backend/app_admin.py` `/api/admin/health` (adds `firmDirectory`)
- Test: `tests/test_entra_directory.py`, `tests/test_firm_refresh.py`, `tests/test_settings.py`
  (additions), `tests/test_store_contract.py` (none new; uses Task 2's lease tests)

**Settings** (documented in `CLAUDE.md`, Task 10; validated at startup, a bad value is a startup error
naming the variable):
- `FIRM_DIRECTORY_SOURCE` = `off` (default) | `graph`. `off`: no Graph call ever (CSV and manual adds
  still work); `graph`: the loop and "Refresh now" read Entra.
- `FIRM_DIRECTORY_REFRESH_HOUR` = Pacific hour 0-23 (default `5`: before the 06:00 sync window).
- `FIRM_EMAIL_DOMAINS` = optional comma list (lower-cased) used only for `outside_domains`
  suggestions; empty = no domain suggestion. Nothing firm-specific is hard-coded.

**Interfaces:**
- `GraphDirectory(credential=None, *, session: requests.Session | None = None, base:
  str = "https://graph.microsoft.com/v1.0", timeout=(5, 30), sleep=time.sleep, clock=time.monotonic)`.
  `credential` default = a lazily created `azure.identity.DefaultAzureCredential()` (managed identity on
  Azure, Azure CLI / developer sign-in locally; the same type `backend/db.py` uses for Postgres).
  Token: `get_token("https://graph.microsoft.com/.default")`, cached until 5 min before `expires_on`.
- `GraphDirectory.list_users(*, priority: Literal["low", "high"] = "low", max_pages: int = 100) ->
  ListResult(users: list[EntraUser], skipped: dict[str, int], pages: int, complete: bool)`: first URL
  built from `GRAPH_SELECT`, `GRAPH_FILTER`, `GRAPH_PAGE_SIZE` (`requests` encodes `$select`,
  `$filter`, `$top`); every next page = `@odata.nextLink` **verbatim**; header
  `x-ms-throttle-priority`; `complete = True` only when the last page had no `nextLink`.
  Errors -> `GraphError(code, status)`: credential unavailable / auth failure -> `graph_no_credential`;
  401 -> one token refresh and retry, then `graph_unauthorized`; 403 -> `graph_forbidden` (the app
  role is missing: "IT needs to grant User.Read.All"); 429 / 503 / 504 -> sleep `Retry-After` (seconds;
  absent -> 10; capped at 60), at most 4 tries per page, then `graph_throttled`; other 4xx/5xx ->
  `graph_failed`; network / timeout -> `graph_unreachable`; more than `max_pages` -> `graph_too_many_pages`.
  A failure on page n > 1 raises too (the caller applies nothing from a partial read). Logs carry codes,
  page counts and elapsed ms, **never** the token, names, emails or object ids.
- `FirmDirectoryRefresher(store, directory_factory: Callable[[], GraphDirectory], settings, *,
  now=utcnow, holder: str | None = None)`:
  - `run(*, trigger: Literal["schedule", "admin", "cli"], by: str) -> dict`: `claim_firm_refresh(holder,
    trigger=trigger)` (holder = `f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"`); not claimed
    -> `{"status": "skipped", "reason": "running"}`. Claimed: `list_users(priority="high" if trigger ==
    "admin" else "low")` -> `plan_refresh(existing rows, users, complete=result.complete, domains)` ->
    `apply_firm_refresh(plan, source="entra", by)` -> `finish_firm_refresh(status = "warning" if
    plan.warnings or plan.ambiguous else "ok", counts)`; `GraphError` -> `finish(status="error",
    error=code)`; any other exception -> `finish(status="error", error="refresh_failed")` + logged with
    traceback; the lease is always finished in `finally` (CAS on holder). Returns `{status, counts,
    warnings, error}` (numbers and codes only).
  - `run_csv(data: bytes, *, by: str, confirm: bool) -> dict`: `parse_users_csv` -> `plan_refresh(...,
    complete=False)` -> preview (`confirm=False`: counts + up to 50 sample lines of names for adds /
    disabled, never ids) or apply under the same lease (`source="csv"`). Works with
    `FIRM_DIRECTORY_SOURCE=off`.
- `due(state: dict, *, now: datetime, hour: int, source: str) -> bool`: `source == "graph"`, no lease
  running, Pacific hour >= `hour`, and (`lastSuccessAt` is None or its Pacific date < today); after an
  `error`, retried at most once an hour (`lastFinishedAt` + 1 h).
- `FirmRefreshLoop(refresher, store, settings, *, wait=threading.Event().wait, every=900)`: a daemon
  thread started in the app lifespan only when `FIRM_DIRECTORY_SOURCE=graph`; every 15 min reads
  `firm_refresh_state()` and runs when `due`; survives any exception (logged); stopped on shutdown.
  Independent of `SYNC_EVERY_SECONDS` (a deployment with RFI syncs off still refreshes the firm list).
- `/api/admin/health` gains `firmDirectory: {source, running, lastStatus, lastError, lastSuccessAt,
  counts}` (codes and numbers only).

- [ ] **Step 1: Failing tests:** `tests/test_entra_directory.py` (stub `session` recording requests,
  fake credential, fake sleep): `test_first_url_has_select_filter_top`, `test_follows_next_link_verbatim`
  (the stub's nextLink carries a `$skiptoken`; the second request URL equals it byte for byte),
  `test_complete_only_without_next_link`, `test_retry_after_honoured_and_capped` (429 `Retry-After: 120`
  -> one sleep of 60, then success), `test_throttled_after_four_tries`, `test_401_refreshes_token_once`,
  `test_403_is_graph_forbidden`, `test_failure_on_page_two_raises` (no partial result),
  `test_page_cap`, `test_priority_header`, `test_token_cached_until_near_expiry`,
  `test_logs_have_no_token_names_or_emails` (caplog over a run with fixture users);
  `tests/test_firm_refresh.py` (fake store): `test_run_applies_plan_and_finishes_ok`,
  `test_run_skipped_while_lease_held`, `test_lease_released_on_exception`,
  `test_graph_error_recorded_as_code`, `test_partial_read_applies_nothing`,
  `test_csv_preview_writes_nothing`, `test_csv_apply_never_marks_missing`,
  `test_due_pacific_hour_and_daily` (parametrized incl. the DST change days and an error an hour ago),
  `test_loop_not_started_when_source_off`, `test_loop_survives_exceptions`;
  `tests/test_settings.py`: `test_firm_directory_settings_defaults_and_validation`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_entra_directory.py tests/test_firm_refresh.py tests/test_settings.py -q` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** fast suite green; Postgres: `ENV_FILE=... PG_TEST_DB=cadocmgr_test_people poetry
  run pytest tests/test_firm_refresh.py -rs` if it has `db` variants (lease against Postgres), no skips.
- [ ] **Step 5: Commit** `feat(people): Entra refresh (Graph client, lease, daily loop)`.

**What can go wrong**
- *Consent not granted yet:* `graph_forbidden` is recorded, the Admin's People tab shows "The app can't
  read Microsoft Entra yet: IT needs to grant the User.Read.All permission (runbook). You can upload the
  users file from the Entra admin center meanwhile." The loop retries hourly at most; nothing else
  changes.
- *Managed identity not enabled / wrong identity:* `graph_no_credential` with the same banner wording
  for "the app's Azure identity"; `/api/admin/health` shows the code.
- *Throttled:* honoured `Retry-After`, low priority for background; a refresh is one or two calls a day.
- *Two instances (scale-out):* the lease; the loser logs `skipped running` at DEBUG.
- *Lease holder crashes mid-run:* the lease expires after 10 min; the next due check reclaims it; the
  partial run applied nothing (apply is one transaction after the full read).
- *Tenant returns fewer users than stored* (filter change, Graph incident): `missing_guard` (Task 1b)
  marks nobody missing and the run ends `warning`.
- *Graph's `userType` filter rejected in some tenant configuration* (400): `graph_failed` with status
  400 in the log; fallback setting is not added (YAGNI); the CSV path still works; reported as a
  follow-up if it ever happens.
- *Clock / DST:* `due` uses `zoneinfo("America/Los_Angeles")` (the scheduler's convention); tests
  cover both DST days.

**As built (2026-12-06; binding for Tasks 4, 6, 8b, 10):**
- `GraphDirectory(credential=None, *, session, base, timeout=(5, 30), sleep, clock, wall=time.time,
  credential_factory=default_credential)`: `wall` times the token cache (`expires_on` is epoch
  seconds), `credential_factory` builds the R2.8 credential lazily (`default_credential(environ)`:
  `ManagedIdentityCredential` with `WEBSITE_HOSTNAME`, else `AzureCliCredential`). Any credential
  failure (creation or `get_token`) -> `graph_no_credential`. `list_users(*, priority, max_pages=100,
  deadline_s=240, on_page=None)`: `on_page(pages_read)` runs after every page (the refresher renews
  the lease there; what it raises stops the read). A 3xx (no redirects followed), a non-JSON body or
  one without a `value` list -> `graph_failed`. nextLink: `https`, the base's host, path
  `/v1.0/users` or below, no credentials / fragment / `..` segment. `ListResult.skipped` = the
  `from_graph` reasons (`guest`, `no_id`, `no_upn`). The deadline also caps each request's timeouts.
- `FirmDirectoryRefresher(store, directory_factory, settings, *, now=None, holder=None, clock,
  deadline_s=240)`: the holder is new per run unless given (tests). The app builds it on the
  **sync store** (its own pool, never a request connection) with `directory_factory=GraphDirectory`
  as `app.state.firm_refresher` (always, also with the source `off`: CSV and the CLI use it).
  `run()` with `FIRM_DIRECTORY_SOURCE=off` and a trigger other than `cli` -> `{status: "skipped",
  reason: "graph_off"}` (no claim, no Graph call). Result `counts` = `plan_counts(plan)` +
  `written` (the store's written counts) + `pages`; the same dict is the run's `lastCounts`. A
  `finish_firm_refresh` that finds the lease gone after a successful apply records the outcome
  through `record_firm_refresh_outcome` (the writes stand). Lease lost (renew False during the read
  or just before the apply, or the fenced apply answering `lease_lost`) -> `{status: "warning",
  error: "lease_lost"}`, recorded, nothing applied.
- `run_csv(data, *, by, confirm)`: `CsvFormatError` propagates (Task 4 maps it to 400 with its
  `code`, `columns`, `found`). Preview = `{counts, warnings (plan + file, sorted), adds: [names],
  disabled: [names], skippedLines: [{line, reason}], ignoredColumns}` (each list at most 50; names
  only, never ids or emails). `confirm` -> `{status, preview (re-planned), applied (written counts),
  warnings, error}` or `{status: "skipped", reason: "running"}`; claims with trigger `csv`
  (`lastTrigger` = `csv`).
- `due`: the hourly back-off applies whenever `lastError` is set (an `error`, or a `warning` with
  `lease_lost`), so a lost lease never retries every 15 minutes.
- `FirmRefreshLoop(refresher, store, settings, *, every=900, ready=lambda: True, now=None)` (the
  `wait` argument dropped: the loop waits on its own stop event, R2.4); `firm_refresh.start_loop(...)`
  returns it started, or None unless the source is `graph`. Lifespan: `app.state.firm_refresh_loop`
  (None when off), `ready=lambda: app.state.db.ready`, stopped next to `scheduler.stop()`.
- `/api/admin/health.firmDirectory` = `firm_refresh.health(state, source, now)`: `{source, running,
  lastStatus, lastError, lastSuccessAt, lastFinishedAt, counts, stale}`; a failing state read ->
  `{source, error: "unavailable"}` (the rest of the answer stays).
- Tests: `tests/test_entra_directory.py` (29), `tests/test_firm_refresh.py` (48 + 12 Postgres
  variants: the refresher against `pg_store` for the apply / skip / failure / CSV paths),
  `tests/test_settings.py` (2).

### Task 4: Routes (`backend/app_people.py`) and access wiring

> **Revision 2:** binding over this task where they differ: R2.3 (`/link` route), R2.7 (section "Revision 2" above).

**Files:**
- Create: `backend/app_people.py` (`add_people_routes(app)`: project `/people...` routes and firm
  `/api/firm/people...` routes)
- Modify: `backend/api_deps.py` (`require_active_user`; `require_admin` builds on it; `project_access`
  uses `member_access` and refuses `left`), `backend/app_admin.py` (`require_firm_viewer` builds on
  `require_active_user`), `backend/app.py` (register routes; `/api/me` adds `left`, reports
  `isAdmin`/`isPrincipal` false when left; `/api/projects` -> `{"projects": [], "left": true}`;
  `POST /members` resolves through the firm list; `DELETE /members/{email}` marks inactive;
  `PersonConflict` -> 409 `{error, person: {label, status}}`), `backend/runtime.py` (`_NO_PREWARM`:
  append `|people(/.*)?|members(/.*)?`)
- Test: `tests/test_app_people.py`, `tests/test_app.py` (route table, access cases)

**Access wiring (from the earlier plan's Task 3, kept):** `api_deps.require_active_user` =
`require_user` + `store.firm_left(user.oid, user.emails)` -> 403 `left_company`; `require_admin` and
`require_firm_viewer` both build on it (Step 0 grep: `grep -n "is_admin or\|is_principal\|require_admin\|require_firm_viewer\|Depends(require_user)" backend/*.py`;
every firm-level dependency found is switched; the list goes into the commit message).
`project_access`: `role, left = store.member_access(...)`; `left` -> 404 for everyone (env Admins /
Principals included); inactive only removes the project role (`resolve_access` unchanged).

**Project routes** (`/api/projects/{pid}/...`):
- `GET /people` (`view`) -> `{people: [...], canSeeInactive: bool, canManage: bool}`: every person,
  every status; `email`, `memberEmail`, `role`, `firmPersonId`, `inactiveBy` only for `manage_members`.
  `Cache-Control: no-store`.
- `GET /people/candidates?q=<text>` (`manage_members`) -> `{kept: [...], new: [...], truncated: bool}`:
  firm people not active on this project (an inactive assignment is returned with `onProject:
  "inactive"` so the UI offers "Make active again"), matched by folded name / initials / email prefix,
  `kept` = review kept + firm active; `new` = not yet reviewed + firm active (shown in their own group);
  never excluded, firm-inactive or left people; at most 50 per group; each `{firmPersonId, name,
  initials, email, jobTitle, onProject}` (`firmPersonId` is the key the POST sends back; never shown).
- `POST /people` (`manage_members`): `{kind: "staff", firmPersonId, role: "pm" | "staff", initials?,
  reactivate?}` -> 201 (`assign_firm_person`); `{kind: "outside_person" | "company", name, company?,
  email?, initials?, confirmDuplicate?}` -> 201. 409 `person_exists` / `initials_taken` (+ holder label) /
  `person_inactive` / `person_left_out` / `person_firm_inactive` / `person_former` / `directory_full`;
  400 `<PersonInputError.code>`.
- `PATCH /people/{id}` (`manage_members`) `{version, name?, company?, email?, initials?}`; staff:
  `initials` = project-only override (`""` clears); name / email of staff live on the firm list (400
  `staff_fields_on_firm_list`).
- `POST /people/{id}/inactive` and `/active` (`manage_members`) `{version}`; self -> 400
  `cannot_mark_self` unless Admin.
- Old: `POST /members` `{email, role, name?}`: firm person found -> assign; not found: Admin ->
  `create_firm_person=True` (manual firm person, audited); others -> 409 `not_in_firm_list`.
  `PATCH /members/{email}` (initials) -> project override. `DELETE /members/{email}` -> mark inactive,
  returns `{"removed": true, "inactive": true}`.

**Firm routes** (all `require_admin` on `require_active_user`; ids in paths are opaque firm person ids,
never shown):
- `GET /api/firm/people` -> `{people: [...], refresh: firm_refresh_state(), source, domainsSet: bool}`
  (`list_firm_people`), `Cache-Control: no-store`.
- `POST /api/firm/people/refresh` -> 202 `{started: true}` (runs `refresher.run(trigger="admin")` on a
  daemon thread) | 409 `refresh_running` | 409 `graph_off` (`FIRM_DIRECTORY_SOURCE=off`).
- `GET /api/firm/people/refresh` -> `firm_refresh_state()` (the page polls it every 2 s while running,
  at most 2 min).
- `POST /api/firm/people/import-csv?confirm=0|1` (multipart, one file, at most 5 MB, `text/csv` or
  `application/vnd.ms-excel`) -> preview `{counts, samples, ignoredColumns, skipped, warnings}` or the
  applied counts; 400 `missing_columns` (+ names) / `too_large` / `not_csv`; 409 `refresh_running`.
  The upload is parsed in memory and discarded; never written to disk or logged.
- `POST /api/firm/people/review` `{changes: [{id, state, version}]}` -> `{people: [...]}`; 409
  `stale_person` (+ current rows) / `person_on_projects`.
- `POST /api/firm/people` `{email, name, initials?}` -> 201 (manual add); 409 `person_exists`.
- `PATCH /api/firm/people/{id}` `{version, name?, initials?}`; 409 `initials_taken` (+ holder and
  project), `stale_person`.
- `POST /api/firm/people/{id}/status` `{version, status: "active" | "inactive" | "left"}`; self -> 400
  `cannot_mark_self`.
- No `GET /api/firm/audit`: firm events (`project_id IS NULL`) are read through the admin portal's
  existing `search_audit(firm_only=True)` (Activity log tab); the People tab links to it pre-filtered.

- [ ] **Step 1: Failing tests:** route table rows (GET `/people` `view`, writes `manage_members`,
  candidates `manage_members`, firm routes Admin only, Principals 403), `test_people_list_hides_emails_and_firm_ids_from_staff`,
  `test_people_list_includes_inactive_firm_inactive_former_with_status`,
  `test_candidates_groups_kept_and_new_excludes_left_out_inactive_left`,
  `test_candidates_offer_reactivate_for_inactive_assignment`, `test_assign_staff_201_audited`,
  `test_assign_staff_initials_taken_409_names_holder`, `test_add_outside_person_201_audited`,
  `test_add_company_initials_default_label`, `test_patch_person_stale_409`,
  `test_patch_staff_name_refused`, `test_mark_member_inactive_via_people_route`,
  `test_delete_member_route_marks_inactive`, `test_post_members_unknown_email_pm_409_admin_creates`,
  `test_cannot_mark_self_inactive_unless_admin`, `test_firm_routes_admin_only`,
  `test_firm_status_not_self`, `test_firm_refresh_409_when_off_or_running`,
  `test_firm_import_csv_preview_then_confirm` (preview writes nothing; confirm applies; the response has
  no object id), `test_firm_import_csv_errors_named`, `test_firm_review_bulk_and_stale`,
  `test_people_writes_do_not_kick_prewarm` (every new project write path, plus small-batch's
  `views/v/seen/undo` and the internal-values route still matching `_NO_PREWARM`),
  `test_firm_routes_never_prewarm` (`PrewarmOnWrite` ignores `/api/firm/...`),
  `test_firm_left_event_in_admin_firm_audit`, `test_people_list_no_store_header`;
  access (from the earlier plan's Task 3): `test_inactive_member_gets_404_next_request`,
  `test_firm_inactive_member_gets_404_but_env_principal_keeps_view`,
  `test_inactive_principal_member_keeps_firm_view_export`, `test_inactive_admin_member_keeps_admin`,
  `test_left_admin_gets_no_projects`, `test_left_user_me_reports_left`,
  `test_left_admin_cannot_create_project`, `test_left_nonmember_admin_gets_404_on_project_routes`,
  `test_left_nonmember_principal_gets_404`, `test_left_firm_user_refused_on_firm_routes` (parametrized
  over every `/api/admin/*` and `/api/firm/*` route found by iterating `app.routes` x {left env Admin,
  left env Principal} -> 403 `left_company`), `test_left_admin_me_hides_admin`;
  timing (`-m timing`): `test_people_list_300_people_under_50ms`, `test_candidates_2000_firm_people_under_50ms`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_app_people.py tests/test_app.py -k "people or member or left or firm or inactive" -n auto -q` -> FAIL.
- [ ] **Step 3: Implement.** Pydantic bodies with `Field(max_length=...)` (oversize -> 422 before the
  store); the CSV route reads at most 5 MB + 1 byte and refuses more.
- [ ] **Step 4: Run** fast suite green; `ENV_FILE=... PG_TEST_DB=cadocmgr_test_people poetry run pytest
  tests/test_app_people.py tests/test_app.py -rs` and the timing tests on their own; no skips.
- [ ] **Step 5: Commit** `feat(people): firm and project people routes; left-company access`.

**What can go wrong**
- *Information leak:* Staff seeing emails, firm ids or who deactivated whom; Principals reading the firm
  list (HR-like data, Admin only by default, Q21): shape tests per role.
- *Enumeration of NYA staff through candidates:* `manage_members` only, 50 per group, a query is
  required for more than the first page.
- *Prewarm storm:* `_NO_PREWARM` appended; firm routes outside the project prefix never match.
- *Old bundle* (cached SPA) during the deploy: `DELETE /members` marks inactive; `POST /members` for an
  email outside the firm list gets a 409 code it does not know and shows its generic error (honest; the
  new bundle ships in the same deploy).
- *CSV upload abuse:* Admin only, 5 MB cap, parsed in memory, never stored; errors name columns, never
  echo cell values beyond the preview's names.
- *A long refresh blocking a request thread:* the route starts a daemon thread and returns 202.

**As built (2026-12-06; binding for Tasks 7, 8, 8b, 9, 10):**
- **Left check (R2.7, no `require_active_user`):** `api_deps.require_user` raises `LeftCompany`
  (403 `{"error": "left_company"}`) when `store.firm_left(oid, emails)`, except on routes whose
  template starts with `/api/projects/{pid}` (read from `request.scope["route"]`): there
  `project_access` reads `(role, left) = member_access(...)` and answers 404 for a left caller
  (env Admins / Principals too). `require_admin` and `app_admin.require_firm_viewer` build on
  `require_user` unchanged. `/api/me`, `/api/projects`, `POST /api/projects`, `/api/client-events`,
  every `/api/admin/*` and `/api/firm/*` route -> 403 `left_company`. The OAuth callback also
  refuses a state whose Admin is left (`firm_left(state oid, state upn + emails)`). The live
  stream's access re-check (`app_live._recheck`) uses `member_access` and closes on `left`.
  Step 0 grep (switched): `require_user`, `require_admin`, `require_firm_viewer`,
  `project_access`, `app_live._recheck`, the callback; `auth.admin_user` has no route.
- **Inactive = no project role:** an inactive assignment or a person inactive at NYA gets the
  non-member answer (403 `forbidden`, `resolve_access` unchanged), not 404; firm roles stay
  (env Principal view / export, env Admin everything). Tests renamed
  `test_inactive_member_refused_next_request`,
  `test_firm_inactive_member_refused_but_env_principal_keeps_view`.
- `backend/app_people.py`: `add_people_routes(app)` + `add_people_exception_handlers(app)`
  (`PersonConflict` -> 409 `{error, person?: {label, status}}`; `InitialsTaken` -> 409
  `{error: "initials_taken", holder, project?}`; `StalePerson` -> 409 `{error: "stale_person",
  current}`; `PersonInputError` -> 400 `{error: code}`; a plain ValueError of a people write ->
  400 `{error: "bad_request", detail}`; KeyError -> 404). Project routes: `GET /people`
  (`{people, canSeeInactive, canManage}`, both flags = `manage_members`; viewers get
  `{id, kind, name, initials, company, status}` with `firm_inactive` -> `inactive`),
  `GET /people/candidates?q=` (`{kept, new, truncated}`; manual firm people start `kept`),
  `POST /people` (`firmPersonId` missing -> 400 `firm_person_required`), `PATCH /people/{id}`,
  `POST /people/{id}/inactive|active` (`cannot_mark_self` on inactive only). Firm routes as
  listed plus `POST /api/firm/people/{id}/link` (R2.3). `POST /api/firm/people/{id}/status`
  checks `cannot_mark_self` (400) then `last_admin` (409) only when the status changes to
  `inactive` / `left`. The self match (`app_people._is_caller`): the firm row holding the
  caller's object id, else an unlinked row with the caller's email (a link-blocked row counts:
  the safe side).
- CSV import: raw body, `Content-Type` `text/csv` / `application/vnd.ms-excel` (else 400
  `not_csv`), declared or streamed over 5 MB -> 413 `too_large`; answers `run_csv`'s dict
  (preview: `{status: "preview", preview: {counts, warnings, adds, disabled, skippedLines,
  ignoredColumns}}`; confirm: `{status, preview, applied, warnings, error}`), `CsvFormatError`
  -> 400 `{error, columns, found}`, a held lease -> 409 `refresh_running`.
- Old routes: `POST /members` refusals carry `person`; `DELETE /members/{email}` ->
  `{"removed": true, "inactive": true}` and refuses yourself (400 `cannot_mark_self`) unless an
  Admin. `runtime._NO_PREWARM` gains `people(/.*)?|members(/.*)?`.
- Candidates read `Store.firm_candidates(project_id)` (new, both stores + contract test
  `test_firm_candidates`; one statement, no heal): `{firmPersonId, name, initials, upn, email,
  jobTitle, reviewState, onProject}` of every firm person active at NYA, not left out, without
  an active staff row in the project; the route filters by `q` and splits / caps the groups.
  (`list_firm_people` builds the full firm view with suggestions and projects: ~40 ms at 2,000
  people, too slow for a picker.)
- Timing tests run on the real store (`pg`, `-m timing`, no `-n`) at 2,000 NYA people + 300
  project people, after `ANALYZE` of the people tables (a freshly filled test table without
  planner statistics gets sequential scans in `list_directory`'s per-row sub-selects: ~90 ms;
  with them well under 50 ms; live databases have autovacuum statistics).

#### Revision deltas for Task 5 (binding over the Task 5 text below)

- Statuses checked by `assignable` / `set_internal_value(person_ids=...)` include `firm_inactive`
  (refusal code `person_inactive`, body `scope: "firm"`); the `FOR SHARE` read joins `firm_people` for
  `firm_status` (one statement) instead of the earlier email-keyed `firm_people.left_at`.
- `set_firm_status` (Task 2) takes `FOR UPDATE` on the firm row, so a firm mark and an assignment
  serialise like `set_directory_active`; lock order unchanged (column -> directory -> firm -> value).
- The unnamed-member refusal (`person_unnamed`) applies to staff whose firm person has no name.
- The `FOR SHARE` read selects `firm_person_id` instead of `member_user_key` (the column no longer
  exists; staff rows link to `firm_people`).
- Step 0 additionally confirms the merged phase-1 `get_internal_values` signature (`grep -n "def
  get_internal_values" -A 12 backend/pg_store.py`; at revision time it takes `(project_id, column_ids,
  view_id, view_created_at, rfi_ids=None, *, preview=None)`), and whether it already returns the
  column type; the earlier [HOT] fallback stays as written.

### Task 5: Person column type - backend (consumes phase 1)

**Files:**
- Modify: `backend/internal_columns.py` (phase 1 Task 1: `AVAILABLE_TYPES` gains `person`;
  `validate_value(column, value, *, person=None, allow_inactive=False)`; Person columns force
  `scope == "project"` -> `InvalidColumn("person_project_scope")` otherwise **(call: one owner per
  RFI, TODO "one owner per RFI even in INC 2 and INC 3")**; **value shape (round 2, Q9 default):** a
  Person value is a JSON array of 1..`MAX_PERSONS_PER_VALUE` distinct 12-hex directory ids, ordered,
  first = lead; `[]` and `null` both mean "no value" (cleared as phase 1 clears); a bare string id
  (an old bundle or a hand-crafted request) is normalised to `[id]`; duplicates ->
  `InvalidValue("duplicate_person")`, too many -> `InvalidValue("too_many_people")`, a non-hex entry
  -> `InvalidValue("unknown_person")`; `display_value(column, value, people)` = the labels joined
  with `"; "` (`"Eleanor Siow (ES); Ana Zhou (AZ)"`), `display_initials(value, people)` = initials
  joined with `", "` (`"AG, AZ"`, the log's own form); `sort_key` = the lead's label (casefolded),
  then the count), `backend/internal_overlay.py` (phase 1 Task 4; written against the **hardened**
  phase-1 contract: `row[key]` = `orjson.Fragment(value_json_text)` never parsed, `row["_internal"] =
  {key: version}` version only, who/when not in rows). Person support:
  - `row["nya:<id>"]` stays the stored value (the Fragment of the stored JSON array, e.g.
    `["a1b2c3d4e5f6","0f9e8d7c6b5a"]`);
    `_internal` stays `{key: version}`; nothing is added per row.
  - **How the overlay knows a key is Person (round 3):** the hardened phase-1 overlay makes one
    store call (`get_internal_values`, `test_overlay_one_store_call`: no `list_internal_columns`
    read), which in its first draft returned only `(value_json_text, version)`. Chosen fix (stated
    in both plans; internal-columns Task 2 owns the change while it is unbuilt): the same single
    statement also selects `c.type`, so `get_internal_values` returns `{(column_id, rfi_id):
    (value_json_text, version, type)}` (the fake returns its stored column's type). The overlay
    takes Person keys from that type, never from the view's saved column entries (a hand-edited or
    pre-phase-2 view entry may carry no or a stale `type`). Step 0 of this task checks the merged
    phase-1 signature (`grep -n "def get_internal_values" -A 12 backend/pg_store.py`); if it still
    returns two-tuples, this task's [HOT] step adds `c.type` to the SELECT and the third tuple
    element in both stores (one statement, `test_overlay_one_store_call` unchanged) plus
    `test_get_internal_values_returns_column_type` in `tests/test_store_contract.py`.
  - For **Person keys only** (Person columns are
    project-scope, so a page has at most a handful), the overlay parses the value texts it is about
    to embed: `orjson.loads(text)` on each non-null Person value (short JSON arrays; a bare string
    is read as a one-element list), collects the distinct ids, and makes **one**
    `store.directory_labels(pid, ids)` call per response. An entry that is not a 12-hex string is
    treated as an unknown id (WARNING log, project + column, never the value). Non-Person values are never parsed (phase-1 cost unchanged).
  - One shared helper `people_map(store, pid, ids) -> dict` in `internal_overlay.py` builds the map
    `{id: {label, initials, status}}`; unknown id -> `{label: "Unknown person", initials: "",
    status: "unknown"}` + WARNING (project + column). Every carrier below calls it.
  - **Every response that can carry a person value includes `internalPeople`** (only the ids it
    carries; `{}` when none; absent keys never mean "no people"):
    1. the rows response (`_view_rows`, all buckets of the group),
    2. the decision response (`_current_view`, which phase 1 overlays with the enabled keys),
    3. the per-RFI detail read `GET /views/{v}/internal-values?rfiId=` (its `fields[].value` for a
       Person field is the id list),
    4. the `PUT /views/{v}/internal-values` 200 body (`value` = id list),
    5. the 409 `conflict` body (`value` = the teammate's id list, so the conflict toast says "Changed
       to Jane Doe, Eric Snow by Ana Zhou"),
    6. the archived-column export `GET /internal-columns/{id}/values`: there `display` for a Person
       column = `"Name (INI)"` per person plus `" (inactive)"` / `" (former)"` (a closed archive may
       hold people who left; this export is for PM review, so the marker is kept), joined with
       `"; "`, `value` stays the id list and the
       response also carries `internalPeople`; the frontend export writes `display`, never `value`.
  `backend/app_internal.py` (phase 1 Task 5: `PUT /views/{view}/internal-values` body gains
  `allowInactive: bool = False`; every id in the Person value must be an existing directory id of
  this project; `people_directory.assignable` is checked only on the ids **added** relative to the
  stored value (ids already in it are kept or removed freely, whatever their status); an added
  `inactive|former` id needs `manage_members` **and** `allowInactive`; else 403 `{error:
  "person_inactive"|"person_former", person: {label}}`; unnamed member -> 400 `person_unnamed`;
  re-saving the value already stored (same ids, same order) is a no-op (no audit); a reorder is a
  change (the lead moved); audit `inactive_person_assigned {column, rfi, person, status}` once per
  added inactive id, in the same transaction as `internal_value_set`).
- **[HOT] `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`, `tests/test_store_contract.py`**
  (phase-1 `set_internal_value` has only `audit: dict` and no person check, so this is a hot-file step,
  run after Task 3, never in parallel with anything touching those files): `set_internal_value(...,
  extra_audit: Sequence[dict] = (), person_ids: Sequence[str] | None = None, allow_inactive: bool =
  False)`. With `person_ids`, inside the value transaction and before the value row lock: `SELECT
  id, kind, name, inactive_at, member_user_key FROM directory_people WHERE project_id = %s AND id =
  ANY(%s) ORDER BY id FOR SHARE` (sorted id order, so two writers never lock people in opposite
  orders; + the `firm_people` left check and the members' `display_name`); any missing ->
  `UnknownPerson`; the stored value is read under the value row lock and
  `people_directory.assignable(...)` is checked only for the **added** ids ->
  `PersonNotAssignable(code, person)` unless `allow_inactive` (the route already checked
  `manage_members`); the method returns `added_inactive` (ids + status) so the route builds one
  `inactive_person_assigned` entry each, and each `extra_audit` dict is written with the same
  connection. `set_directory_active` / `set_firm_left` take `FOR UPDATE` on the row they change, so an
  inactivation and an assignment serialise. Lock order: column row (`FOR SHARE`) -> directory row
  (`FOR SHARE`) -> value row (`FOR UPDATE`); `set_directory_active` takes only the directory row, so no
  cycle. Tests: `test_set_internal_value_person_inactive_refused`,
  `test_set_internal_value_extra_audit_same_tx` (a refused value write leaves no extra audit row),
  `test_inactivate_vs_assign_serialise` (Postgres, barrier: assignment holds `FOR SHARE`, the
  inactivation waits; after it commits a second assignment without `allow_inactive` is refused).
- (No "who" work here: phase 1 already stores `updated_by_name` and every response's `updatedBy` goes
  through `who()`, so no email or upn reaches the client.)
- Test: `tests/test_internal_columns.py`, `tests/test_internal_overlay.py`, `tests/test_app_internal.py`

- [ ] **Step 1: Failing tests:** `test_person_column_project_scope_only`,
  `test_create_person_column_allowed_now` (replaces phase 1's `test_create_person_type_refused`),
  `test_person_value_must_be_directory_id_of_project` (another project's id -> 400 `unknown_person`),
  `test_staff_assigns_active_person`, `test_staff_cannot_assign_inactive_even_with_flag`,
  `test_pm_assigns_inactive_with_flag_audited`, `test_pm_without_flag_refused`,
  `test_anyone_can_clear_inactive_value`, `test_resave_same_inactive_value_no_audit`,
  `test_person_value_is_ordered_list` (`[ES, AZ]` stored and returned in that order; `[AZ, ES]` is
  a change), `test_bare_string_person_value_normalised_to_list`,
  `test_person_value_duplicate_and_too_many_refused`,
  `test_staff_keeps_existing_inactive_person_when_adding_active` (stored `[Jane (inactive)]`, Staff
  saves `[Jane, Bob]` without the flag: 200, no `inactive_person_assigned` row),
  `test_staff_cannot_add_inactive_to_team`, `test_display_value_person_list`
  (`"Eleanor Siow (ES); Ana Zhou (AZ)"`; `display_initials` -> `"ES, AZ"`),
  `test_display_initials_company_label_whole` (converge r4.2: team [CB, YH, HDR company, SCHUFF
  company] -> `"CB, YH, HDR, SCHUFF"`),
  `test_overlay_person_label_and_status` (map holds exactly the ids on the page),
  `test_overlay_unknown_person_warns_no_id`,
  `test_overlay_person_labels_one_query_per_request`,
  `test_overlay_parses_person_values_only` (a Notes value containing a 12-hex string is not looked
  up; the row's Notes Fragment is untouched), `test_overlay_person_row_value_is_id_internal_is_version`
  (`row[key]` parses to the id, `_internal[key]` is an int),
  one test per carrier, each asserting the id appears with a matching `internalPeople` entry and no
  label is missing: `test_rows_response_has_internal_people`,
  `test_decision_response_has_internal_people`, `test_detail_read_has_internal_people`,
  `test_put_200_has_internal_people`, `test_put_409_has_internal_people_for_theirs`,
  `test_archived_values_export_display_is_name_initials_with_status` (and `internalPeople`
  present; no person id in any `display`),
  `test_overlay_person_6500_rows_under_25ms` (`timing`, real-size rows, 1 person + 5 other columns).
- [ ] **Step 2: Run** `poetry run pytest tests/test_internal_columns.py tests/test_internal_overlay.py tests/test_app_internal.py -k person -q` -> FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** fast suite green; `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_internal_columns.py
  tests/test_internal_overlay.py tests/test_app_internal.py tests/test_store_contract.py -rs`, then on
  its own the same prefix with `tests/test_internal_overlay.py -m timing -k person -rs`; a skipped
  `db` / `timing` test fails the step (PG run rule).
- [ ] **Step 5: Commit** `feat(internal-columns): Person column type`.

**What can go wrong**
- *Race: PM marks Jane inactive while Staff assigns Jane:* the value write re-reads the person inside
  its transaction (`SELECT ... FOR SHARE` on the directory row) so the two serialise; whichever commits
  second sees the other's state. Contract test with a barrier.
- *Directory rename after assignment:* overlay is per request, so the new name shows on the next rows
  request; cached rows never hold labels (phase-1 overlay contract).
- *A Person value sent as one string id* (hand-crafted request): normalised to `[id]`.
- *Two writers editing the same RFI's team:* the phase-1 value CAS (version) makes the second a 409
  conflict showing the teammate's list; lists are never merged silently.
- *Excel export of 6,500 rows:* labels come with the rows response (`internalPeople` map), no extra
  request; export resolves the label through the map (Task 7). Payload: one map entry per distinct
  person (tens), not 6.5k repeated labels.
- *Search / filter by person:* `q` does not match internal values (phase-1 non-goal); AG Grid's column
  filter works on the label via `valueGetter` (Task 7). Stated in the UI help text, not silently.

**As built (2026-12-06; binding for Tasks 5b, 7, 9, 9b, 9c):**
- Step 0: the merged phase-1 `get_internal_values(project_id, column_ids, view_id, view_created_at,
  rfi_ids=None, *, preview=None, kind="rfi")` already returns `{column id: ColumnValues(type, cells,
  truncated)}` (one statement, the column type included), so the [HOT] fallback that adds `c.type`
  was not needed; the overlay reads Person keys from that type.
- `internal_columns.py`: `AVAILABLE_TYPES = TYPES`; a Person column outside project scope ->
  `InvalidColumn("person_project_scope")` (also a copy / preset into a view). `person_ids(value)` is
  the shape check (`bad_person` for a non-list, `unknown_person` for a non-12-hex entry,
  `duplicate_person`, `too_many_people` over `people_directory.MAX_PERSONS_PER_VALUE` = 8); a bare
  string id -> `[id]`; `[]` / `None` clear. `validate_value(column, value)` keeps its signature (no
  `person=` / `allow_inactive=` parameters: the directory check lives in the store, under the locks).
  `display_value(column, value, people=None, *, with_status=False)` ("; "-joined labels, an id not in
  `people` -> "Unknown person"; `with_status` adds `people_directory.display_suffix`: " (inactive)" /
  " (left NYA)", the wording of revision 1, not the older " (former)"), `display_initials(value,
  people)` (", "-joined initials, a person without initials by label), `sort_key(column, value,
  people=None)` (lead's label casefolded, then team size; an empty team last). Pure store helpers
  shared by both stores: `team_ids`, `team_person(d, firm)` (status via `people_directory.status_of`,
  so `firm_inactive` / `former` are judged), `check_team(...)` (UnknownPerson; only ids **added**
  relative to the stored team are judged by `assignable`; returns the added non-active ids),
  `inactive_audits(audit, added)`.
- Store (`set_internal_value(..., allow_inactive=False)`, both stores + Store protocol): after the
  column (FOR SHARE), the new team's directory rows (`FOR SHARE`, id order), then their firm rows
  (`FOR SHARE`, id order, a second statement: `FOR SHARE` cannot lock the nullable side of a LEFT
  JOIN, and the firm status is read under its lock), then the cell lock row and the value row. Lock
  order column -> directory -> firm -> cell lock -> value; `set_directory_active` /
  `set_firm_status` take FOR UPDATE on their row only, so no cycle. **Deviation:** no
  `extra_audit` / `person_ids` parameters and no `added_inactive` return: the store derives the team
  from the column it locked and writes one `inactive_person_assigned {column, columnName, view,
  viewName, rfi, rfiNumber | itemKind, itemNumber, person, status}` per added non-active person in
  the same transaction as `internal_value_set` (a refused write leaves neither; the route cannot
  forget it). New errors in `backend/store.py`: `UnknownPerson` (400 `unknown_person`),
  `PersonNotAssignable(code, {label, status})`. Admin portal: label "Inactive person assigned"
  (group Fields) and a summary ("Assigned someone marked inactive / someone who left NYA in NYA
  column ... on RFI ...").
- Route `PUT /views/{v}/internal-values`: body `allowInactive` (default false) counts only with
  `manage_members`; refusals: 400 `unknown_person`; 403 `{error: "person_inactive" |
  "person_former", person: {label}}` (+ `scope: "firm"` when inactive at NYA); 400
  `person_unnamed`. A Person cell goes through the same cell-lock (423) and live `cell` notify path
  as every NYA cell (live `cells` frames carry the id list; open tabs label ids from `GET /people`,
  reloaded on a `peopleStamp` change, R2.9).
- `internalPeople` (`internal_overlay.people_map`: `{id: {label, initials, status}}`, one
  `directory_labels` read per response, unknown / malformed -> "Unknown person" + one WARNING with
  project and column, never the value) is in: the rows response (always with `nya:` keys; `{}` when
  none), the decision response and its 409 body (always), the detail read, the PUT 200 and 409
  bodies, and the archived-column export (`display` = "Name (INI)" + status suffix, `value` = the
  id list). `overlay(...)` now returns the map; `ViewService._current_view` returns `(row, bucket,
  people)`; `errors.Conflict` gained `people`. The RFI route golden file
  (`tests/golden/rfi_routes.json`) gained the `internalPeople` keys (additive).
- Timing (`test_overlay_person_6500_rows_under_25ms`, local Postgres, 6,500 RFIs, 1 Person column at
  20 % fill + 5 other columns): the Person column's overlay alone 14.6 ms median (budget 25 ms); it
  adds ~5 ms to the overlay of the 5 other columns (24 -> 30 ms).

#### Revision deltas for Task 5b (binding over the Task 5b text below)

- Matching runs over `list_directory` (every kind and status; staff initials history includes firm
  reservations). "Add as outside person…" stays for unmatched parts; an unmatched part that looks like
  NYA staff initials gets a second action "Find in the NYA list…" (opens the Task 8 staff picker with
  the text as the query; adding the person then re-previews).
- The route additionally refuses while no person is in the project directory (400 `no_people`: "Add
  the project's people first"), so a conversion never runs against an empty directory by mistake.

### Task 5b: Convert Text columns to one Person column (after Task 5; its store part is hot)

**Built by default (converge r1, consistency pass 2026-12-05, Q12 default "phase 1 first").**
Internal-columns phase 1 (Text columns, 8b's Text-"Engr" rule and the "A Person type is coming"
help line) is built at stage 3 and may reach `main` before this plan, so production Text "Engr"
columns can exist and need this conversion. Rule, no judgment call: build Task 5b when
internal-columns phase 1 reached `main` (or `release/next2` with it was shipped) before this plan;
skip it only when the user answered Q12 "together" **and** phase 1 is not yet on `main` when this
plan starts. Task 5 Step 0 records which case applies in the branch's first commit message
(`release cut: phase 1 first` or `release cut: together`); with no answer on file the default is
"phase 1 first" = built.

Why: phase 1 ships Text but not Person, and a column's type is fixed. Teams that need "Engr" on day
one will make a Text column "Engr" holding initials (the Excel habit), and since Staff can only
create view-scope columns, the realistic day-one setup is **several** view-scope Text "Engr" columns,
one per INC view (INC 2's and INC 3's logs both have Engr; view-scope names clash only within their
own view, phase-1 `name_conflict`). Without a conversion those initials stay stranded as free text,
and a project-scope Person "Engr" could not even take the name while any same-name column lives
(a project-scope name clashes with every non-archived column). So one conversion takes **every**
same-name Text column together and merges them into one value per RFI.

Written against the **hardened** phase-1 contract (internal-columns round 1, items 6-7): values
carry no view id, `internal_values` PK `(project_id, column_id, item_id)`, one value per column per
RFI; a view-scope column belongs to exactly one view.

**Files:**
- Modify **[HOT]** `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`,
  `tests/test_store_contract.py` (one after the other with Task 5's hot step, never in parallel):
  `convert_internal_columns_to_person(pid, col_ids: Sequence[str], *, expected_versions: dict[str,
  int], expected_values_hash: str, matches: dict[str, list[str]], by, by_name) -> dict`
  (`matches` keyed by `rfi_id` (the item id), value = the ordered person id list from
  `match_person_cell`).
- Modify `backend/app_internal.py` (route), `backend/internal_columns.py`:
  `values_hash(rows)` = sha256 over the sorted `(column_id, item_id, version)` triples of every
  value row of the source columns (no view id; there is none), and pure
  `plan_person_conversion(sources: list[dict], values: list[dict], people: list[dict]) -> dict`
  (per RFI: every source column's text, `match_person_cell` per text, the merged result below);
  in `tests/fakes.py` the method goes in `_GENERATION_SELF` (not `_GENERATION_NEUTRAL`: it rewrites
  `views` rows, a view input, and calls `_moved()` itself, like phase 1's
  `create_internal_column(add_to_view=...)`).
- Create `frontend/src/components/columns/ConvertToPersonDialog.jsx`; modify
  `frontend/src/components/ColumnsPanel.jsx` (row menu item "Convert to Person column…" on Text
  columns, `edit_settings` + `manage_members` only), `frontend/src/lib/api.js`
  (`convertColumnsToPerson(body)`). **Invoke impeccable + taste skills before writing JSX.**
- Test: `tests/test_internal_columns.py` (pure plan), `tests/test_app_internal.py`,
  `tests/test_store_contract.py`, `frontend/src/components/__tests__/convertToPerson.render.test.jsx`.

**Route:** `POST /api/projects/{pid}/internal-columns/convert-to-person` (`edit_settings` **and**
`manage_members`: inactive matches are assignments of inactive people; no mode check: retire-legacy
C2 is merged, so there is no legacy mode and no 409 `legacy_mode`). Body `{columnIds: [...], versions: {id: n}, confirm: false}` -> **preview** (writes
nothing, audits nothing). Source rules (checked on preview and again on convert):
- every id is a non-archived **Text** column of this project (else 400 `not_text_column`, naming it);
  all share one folded name (else 400 `names_differ`); at most one is project-scope; view-scope
  sources are in different views (guaranteed by `name_conflict`).
- the set must be **complete**: every non-archived column of the project whose folded name equals
  the target name must be in `columnIds` (else 409 `same_name_column_left_out` with
  `{column: {name, type, viewName}}` per left-out column, worded "Engr in INC 4 is not part of this
  conversion; include it or rename it first"). A same-name column of another type (e.g. a Choice
  "Engr" in INC 5) cannot be converted, so it is named in the same 409 and must be renamed first;
  this is the `DuplicateName` the create step would otherwise raise, mapped to a worded error
  before anything is written.
- the dialog opens with every same-name Text column pre-selected (from the field source's
  internal list, all views) and says so: "Converts Engr in INC 2, INC 3 and INC 4 into one
  project-wide Person column. Each RFI keeps one team, shared by every view."
Preview answer: `{name, sources: [{viewName | "Whole project", values}], valuesHash, counts:
{matched, matchedInactive, unmatched, ambiguous, conflicting, tooMany, empty}, rows: [{rfiNumber,
texts: [{viewName, text}], result: "matched"|"unmatched"|"ambiguous"|"conflicting"|"too_many",
people?: [{label, status}], failedParts?: [{text, result}]}], unmatchedTexts: [{text, count}],
internalPeople}` (RFI numbers and view names, never ids). Per RFI (`plan_person_conversion`):
each source text through `match_person_cell` over `list_directory` (every status); the RFI is
`matched` when every non-empty source text matches **and** all matched lists are equal (same ids,
same order; "AG, AZ" in INC 2 and "AG, AZ" in INC 3 -> one value); `conflicting` when two source
columns hold texts that resolve to **different** lists (ES in INC 2, JB in INC 3), never
auto-picked; `unmatched` / `ambiguous` / `too_many` when any text fails (the whole RFI, never a
partial list; `failedParts` names the part).
Body `{columnIds, versions, valuesHash, confirm: true}` -> **convert**, one transaction:
1. take the project row lock **first** (`self._lock_project(conn, pid)` / `_locked_views`, the lock
   phase 1's create / update / archive take before their column row), **then** lock every source
   column `FOR UPDATE` in sorted id order (converge r3: the reverse order deadlocks against a
   concurrent phase-1 rename / archive of a source column, which holds the project lock and waits on
   the column row). Lock order for every write in this plan: project row -> column rows (sorted id)
   -> directory rows -> value rows; any version mismatch -> 409
   `stale_internal_column` (naming the view); re-check the source rules above (a same-name column
   created since the preview -> 409 `same_name_column_left_out`); recompute `values_hash` over all
   sources -> differs from the preview's -> 409 `stale_preview` (someone edited a value; the dialog
   re-previews), nothing written;
2. re-run the matching inside the transaction (the directory may have changed; a person marked
   inactive since the preview is still written, status shown in the result);
3. archive **every** source column (`internal_column_archived` each, as phase 1), then create the
   Person column with the **same name**, project scope (`internal_column_created` with
   `convertedFrom: [{name, viewName}]`); the Person column row carries phase 1's `origin`
   (as `copiedFrom` / `preset` do) = `{convertedFrom: [{column: <source column id>, view: <view
   id or null>}]}` and the columns list returns it as `convertedFrom: [{columnId, viewName}]`
   (converge r4.1: the INC 3 log reads the old texts through it, Task 9); `name_conflict` passes because every non-archived
   same-name column was a source and is now archived (step 1 proved the set complete under the
   locks; a concurrent same-name create waits on the project lock phase 1's create takes, or the
   `DuplicateName` it raises here is mapped to the 409 above, never a 500);
4. write one value per matched RFI (`internal_value_set`, `source: "convert"`, before = null);
   each matched inactive / former person also gets `inactive_person_assigned {source: "convert"}`;
5. in every view (shared and private) whose `columns` list **any** source key `nya:<text id>`,
   insert `nya:<person id>` right after the first source key it lists, with that key's enabled
   flag (the archived keys stay, as phase 1 keeps archived keys; shared views audited
   `view_updated`, versions bumped), so every view shows the new column where its old one was;
6. one summary audit `internal_column_converted {from: [{name, viewName}], to, name, matched,
   matchedInactive, unmatched: [{rfiNumber, text}], ambiguous: [...], conflicting: [{rfiNumber,
   texts: [{viewName, text}]}], tooMany: [...]}` (text capped at 200 chars per entry, at most 500
   entries + a count).
Unmatched / ambiguous / conflicting / too-many / empty RFIs get **no** Person value; their texts are
**not lost**: they stay in the archived Text columns (values are never deleted, readable through the
archived-column export, Project setup) and in the summary audit, **and the INC 3 log keeps
showing them** (converge r4.1): until a team is assigned, its "Engr" cell shows the old text with a
row note and the export warning names the RFI (Task 9 "Unassigned since the convert"), so the
daily log never silently loses an Engr the Text column held. The result body = the preview shape
+ `column` (the new Person column) and the dialog's done state lists the unmatched and conflicting
RFIs by number with each view's text and "Open archived Text columns" -> Project setup archived list.
Limit: 20,000 values over all sources per conversion (else 413 `too_many_values`, never a partial
conversion).

**Dialog (UI):** title "Convert "Engr" to a Person column". Sources line: "Engr in INC 2, INC 3 and
INC 4 become one project-wide column. Each RFI keeps one team, shared by every view." Step 1
preview: counts as sentences ("212 RFIs match a team. 14 values match nobody: JB (9), MK (5).
3 RFIs hold different teams in INC 2 and INC 3."), the unmatched parts each with "Add as outside
person…" (opens AddPersonDialog prefilled with the initials; Task 8) and "Preview again"; a table
of the non-matched rows (RFI number, each view's text, why). A left-out same-name column (409)
shows its view and type with "Rename it in that view first". Primary button "Convert" states what
happens: "Creates the Person column "Engr", writes 212 values, keeps the 17 others in the archived
Text columns. Until you assign their team, the INC 3 log shows their old text with a note."
(converge r4.1) No partial state: the dialog never offers "convert only matched rows" separately
because that is what Convert does, stated up front.

- [ ] **Step 1: Failing tests:** pure `test_plan_conversion_merges_equal_lists`,
  `test_plan_conversion_cross_column_conflict` (ES in INC 2, JB in INC 3 -> conflicting, both texts
  listed), `test_plan_conversion_team_cells` ("AG, AZ" -> [AG, AZ]; "JB w/ XQ" -> unmatched with
  XQ named), `test_values_hash_has_no_view_id` (hash over `(column_id, item_id, version)` only;
  order of input rows does not change it); store
  `test_convert_merges_same_name_view_columns` (INC 2 "Engr" + INC 3 "Engr" -> one project-scope
  Person "Engr"; both Text columns archived; matched values written with audit; each view listing
  its old key lists the new one right after it; summary audit),
  `test_convert_cross_column_conflict_listed` (RFI with ES in INC 2 and JB in INC 3: no Person
  value, both texts still in the archived columns, listed under `conflicting`),
  `test_convert_refused_when_a_same_name_column_is_left_out` (three "Engr" columns, two sent ->
  409-mapped `same_name_column_left_out` naming the view, nothing written; a Choice "Engr" in
  another view -> same refusal),
  `test_convert_single_project_scope_text_column` (the one-source case),
  `test_convert_person_column_records_sources` (converge r4.1: the new column's `origin` lists
  every source column id with its view; the columns list answers `convertedFrom` with
  `columnId` + `viewName`),
  `test_convert_stale_values_hash_writes_nothing`, `test_convert_keeps_unmatched_text_in_archived_column`,
  `test_convert_matches_old_reserved_initials`, `test_convert_inactive_match_audited`,
  `test_convert_concurrent_same_name_create_never_500` (Postgres, barrier: a same-name column is
  created between preview and convert -> 409, nothing written),
  `test_convert_concurrent_source_rename_no_deadlock` (Postgres, two connections, barrier; converge
  r3: a phase-1 `update_internal_column` rename and, in a second run, `set_internal_column_archived`
  of one source column run concurrently with a convert of that name -> each ends in success or a
  409-mapped error (`stale_internal_column` / `same_name_column_left_out`), never
  `DeadlockDetected` or a 500; asserts the convert took the project lock before any column lock);
  app `test_convert_preview_writes_and_audits_nothing`,
  `test_convert_needs_edit_settings_and_manage_members`, `test_convert_refused_for_non_text`
  (400 `not_text_column`), `test_convert_names_differ_400`,
  `test_convert_response_has_no_ids` (no person id, column id or RFI id outside `internalPeople`
  keys / `column.id`);
  vitest: every same-name Text column pre-selected and named in the sources sentence, preview
  sentences, "Add as outside person" prefill, stale preview re-runs, left-out column 409 wording,
  done state lists unmatched and conflicting RFIs by number with each view's text.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement.**
- [ ] **Step 4: Run** fast suite green; `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_store_contract.py
  tests/test_app_internal.py -rs` and on its own the same prefix with `-m timing -k convert -rs`
  (no skipped `db` / `timing` test); `npx vitest run && npm run lint`.
- [ ] **Step 5: Commit** `feat(internal-columns): convert Text columns to one Person column`.

**What can go wrong**
- *A value edited between preview and convert:* `valuesHash` (over every source) -> 409
  `stale_preview`, nothing written.
- *A same-name column the dialog did not know about* (created in another tab, or a non-Text one):
  409 `same_name_column_left_out` naming its view, before and inside the transaction; never a
  `DuplicateName` 500 and never a half conversion.
- *Team cells* ("AG, AZ", "AM, HDR", "JB w/ ES"): split by `match_person_cell`, matched only when
  every part resolves; otherwise the whole RFI is unmatched and listed with the failing part.
- *Two people with the same name:* `ambiguous`, listed; initials match first so typical "ES" cells
  never hit this.
- *Different teams in two views for one RFI:* `conflicting`, no value, both texts kept and listed;
  the PM sets the team by hand afterwards (one click per RFI from the done list).
- *Huge column set:* one transaction over at most 20,000 rows (6,500 RFIs typical), audit rows
  inserted with `executemany`; timing test `test_convert_6500_values_under_3s` (`timing`, Postgres,
  two sources).
- *Old app instance during the deploy:* the route is new; old code never reads it.

**As built (2026-12-06; binding for Tasks 7, 8, 9, 9b):**
- Pure rules in a new module `backend/person_convert.py` (not `internal_columns.py`, already 830
  lines): `check_sources(columns, ids, views_by_id)` (`ConversionRefused(code, **detail)`:
  `bad_sources` (empty / duplicate ids / two project-scope sources), `not_text_column {column:
  {name}}` (archived, non-Text or non-RFI), `names_differ`, `same_name_column_left_out {columns:
  [{name, type, viewName}]}`; unknown id -> KeyError; sources ordered project scope first, then by
  creation), `values_hash`, `plan_person_conversion(sources, values, people, views)` ->
  `{items: {rfi id: {texts: [{columnId, viewName, text}], result, ids?, failedParts?: [{text,
  result, viewName}]}}, counts: {matched, matchedInactive, unmatched, ambiguous, conflicting,
  tooMany, empty}, unmatchedTexts: [{text, count, looksLikeInitials}]}` (a failing text decides
  the RFI in the order unmatched > ambiguous > too_many; blank texts are skipped; an RFI with only
  blank texts is `empty`), `view_columns_with`, `summary_audit`, `convert_rows`, `value_audits`,
  `StalePreview`, `TooManyValues`, `MAX_VALUES = 20_000`. Tests `tests/test_person_convert.py`.
- Store `convert_internal_columns_to_person(pid, col_ids, *, expected_versions,
  expected_values_hash, by, by_name)` (both stores + protocol). **Deviation:** no `matches`
  parameter: the store reads the directory and runs the matching itself inside the transaction
  (the plan's step 2 anyway). Lock order project row -> source columns `FOR UPDATE` (sorted id) ->
  matched directory rows / their firm rows `FOR SHARE` (`_team_people`) -> value inserts. Every
  refusal (StaleInternalColumn, ConversionRefused, StalePreview, TooManyValues, KeyError) writes
  nothing. Values and audit rows go in with `executemany`; one `cell` notify is not sent per value
  (the `columns` notify of the new project-scope column makes open tabs reload), plus one `view`
  notify per rewritten view. The fake lists it in `_GENERATION_SELF` (moves the generation only
  when a view was rewritten). `internal_column_values` rows now carry `version` (additive).
- **Deviation (no migration):** `internal_columns` has no origin column (phase 1 keeps
  `copiedFrom` / `preset` only in the `internal_column_created` audit). The Person column's
  sources are read back from the `internal_column_converted` audit row (`from: [{column, view,
  name, viewName}]`, `to`) by the new read `Store.internal_columns_converted(pid) -> {person column
  id: [{column, view}]}` (one statement on the `audit_log_action_at` index, run only when a listed
  column is a Person column). `GET /internal-columns` (both forms) answers `convertedFrom:
  [{columnId, viewName}]` on a converted Person column; Task 9's converted-texts route uses the
  same read. Switching to a stored column would need a new migration number (not taken here).
- Route `POST /internal-columns/convert-to-person` (`edit_settings` + `manage_members`, body
  `{columnIds (1-20), versions, valuesHash?, confirm}`): 400 `no_people` (empty directory),
  `not_text_column`, `names_differ`, `bad_sources`, `bad_request` (confirm without valuesHash);
  409 `same_name_column_left_out` (also for a `DuplicateName` raised by a concurrent create: the
  set is re-checked to name the column), `stale_internal_column {column, viewName}`, `stale_preview`;
  413 `too_many_values`. Preview 200 / convert 201 body: `{name, sources: [{viewName, values}],
  counts, rows (only the RFIs that get no value, by RFI number, at most 500 + rowsMore),
  unmatchedTexts, internalPeople, valuesHash (preview only), column (convert only, with
  convertedFrom)}`. `runtime._NO_PREWARM` no longer matches `internal-columns/convert-to-person`;
  `PrewarmOnWrite` reads the body (`_BODY_DECIDES`) and forgets the generation / kicks the
  pre-warm only for `confirm: true` (the preview writes nothing).
- Frontend: `lib/convertToPerson.js` (words, `sameNameTextColumns`), `components/columns/
  ConvertToPersonDialog.jsx`, the edit dialog of a Text NYA column offers "Convert to Person
  column…" (RFI views, `edit_settings` + `manage_members`; ColumnsPanel `canManageMembers`,
  MainPage passes it and `onOpenArchived` -> Project setup `#archived-columns`). Until Task 8's
  AddPersonDialog and staff picker exist, the dialog's "Add as outside person…" (name, company,
  initials prefilled) and "Find in the NYA list…" (`GET /people/candidates`, "Add to project")
  are small inline forms over `POST /people` (`api.addProjectPerson`, `api.peopleCandidates`);
  Task 8 may swap them for its own dialogs. After a convert the panel merges the archived sources
  and the new column into the field source and re-reads the open view.

### Task 6: People CLI (`backend/people_cli.py`)

> **Revision 2:** binding over this task where they differ: R2.3 (CSV and email-only lookups), R2.8 (`graph-check`) (section "Revision 2" above).

**Files:** Create `backend/people_cli.py`; Test `tests/test_people_cli.py`.
Run from the repo root; local database unless `ENV_FILE=.env.production PG_ALLOW_REMOTE=1` with the
user's OK; the CLI prints the database host before any `--confirm` write.

**Commands:**
- `python -m backend.people_cli firm-refresh [--csv <file>] [--confirm] [--by <upn>]`: without
  `--csv` reads Graph (`FIRM_DIRECTORY_SOURCE` is not required for the CLI; it uses the local
  credential, Azure CLI sign-in locally); prints the plan as counts plus one line per add / link /
  disabled / missing / ambiguous person (`add  Ada Example  ada@...` - names and emails on the operator's
  screen only, never ids); without `--confirm` writes nothing; with it applies under the lease (busy ->
  exit 1 "a refresh is running"). Exit 0 ok, 1 warnings or busy, 2 `GraphError` / CSV format error
  (the code in words).
- `python -m backend.people_cli firm-review-export --out backups/firm-review.json`: writes the people
  still "Not yet reviewed" (and suggestions) as `{"keep": [], "leaveOut": [{upn, name, suggestion}],
  "review": [{upn, name, jobTitle, department}]}` for an offline prune; refuses a path outside
  `backups/` or inside a git-tracked folder (`git check-ignore`; git unavailable -> warning).
- `python -m backend.people_cli firm-review --file backups/firm-review.json [--confirm] [--by <upn>]`:
  applies `keep` / `leaveOut` lists (by UPN, else email), plus optional `inactive` / `left` lists;
  unknown UPNs listed (exit 1); version taken at read time (a person changed meanwhile -> listed,
  skipped, exit 1).
- `python -m backend.people_cli firm-list [--status active|inactive|left] [--review new|kept|excluded] [--emails]`.
- `python -m backend.people_cli firm-status --email <e> --status active|inactive|left [--confirm] [--by <upn>]`.
- `python -m backend.people_cli import --project <id> --file backups/people-<project>.json [--confirm] [--by <upn>]`:
  file `{"staff": [{email, role, initials?, inactive?}], "outside": [{name, company?, email?, initials?,
  inactive?}], "companies": [{label, initials?, inactive?}]}`; staff resolve through the firm list
  (missing -> listed, exit 1, unless `--create-firm-people` which adds them as manual firm people);
  dry run prints `add|exists|reactivate?|conflict: initials NR held by ...`; idempotent; members marked
  `inactive: true` get directory rows and reserved initials but no access (UCSF NR, JP).
- `python -m backend.people_cli reserve-from-audit --project <id> [--confirm]`: as the earlier plan
  (converge r2): lists every member deleted before this release found in `member_added` /
  `member_removed` / `role_changed` / `member_name_filled` / `member_initials_set` audit rows with no
  `project_members` row, with the initials source or "initials unknown (derived at sign-in, never
  audited): supply them in the import file"; `--confirm` re-adds the known ones as inactive staff
  linked to firm people (found by email, else created manual); exits 1 while any is unknown; never
  guesses initials.
- Exit 2: unknown project, unreadable file, refused path.

- [x] **Step 1: Failing tests** (fake store, stub Graph): `test_firm_refresh_dry_run_writes_nothing`,
  `test_firm_refresh_confirm_applies_and_prints_counts`, `test_firm_refresh_busy_exit_1`,
  `test_firm_refresh_graph_forbidden_exit_2_words`, `test_firm_refresh_csv`,
  `test_firm_review_export_refuses_tracked_path`, `test_firm_review_apply_and_unknown_upn_exit_1`,
  `test_firm_status_cli_audited`, `test_import_dry_run_reports_and_writes_nothing`,
  `test_import_confirm_idempotent`, `test_import_staff_not_in_firm_list_exit_1`,
  `test_import_inactive_member_has_no_access`, `test_reserve_from_audit_finds_deleted_members`,
  `test_reserve_from_audit_reports_sign_in_derived_initials_unknown`, `test_unknown_project_exit_2`.
- [x] **Step 2: Run** `poetry run pytest tests/test_people_cli.py -q` -> FAIL. **Step 3: Implement.**
- [x] **Step 4: Run** fast suite green. **Step 5: Commit** `feat(people): people CLI (firm refresh, offline prune, import, audit reservations)`.

**What can go wrong**
- *Employment data in git:* every file path is checked (ignored `backups/` only); the CLI never writes
  outside it.
- *Running against live by accident:* the Settings guard (`PG_ALLOW_REMOTE`) and the printed host.
- *Local Graph read with a personal sign-in that cannot read `accountEnabled`:* the plan reports
  `entra_state unknown` for everyone and says "accountEnabled was not returned; disabled accounts
  can't be flagged from this sign-in" (loud); use the CSV instead.

**As built (2026-12-06; binding for Task 10's docs):**
- `backend/people_cli.py` has every command above plus `graph-check` (R2.8); `tests/test_people_cli.py`
  (21 tests, in-memory store, Graph / credential / git stubbed).
- **Store delta (hot files, run alone):** `assign_firm_person(..., inactive=False)`: `inactive=True`
  writes the new assignment inactive in the same transaction (audit `member_added` then
  `person_inactivated`; never any access), is allowed also for a person inactive at NYA or left
  (only left out is refused: `firm_rules.firm_refusal(r, inactive=)`), returns an already listed
  person unchanged, and is exclusive with `reactivate`. Contract test
  `test_assign_inactive_writes_no_access_and_allows_former` (both stores). Reason: the import's
  "inactive members" (UCSF NR, JP) are usually people who left; the two-step assign + mark
  inactive would refuse them (`person_former`) and briefly grant access.
- `FirmDirectoryRefresher.run(..., on_plan=)` hook: `firm-refresh --confirm` prints the plan it
  applies from the one Graph read (no second read).
- Paths: written files only under `backups/` and git-ignored; a file **read** inside the repository
  must be git-ignored (a file outside it, e.g. a Downloads CSV, is allowed); git unable to tell ->
  a warning.
- `import` never changes people already listed (`exists`; `reactivate?` / "the file says
  inactive" are reported, done on the setup page). Staff entries take an optional `name` (needed
  with `--create-firm-people`). Exit 1 on any conflict / refusal / missing person.
- `reserve-from-audit` reads old-format audit rows (detail `email`); a person not on the NYA list
  is created as a manual NYA person **named by their email** (the old audit never held names;
  the output says to name them in the People tab) with the audited initials as firm initials;
  when those are another NYA person's initials it refuses (supply the person in the import file).
- `firm-review`: a stale person (changed since the read) or a refused leave-out (on projects) is
  listed and skipped, the rest applied (batch retried without them); exit 1.

#### Revision deltas for Task 7 (binding over the Task 7 text below)

- `frontend/src/lib/api.js` additionally gets `peopleCandidates(q)`, `assignStaff(body)` (the `POST
  /people` staff body) and the firm calls `listFirmPeople()`, `refreshFirmPeople()`,
  `firmRefreshState()`, `importFirmCsv(file, {confirm})`, `reviewFirmPeople(changes)`,
  `addFirmPerson(body)`, `updateFirmPerson(id, body)`, `setFirmStatus(id, status, version)`
  (`listFirmPeople` / `setFirmLeft` of the earlier text are replaced by these).
- `frontend/src/lib/people.js`: statuses gain `firm_inactive` ("(inactive)" in cells, "Inactive at NYA"
  in lists); `pickerOptions` treats `firm_inactive` like `inactive`.
- New `frontend/src/lib/firmPeople.js` (pure, tested in `firmPeople.test.js`): review filters (`To
  review`, `Kept`, `Left NYA`, `Left out`, `All`) with counts, suggestion words, Entra state words,
  "Possible duplicates" (same folded name), refresh-state words (last refresh time in Pacific,
  `graph_forbidden` -> the consent sentence), error words for every new code.
- `usePeople`'s old-API fallback is unchanged; `useFirmPeople` (in memory only) loads `GET
  /api/firm/people` for Admins, with a 404 from an old API -> `oldServer: true` and the tab shows "The
  NYA list is being updated. Reload in a minute." (never an error box).

### Task 7: Frontend data layer (people)

> **Revision 2:** binding over this task where they differ: R2.7 (`/api/me` 403 `left_company`, raw CSV body), R2.9 (section "Revision 2" above).

**Files:**
- Modify: `frontend/src/lib/api.js` (`listPeople()`, `addPerson(body)`, `updatePerson(id, body)`,
  `setPersonActive(id, active, version)`, `listFirmPeople()`, `setFirmLeft(email, left, version)`,
  `setInternalValue` gains `allowInactive`), `frontend/src/lib/cellFormat.js` (person cells:
  `formatCell` -> each person `label + displaySuffix(status)` joined with `"; "`;
  `formatCellForExport` -> labels (Name (INI)) joined with `"; "`, no status marker **(call; Q3)**),
  `frontend/src/lib/internalColumns.js` (phase 1: Person in `validateInternal` (an ordered id list,
  1..8 distinct, a bare string read as `[id]`); **keep phase 1's two-argument signature** and add an
  optional third: `displayInternal(column, value, people = undefined)`. Callers keep passing the
  value they already read from `row[key]` (phase 1: the value lives in the row key; `_internal[key]`
  is only the version); a Person column resolves each id in `value` through `people` (the per-view
  `internalPeople` map; missing map or entry -> "Unknown person"), every other type ignores the
  argument, so `internalFilterText`, the ExportButton formatter, Task 8b's INC 3 log fill, the
  archived-values export and the shared Python/JS parity fixture (`tests/data/internal_values_cases.json`)
  keep working unchanged; the callers that can meet a Person column pass `internalPeople`; new
  `displayInternalInitials(column, value, people)` -> `"AG, AZ"` for the INC 3 log;
  `internalFilterText` for Person = every label and every initials of the list, so the header filter
  finds an RFI by any team member, not only the lead), `frontend/src/lib/viewState.js` / `hooks/useView.js`
  (phase 1: merge each response's `internalPeople` into one per-view map held beside the rows, so
  the rows, decision, PUT 200, 409 and detail-read answers all resolve; a later map entry for the
  same id replaces the earlier one)
- Create: `frontend/src/lib/people.js` (`personLabel`, `displaySuffix`, `searchKey` (mirrors
  Task 1 with the same fixture table), `sortPeople`, `pickerOptions(people, {showInactive, query})`,
  `assignable(p, {allowInactive})`), `frontend/src/hooks/usePeople.js` (loads `GET /people` once per
  project and on demand; in memory only, **not** localStorage (personal data) **(call)**; exposes
  `{people, canSeeInactive, reload, error, oldServer}`). **Deploy skew** (the SWA frontend usually
  lands before the API): a **404** from `GET /people` means "old API", never an error: for callers
  with `manage_members` the hook falls back to the existing `GET /members` list, mapped to directory
  shape (kind `member`, `status: "active"`, `signIn` from today's `status`, no `personId` actions),
  and sets `oldServer: true`; for others `people: []`, `oldServer: true`. Any other failure is the
  normal `error` (Retry). A later successful `reload` clears `oldServer`.)
- Test: `frontend/src/lib/__tests__/people.test.js`, additions to `cellFormat.test.js`,
  `internalColumns.test.js`
- Person cells resolve through the response's `internalPeople` map (Task 5): `personDisplay(id,
  map)`; in the column def (`fieldColumn` / RFITable) `valueGetter`, `comparator`, `filterValueGetter`
  and the export formatter all use the **label**, never the id; a missing map entry -> "Unknown person".

- [ ] **Step 1: Failing vitest:** `no directory id appears in export cells or rendered text` (fixture
  ids planted in rows; scan export cell values and the rendered grid text for them), `person column
  sorts and filters by label`, `personLabel company equals initials shows label only`,
  `picker hides inactive and former unless showInactive`, `picker never offers unnamed members`,
  `search matches initials name company accent-insensitive`, `export person cell is Name (INI) without marker`,
  `table person cell shows (inactive)`, `unknown person shows Unknown person never id`,
  `person label resolves after a PUT, a 409 and a decision response` (each merges its
  `internalPeople` into the view map), `displayInternal reads row[key] not _internal`,
  `displayInternal keeps the two-argument form for non-person columns` (every case of
  `tests/data/internal_values_cases.json` still passes with two arguments),
  `person list displays all labels and filters by any member` ("Eleanor Siow (ES); Ana Zhou (AZ)";
  header filter "AZ" finds the RFI), `displayInternalInitials gives "AG, AZ"`,
  `old API (404 on /people) still lists members` (hook: 404 -> `/members` list for a manager,
  `oldServer: true`, no `error`; Staff -> `[]`, `oldServer: true`), `a 500 on /people is an error
  with retry`.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib` -> FAIL. **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npm run lint` green. **Step 5: Commit** `feat(people): frontend data layer`.

**What can go wrong**
- *Stale directory in the picker* (someone added a person in another tab): the picker's empty state
  offers "Reload people"; a 403/404 on save with `person_inactive` reloads the directory and says why.
- *Directory request fails:* the picker shows the error with Retry; table cells still render (labels
  come with the rows, Task 5), so nothing goes blank.
- *New bundle, old API (deploy window):* `GET /people` 404 -> `oldServer` fallback above; the
  picker is not reachable then anyway (an old API lists no Person columns), and the setup page
  keeps listing members (Task 8).

**As built (2026-12-06; binding for Tasks 8, 8b, 9, 9b):**
- `lib/people.js`: `personLabel`, `displaySuffix`, `searchKey`, `fold`, `comparePeople` /
  `sortPeople`, `assignable`, `isInactive`, `pickerOptions(people, {showInactive, query})` (a flat
  sorted list: active first, then inactive / inactive at NYA / left NYA; named people only),
  `peopleMap(list)` (-> the `internalPeople` shape), `personEntry` / `personDisplay` ("Unknown
  person", never an id), `teamIds`, `mergePeopleMaps` (later entry wins; identity kept when nothing
  changes), `UNKNOWN_PERSON`, `MAX_TEAM`, `PERSON_ID_RE`. Parity fixture
  `tests/data/people_label_cases.json` (labels, suffixes, search keys, sort order, assignability),
  read by `tests/test_people_directory.py` (`test_parity_*`) and `lib/__tests__/people.test.js`.
- `lib/internalColumns.js`: `displayInternal(column, value, people = undefined)` (Person: labels +
  status suffix joined "; "), `displayInternalInitials`, `internalFilterText(column, value, people)`
  (Person: the labels, then " | " and every member's initials), `internalComparator(column,
  getPeople)` (lead's label, then team size; the map read at sort time), `formatInternalForExport(
  column, value, people)` (labels without marker), `validateInternal` Person (`bad_person`,
  `unknown_person`, `duplicate_person`, `too_many_people`; `[]` -> null), `sameInternalValue`
  compares arrays in order. Other types ignore the extra argument.
- The per-view map lives in `data.internalPeople` (`viewState.withPeople`): `load/success` keeps the
  same list's earlier labels, `decide/settled`, `internal/settled` (`result.internalPeople`),
  `internal/conflict` / `internal/full` (`action.people`) and the new `people/merge` (`{view,
  people}`; another view's merge is ignored) merge into it. `useView` passes the decision / 409 /
  PUT / detail answers' maps, exposes `mergePeople(map)` and `peopleStamp` (the last refresh
  answer's), and forwards `setInternal(..., {allowInactive})` to `setInternalValue`.
- Backend: `POST /views/refresh` answers `peopleStamp` (`store.people_stamp(pid)`; a failed read
  only logs, the answer never fails for it). Tests `test_views_refresh_carries_people_stamp_that_
  moves_on_status`, `test_views_refresh_survives_a_people_stamp_failure`.
- `hooks/usePeople.js` (`{people, canSeeInactive, canManage, loading, error, oldServer, reload}`;
  `reload()` resolves to the list, or null on an error). Old API = a 404 **without** an app error
  code (FastAPI's `{detail}`; `api.isMissingRoute`); the app's `{error: "not_found"}` (unknown
  project) is an error. `memberAsPerson` maps a member (`id` = `member:<email>`, never shown).
- MainPage reads `/people` only while the view lists a Person column; the table map =
  `peopleMap(people list)` overlaid with `data.internalPeople` (fills ids a live value brought);
  RFITable takes `internalPeople` (grid context + a stable reader for the comparator; Person
  columns are redrawn on a change, the column definitions are not rebuilt); the detail panel
  (`InternalFields`) takes `internalPeople` + `onPeople` (its reads' maps go to the view). A
  people-stamp change reloads `/people` and merges `peopleMap(list)` (no row reload). The Excel
  export takes the same map through `lookups.internalPeople`.
- Until Task 9, a Person cell is not editable in the grid (`editable: false`) nor in the detail
  panel (shown as text): no Person editor exists yet, and a text editor would write the list as text.
- `api.js`: `listPeople`, `addPerson` (`addProjectPerson` kept as an alias), `updatePerson`,
  `setPersonActive(api, id, active, version)`, `peopleCandidates`, `listFirmPeople` and
  `setFirmStatus(api, id, status, version)` (root api; replaces the plan's `setFirmLeft`: the
  route takes a status), `isMissingRoute`, `setInternalValue` gains `allowInactive`.
- `App.jsx`: a 403 `left_company` on `/api/projects` shows `LEFT_COMPANY_TEXT` ("Your NYA account no
  longer has access to this app. Ask an Admin if this is wrong.") with Sign out only
  (`lib/projects.js` `isLeftCompany`).
- Dependencies (U2): `@radix-ui/react-popover`, `@radix-ui/react-dropdown-menu`,
  `@radix-ui/react-radio-group` through `npx shadcn@latest add popover dropdown-menu radio-group`
  (`components/ui/popover.jsx`, `dropdown-menu.jsx`, `radio-group.jsx`; lockfile committed).

### Task 8: Project setup - People section (staff from the NYA list, outside people, companies, mark inactive)

> **Revision 2:** binding over this task where they differ: R2.7 (PM assignment stays unreviewed), R2.9 (section "Revision 2" above).

**Files:** Modify `frontend/src/components/setup/PeopleSection.jsx`, `frontend/src/lib/setup.js`
(`isLastPm` counts `projectStatus === "active"` PMs only; `roleChangeWarnings`; error words for
`person_inactive`, `person_firm_inactive`, `person_former`, `person_left_out`, `person_exists`,
`initials_taken` (with holder), `cannot_mark_self`, `directory_full`, `not_in_firm_list`,
`staff_fields_on_firm_list`; audit action words `person_*`, `member_added`, `inactive_person_assigned`);
Create `frontend/src/components/setup/AddPeopleDialog.jsx` (kinds: NYA staff / Outside person /
Company or group), `frontend/src/components/setup/StaffPicker.jsx` (cmdk combobox over `GET
/people/candidates`), `frontend/src/components/setup/PersonRowMenu.jsx`; Tests
`peopleSection.render.test.jsx` (update), `addPeopleDialog.render.test.jsx`, `staffPicker.render.test.jsx`,
`setup.test.js`. **Invoke impeccable + taste skills before writing JSX.**

**UI (wording in the UI/UX pass):**
- One list with a segmented filter **Active** (default) · **Inactive & former** · **All**, counts in each;
  a search box over name / initials / company when the list holds more than 20 people. Each row: initials
  chip, name, a quiet tag ("NYA · PM", "NYA · Staff", "Outside · Arup", "Company"), status words when
  not active ("Inactive on this project", "Inactive at NYA", "Left NYA"), "Invited" for staff never
  signed in (the old green "Active" sign-in badge is gone: "Active" now means "on this project").
- **Add people** (one button) opens `AddPeopleDialog` with three kinds:
  - **NYA staff** (default): `StaffPicker` searching the NYA list (debounced 200 ms, `GET
    /people/candidates?q=`); results grouped "NYA staff" and "New in the NYA list (not reviewed yet)"
    (the second group's rows say "Adding them confirms they're NYA staff"); each option shows initials
    chip, name, job title (quiet); someone inactive on this project shows "Make active again"; role
    select (Staff default / PM); initials shown read-only ("Initials ES (NYA-wide)"); when the server
    answers `initials_taken`, the dialog explains "ES is used on this project by Eric Snow (outside).
    Give Eleanor project-only initials:" with an input (1-4 letters) and retries with `initials`.
    Footer: "Not in the list? Ask an Admin to add them to the NYA list." (Admins: a link "Add someone to
    the NYA list" opening Task 8b's add dialog in place).
  - **Outside person** (name, company, email optional) and **Company or group** (label, initials 1-8
    letters, "SCHUFF" proposed for label "SCHUFF"): as the earlier plan (Appendix S Task 8), initials
    pre-filled with the client-side proposal, "Reserved for <label>" inline when taken.
- Row menu (kebab, text items): "Mark inactive on this project" / "Make active again"; staff: "Change
  role" stays inline; "Project-only initials…" (PM; rare: explains that NYA-wide initials are changed
  on the NYA list by an Admin); outside / company: "Edit…". Admins additionally see "Open in the NYA
  list" (Task 8b, the person pre-filtered).
- Mark-inactive confirm: "<Name> loses access to this project now. Their name and initials stay on
  every RFI they're assigned to; initials <ES> stay reserved for them. You can make them active again
  any time." Env Principal / Admin being marked: "They still see this project as a firm Principal /
  Admin." Last-active-PM and self warnings as today.
- **Old API during the deploy** (`usePeople().oldServer`): lists members from `GET /members` with the
  quiet note "People is being updated. Reload in a minute to add people from the NYA list."; filters,
  outside / company kinds, the row menu and every directory write hidden; today's add-member form and
  role change keep working against the old routes.
- Empty states: no outside people yet -> "No outside people yet. Add consultants or companies you assign
  RFIs to."; candidates empty -> "Nobody in the NYA list matches "<q>"." (+ the Admin link above).

- [x] **Step 1: Failing tests:** filters + counts; Remove button gone, menu shows Mark inactive;
  mark-inactive calls `POST /people/{id}/inactive` with version and the row moves; staff picker groups
  kept / new, adding a new person shows the confirmation sentence, `initials_taken` asks for
  project-only initials and retries with them, an inactive assignment offers "Make active again";
  outside person / company flows (company accepts eight letters); Admin-only "Open in the NYA list";
  last-active-PM warning ignores inactive PMs; the old-API case (members shown, note, no menu, no error
  box); keyboard: the picker meets the combobox contract (`role="combobox"`, `aria-expanded`,
  `aria-controls`, `aria-activedescendant`, Enter picks, Escape closes keeping the text).
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/components/setup src/lib` -> FAIL. **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` green.
- [ ] **Step 5: Commit** `feat(people): setup page people from the NYA list; mark inactive replaces remove`.

**What can go wrong**
- *PM marks the wrong person:* reversible from "Inactive & former"; the toast has "Undo".
- *The person isn't in the NYA list* (Entra not imported yet, brand-new hire before the refresh): the
  footer tells the PM to ask an Admin; Admins add them in place (manual firm person; the next Entra
  refresh links them by UPN).
- *Picker shows a room or a shared mailbox under "New in the NYA list":* only until the Admin's
  one-time prune; the second group is visually quieter and says what adding means.
- *Long lists:* search box; no virtualisation (revision 2, R2.9 U2).

**As built (2026-12-06; binding for Tasks 8b, 9, 10):**
- `components/ui/ComboList.jsx` is the shared combobox + listbox (no cmdk): groups as `role="group"` +
  `aria-labelledby`, `aria-selected` = chosen (not the highlight), `aria-multiselectable` when
  `multiple`, Escape closes keeping the text, optional polite `status` line, `emptyContent`,
  `focusKey` / `inputRef`. `conditions/ValuePicker.jsx` is now a thin wrapper over it; Task 9's Person
  picker reuses it (`multiple` for the team).
- `setup/StaffPicker.jsx` (200 ms debounce over `GET /people/candidates`, groups "NYA staff" / "New in
  the NYA list (not reviewed yet)", status line, Try again); `setup/AddPeopleDialog.jsx` (three kinds;
  staff: role, `reactivate` for an inactive assignment, project-only initials only after
  `initials_taken`; outside / company: initials proposed by `lib/people.js proposeInitials`, company
  up to 8 letters, `person_exists` -> "Add anyway" = `confirmDuplicate`); `setup/PersonRowMenu.jsx`;
  `setup/PersonEditDialogs.jsx` (`ProjectInitialsDialog` with "Use NYA-wide initials", `EditPersonDialog`).
  Words and helpers live in `lib/setup.js` (`PEOPLE_FILTERS`, `peopleFilterCounts`, `filterPeople`,
  `personTag`, `personStatusWords`, `markInactiveText`, `markedInactiveToast`, `describePeopleError`,
  `validateCompanyInitials`, `candidatesStatus`, `candidateItems`, the new CODE_MESSAGES).
- The old-API fallback is the previous section, moved to `setup/LegacyMembersSection.jsx` (with
  `notice`, `allowRemove=false`); `PeopleSection` renders it when `usePeople().oldServer`.
- Role changes of active staff go through the existing `POST /members` (the directory has no role
  write); the select shows only for active staff with a `memberEmail`.
- "Open in the NYA list" / "Add someone to the NYA list" call an `onOpenFirmList(person?)` prop that
  `ProjectSetupPage` does not pass yet: Task 8b wires it to the Admin People tab (until then both
  are hidden).
- The confirm line naming an env Principal / Admin (they keep access) is not shown: the directory view
  carries no firm-role data. Task 8b may add it if the view gains a `firmRole`.
- Mark inactive keeps the confirm open (busy) until the reload lands, then closes it and moves focus
  to the next row's menu (else the previous, else the filter); the toast has Undo.
- Toast hold (U19): `useToast` has per-toast timers and `holdToast(id, held)` (resume >= 2 s);
  `Toaster` takes `onHold` (hover / focus flags) and every page passes it.
- `isLastPm` counts active PMs only (`projectStatus`, else a directory person's `status`).

### Task 8b: Admin portal "People" tab (the NYA list)

> **Revision 2:** binding over this task where they differ: R2.3 ("Same person / New person"), R2.4, R2.7, R2.8, R2.9 (section "Revision 2" above).

**Files:** Create `frontend/src/components/admin/FirmPeople.jsx` (list, filters, bulk bar),
`frontend/src/components/admin/FirmPersonSheet.jsx` (one person: name override, initials, status,
projects, Entra facts), `frontend/src/components/admin/FirmImportDialog.jsx` (CSV upload + preview);
Modify `frontend/src/pages/AdminPage.jsx` (`ADMIN_TABS` += `["people", "People"]`, Admins only;
`?page=admin&tab=people`), `frontend/src/lib/adminLocation` helpers (whatever `writeAdminLocation`
lives in; grep), `backend/admin_portal.py` (audit words for `firm_person_*`, `firm_directory_refreshed`,
`person_*`, `inactive_person_assigned`; facets include them), `frontend/src/components/admin/SettingsOverview.jsx`
(the three `FIRM_*` settings listed, values only, no secrets); Tests `firmPeople.render.test.jsx`,
`firmImportDialog.render.test.jsx`, `adminPage.people.test.jsx`, `firmPeople.test.js` (Task 7's pure
words), `tests/test_admin_portal.py` (words). **Invoke impeccable + taste skills before writing JSX.**
Supersedes the admin plan's People tab (§2.6 `GET /api/admin/members`, `PeopleAcrossProjects.jsx`;
admin Q42 "wait for people-directory"): the firm list shows each person's projects, roles and project
status, which is what that tab was for.

**UI:**
- Header "NYA people". Source line under it: "From Microsoft Entra · refreshed today 5:02 AM ·
  Refresh now" (`FIRM_DIRECTORY_SOURCE=graph`), or "Microsoft Entra isn't connected. Upload the users
  file from the Entra admin center, or add people by hand." (`off`). "Upload users file" is always
  available (secondary button).
- **Banner when the last refresh failed** (`lastStatus = error`), one sentence per code:
  `graph_forbidden` "The app can't read Microsoft Entra yet: IT needs to grant it the User.Read.All
  permission. Until then, upload the users file."; `graph_no_credential` "The app's Azure identity
  isn't set up to read Microsoft Entra."; `graph_throttled` / `graph_unreachable` / `graph_failed`
  "Microsoft Entra didn't answer. The list is as of <last good refresh>. The app tries again within an
  hour." A `warning` run (missing guard, ambiguous links) shows a quieter note with the count and a
  filter link.
- **Review banner** while anyone is not yet reviewed: "14 people are new in the NYA list. Review them
  so PMs can add them to projects." -> switches to the "To review" filter.
- Filters (segmented): **To review** (n) · **NYA staff** (kept, any firm status) · **Left NYA** ·
  **Left out** · **All**; search over name, initials, email, job title, department; secondary filter
  chips "Entra account disabled", "Not in Entra any more", "Initials needed", "Possible duplicates".
- Table columns: select checkbox (labelled with the name), Name (override marked "edited"), Initials,
  Email, Job title · Department (quiet), Projects (count; hover / sheet lists names and roles), Status
  ("Active", "Inactive at NYA", "Left NYA"), Entra (only when not enabled: "Account disabled", "Not in
  Entra any more"; "Not from Entra" for manual / member-backfilled rows not yet linked).
- **First import / prune once** (To review filter): each row's suggestion as a quiet reason ("No first or
  last name", "Account disabled", "Email outside nyase.com" - the domain from settings, never
  hard-coded); bulk bar (appears when rows are selected, announced via `aria-live="polite"`): **Keep in
  the NYA list** · **Leave out** (count in the button: "Leave out 9"); a button "Select suggested (9)"
  selects every row with a suggestion so the Admin reviews them before applying. Nothing is applied
  automatically. Left-out people move to "Left out" with "Bring back to review".
- Row click opens `FirmPersonSheet`: name (Entra name + "Name shown in the app" override field),
  initials (NYA-wide; change -> confirm "ES stays reserved for Eleanor; ESI becomes her initials on
  every project without project-only initials"), status (radio: Active / Inactive at NYA / Left NYA,
  each with one line of what it does; "Left NYA" lists the projects that lose them and says "They can't
  sign in to any project. History keeps their name."), projects list (link to each project's setup
  page), Entra facts (account enabled / disabled, last seen in Entra, "Not in Entra any more" since),
  and "Recent changes" (the last 20 audit rows for this person through `search_audit(firm_only=True)`).
- "Add a person" (Admin, for someone not in Entra yet): email, name, initials optional.
- CSV import dialog: file input (accept `.csv`), "Check the file" -> preview sentences ("212 people in
  the file. 3 new, 2 now disabled, 1 back in Entra. Phone and address columns were ignored."), sample
  names, then "Import" (confirm call); errors in words ("The file has no objectId column. Download it
  again from Entra: Users > All users > Download users.").
- Accessibility: tabs keyboard-reachable; table headers `scope="col"`; checkboxes labelled; bulk bar and
  refresh progress announced politely; status never by colour alone; the refresh button shows
  "Refreshing…" with `aria-busy` and is disabled while running (another instance running -> "A refresh is
  running"); focus returns to the row after the sheet closes.

- [x] **Step 1: Failing tests:** tab visible to Admins only (Principals keep only the Projects
  overview); source line and banners per state and error code; review banner switches the filter;
  filters and counts; bulk keep / leave out sends one `review` call with versions and updates rows; a
  `stale_person` answer reloads and says "Someone changed these people meanwhile; check and try again";
  `person_on_projects` names the projects; "Select suggested" selects only suggested rows; sheet edits
  (name override, initials with the confirm, status with the project list; self -> the server's
  `cannot_mark_self` worded); CSV preview then import; old API 404 -> "being updated" note; no object
  id or firm id in the rendered text (fixture ids planted and scanned for).
- [x] **Step 2: Run** `npx vitest run src/components/admin src/pages src/lib` -> FAIL; `poetry run pytest tests/test_admin_portal.py -q` -> FAIL.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run** `npx vitest run && npm run lint && npm run build`; fast suite green.
- [x] **Step 5: Commit** `feat(admin): NYA people tab (Entra import, review, statuses)`.

**What can go wrong**
- *Admin leaves out a real person by a mis-click in bulk:* reversible ("Left out" -> "Bring back to
  review"); people on projects cannot be left out (server refuses, the names are shown).
- *Admin marks the wrong person "Left NYA":* the confirm lists the projects they lose; reversible
  ("Back at NYA"); self refused.
- *Hundreds of rows on first import:* client-side filtering over one response (2,000 people at most);
  plain rows, no virtualisation (revision 2, R2.9 U2).
- *A Principal opening `?page=admin&tab=people` by URL:* the tab is not rendered and the routes 403;
  the page falls back to the Projects overview.

**As built (2026-12-06; binding for Tasks 9, 10):**
- Frontend: `components/admin/FirmPeople.jsx` (header "NYA people", source line + "Refresh now"
  (`aria-disabled` / `aria-busy`, polite "Reading Microsoft Entra…", 2 s poll capped at 2 min ->
  "Still refreshing…" + "Check again"), refresh / stale / review banners, segmented filters with
  counts (To review · NYA staff (kept, any status) · Left NYA · Not NYA staff · All; opens on To
  review when anyone is new, else NYA staff), search, chips (Check: same person? · Entra account
  disabled · Not in Entra any more · Initials needed · Possible duplicates; shown when non-empty),
  bulk bar (Select suggested (n), Keep in the NYA list (n), Not NYA staff (n) = eligible rows only
  with the "can't be marked" note, Bring back to review (n), Clear selection), plain table with a
  tri-state "Select all shown" header checkbox and "Open <name>" link buttons; focus returns to the
  row's button after the sheet, or moves to the next row / the heading after a bulk move (U11)),
  `FirmPersonSheet.jsx` (Check: same person? -> Same person / New person; review; name shown in the
  app; NYA-wide initials with the confirm; status radios that only stage + "Save status" (Left NYA
  confirm lists the projects lost, the S8/R3.1 sentence for never-signed-in rows and "Also remove
  them from FIRM_ADMINS / FIRM_PRINCIPALS" from `/api/admin/settings`); own row: Inactive / Left
  disabled with the reason; projects (links to each project's setup page); Entra facts; "Recent
  changes"; messages via `Toaster inline`), `FirmImportDialog.jsx` (Check the file -> preview
  sentences + sample names -> Import, raw `text/csv` body both times via the new
  `api.postRaw`), `FirmAddDialog.jsx` ("Add a person"). Words and rules in `lib/firmPeople.js`
  (tests `lib/__tests__/firmPeople.test.js`); API helpers in `lib/api.js` (`reviewFirmPeople`,
  `addFirmPerson`, `updateFirmPerson`, `linkFirmPerson`, `startFirmRefresh`, `firmRefreshState`,
  `importFirmCsv`, `firmPersonAudit`). `lib/admin.js` `ADMIN_TABS` and `AdminPage.jsx` gain
  "people"; `?tab=people&who=<name>` pre-fills the search once (`writePeopleLink`); App's
  `onOpenFirmList` (Admins, Project setup "Open in the NYA list" / "Add someone to the NYA list")
  opens the People tab searching for the person (the add dialog is opened from there, not in
  place). `SettingsOverview` lists "NYA list": source, daily refresh hour, email domains.
- Backend: `admin_portal` words every firm action and `firm_directory_refreshed` (counts), and
  names people by their **current** label resolved at read time (`AuditNames.people`;
  `AUDIT_REF_KEYS` += `person`, `project`; firm ids via the new `Store.firm_labels(ids)` (both
  stores + contract `test_firm_labels`), directory ids via `directory_labels`; unknown -> "a
  person no longer listed"); `AuditQuery.person` + `GET /api/admin/audit?project=firm&person=<id>`
  (the sheet's "Recent changes"; contract `test_search_audit_person_filter`);
  `GET /api/firm/people` adds `domains` (the suggestion words); the CSV preview adds `users` (people
  in the file); `settings_overview` adds `firmDirectorySource`, `firmDirectoryRefreshHourPt`,
  `firmEmailDomains`.
- Not built: a `firmRole` on project directory rows (Task 8's env-role confirm line stays off); the
  sheet's "Not in Entra any more since <date>" shows the state only (the view has no change time).

#### Revision deltas for Task 9 (binding over the Task 9 text below)

- Picker options and the "Show inactive / former" switch treat `firm_inactive` like `inactive` (group
  header unchanged: "Inactive & former - assigning is recorded"); option rows show "Inactive at NYA" for
  it.
- The picker lists every kind of the **project** directory only (staff on this project, outside people,
  companies); the NYA list is never searched from the RFI table (adding someone to the project is a
  setup action). The empty state for PMs adds "Add people on Project setup" (link).
- `oldServer` and every other behaviour unchanged.

### Task 9: Person picker in the table and the detail panel; Person in "New NYA column"

> **Revision 2:** binding over this task where they differ: R2.9 (ComboList, Tab saves, chip buttons, retryKey, sr-only text) (section "Revision 2" above).

**Files:** Create `frontend/src/components/internal/PersonPicker.jsx`: a `PersonList` body (cmdk
`Command`) used two ways - **in the grid** rendered directly as the `cellEditorPopup: true` editor body
(AG Grid positions the popup itself; no Radix `Popover`, no portal, so clicks stay inside the grid's
popup element and do not end editing first), and **in the detail panel** "NYA fields" wrapped in the
shadcn `Popover`;
Modify `frontend/src/components/internal/InternalCell.jsx` (grid editor: Person ->
`PersonPicker` popup editor) and `frontend/src/components/internal/InternalField.jsx` (detail panel
"NYA fields": Person -> `PersonPicker` in a Popover; label via the per-view `internalPeople` map plus
the detail read's own map) (both phase 1 Task 8; `InternalEditors.jsx` does not exist),
`frontend/src/components/ExportButton.jsx` and `frontend/src/lib/inc3LogExport.js` (INC 3 log "Engr", see below; test `frontend/src/lib/__tests__/inc3LogExport.test.js`),
`backend/app_internal.py` + `frontend/src/lib/api.js` (the converted-texts read `GET
internal-columns/{id}/converted-texts`, converge r4.1; test `tests/test_app_internal.py`),
`frontend/src/components/columns/InternalColumnDialog.jsx` (phase 1 Task 7: Person type offered;
scope locked to "Whole project" with the reason shown; needs `edit_settings`),
`frontend/src/components/RFITable.jsx` (person `valueGetter` = label for sort/filter; cell renderer
shows initials chip + name, muted with "(inactive)"/"(former)"); Tests `PersonPicker.test.jsx`,
`internalEditing.render.test.jsx` (extend phase 1's), `rfiDetailPanel.internal.render.test.jsx`
(extend), `InternalColumnDialog.test.jsx`, export test for the INC 3 note.

**INC 3 log "Engr" (this task owns the Person part; spec Phase 4 + round 2, no interim note):** the
INC 3 log export (`frontend/src/lib/inc3LogExport.js`, phase-1 Task 8b) fills "Engr" from the
server's response-tag initials (`backend/inc3_log.py` `engineer_initials(text)`), and phase 1's
round-2 "team-or-server" rule already lets a same-named **Text** "Engr" NYA column win when
non-blank (disagreement named). Re-read 8b on the rebased branch (Step 0) and extend **that** code
path, never a second one: the header "Engr" also matches a **Person** column of the view
(`columnsForView`, enabled or not) whose name folds equal to "Engr" (the same fold as 8b; Person
columns are project-scope, so at most one per project can carry that name). Per row:
- Person value only -> its initials in order (`displayInternalInitials`, `"AG, AZ"`; inactive /
  former people keep their initials, no marker: the log holds initials).
- **Unassigned since the convert (converge r4.1):** the Person "Engr" column has `convertedFrom`
  (Task 5b) and the RFI has no Person value but a non-blank old text in a source Text column -> the
  cell shows the old text (the source of this view first, else every source's text as "INC 2: ES;
  INC 3: JB"), the row's "Engr" cell note says `Engr: not yet assigned in the app; old text "JB w/
  XQ"` (plus 8b's disagreement wording when the response tag differs), and the export warning
  lists these RFI numbers under "Engr not assigned since the convert (old text shown)" until the
  PM assigns a team. Read: one request per export, `GET /api/projects/{pid}/internal-columns/{id}/
  converted-texts?view=<v>` (`view`; 400 `not_converted_column` when the column has no
  `convertedFrom`; reads each source with phase 1's `Store.internal_column_values(pid, col_id)`
  (the archived export's read; at most the few sources) and answers `{texts: {<rfiId>: [{viewName,
  text}]}}` only for RFIs with no value in the Person column; the RFI ids are keys only, never
  shown). The request failing -> cells fall back to the response tag and the warning says "Old Engr
  texts could not be read; Engr shows the response tag for unassigned RFIs" (loud, never silent).
  Nothing changes for a Person column made without a convert.
- Response-tag initials only (no Person value and no old text, or no Person "Engr" column) -> the
  server value, as today.
- Both, equal (8b's comparison, reused not restated: sets of trimmed, upper-cased initials split on
  commas / spaces, so a different lead with the same members agrees) -> the assigned value (its
  order, lead first), no note.
- Both, different -> the **assigned** value wins; the row's "Engr" cell note and the export warning
  use 8b's existing disagreement wording and list ("Engr: team says AG, AZ, the response tag says
  JB"; the warning names the RFI numbers as 8b does). Never resolved silently.
- A Text "Engr" keeps phase 1's mapping (8b). A Person and a Text "Engr" are never both live (a
  project-scope name clashes with every column, `name_conflict`; Task 5b archives the Text sources
  before creating the Person column), so there is no precedence between them to decide.
`fetchInc3LogRows` already asks every listed `nya:` key (8b), so the Person value and the view's
`internalPeople` arrive with the rows; no new request. The old "is not in this log yet" note is
dropped. Rounds: 8b's round-2 `nya_rounds` note (RFIs NYA answered more than once) is unchanged;
the Engr team is the RFI's current team across rounds (spec round 2).
**Invoke impeccable + taste skills before writing JSX.**

**Behaviour:**
- Opens on double-click / Enter (phase 1 rule); input focused; typing filters by name, initials,
  company; ↑/↓ moves the active option (`aria-activedescendant`), Enter toggles the highlighted
  person in the team (`aria-multiselectable="true"` on the listbox, `aria-selected` per option);
  the chosen team shows above the input as removable initials chips in order (first chip marked
  "Lead"; "Make lead" on a chip's menu; Backspace on an empty input removes the last chip);
  **Done** (or Ctrl/Cmd+Enter) saves the list; Escape closes without saving; "Clear team" at the
  bottom when a value is set. Saving an unchanged list sends nothing. More than 8 -> the option
  list says "A team holds up to 8 people" and stops adding.
- Options: initials chip, name, quiet company/kind; people already in the team checked.
- Grid cell: initials chips in order (lead first), name of the lead after them when the cell is
  wide enough, "+2" overflow with the full list in the cell's title text; inactive / former chips
  muted with the text marker (never colour alone).
- Users with `manage_members` see a switch "Show inactive / former" below the list; when on, inactive
  and former people appear in a separate group headed "Inactive & former - assigning is recorded";
  picking one sends `allowInactive: true`. Others never see the switch.
- Unnamed (invited) members are not listed; PM/Admin see a footnote "N invited members need a name
  before they can be assigned - Project setup".
- Save errors: phase-1 rules (409 conflict shows the current person; network error keeps the choice
  marked "Not saved" with Retry). `person_inactive` (someone deactivated them meanwhile) -> toast
  "<Name> was marked inactive; pick someone else" and the directory reloads.

- [x] **Step 1: Failing tests:** keyboard flow (type "es", ↓, Enter adds the highlighted person,
  type "az", Enter, Done -> save called with `[ES id, AZ id]` in that order, not the old value);
  mouse click on an option adds it and Done saves (grid editor variant); Backspace removes the last
  chip; "Make lead" reorders; an unchanged list sends no request; Escape saves nothing; switch hidden for Staff; inactive group appears and sends `allowInactive`; unnamed
  members excluded with footnote; Person type in the new column dialog forces project scope; read-only
  users see the label only; ARIA attributes present (`role="combobox"`, `aria-expanded`,
  `aria-controls`, `aria-activedescendant`); detail panel Person field shows the label from the
  detail read's `internalPeople`; INC 3 log "Engr" in `inc3LogExport.test.js`: `engr person value
  only` ("AG, AZ"), `engr response tag only` (server value kept), `engr both agree` (no note),
  `engr both differ` (assigned wins; row note and export warning name the RFI number),
  `engr inactive person keeps initials` (no marker),
  `engr company label kept whole` (converge r4.2: the "Engr" cell "CB, YH, HDR, SCHUFF" converted
  (Task 5b) then exported reads "CB, YH, HDR, SCHUFF" unchanged; with response tag "CB" it is 8b's
  normal comparison, never an "S"), `engr text column still mapped as in phase 1`
  (no regression of 8b), `engr no person column` (as today, no note);
  converge r4.1: `engr unmatched after convert keeps old text with note` ("JB w/ XQ" shown, row
  note, RFI number in the warning), `engr conflicting after convert shows each view's text`
  ("INC 2: ES; INC 3: JB" outside INC 2 / INC 3, this view's text inside them),
  `engr old texts request fails is loud` (response tag shown, warning sentence present),
  `engr assigned after convert drops the old text` (Person value wins, no old-text note); app
  (`tests/test_app_internal.py`) `test_converted_texts_only_unassigned_rfis`,
  `test_converted_texts_not_converted_column_400`, `test_converted_texts_needs_view`.
- [x] **Step 2: Run** `npx vitest run src/components` -> FAIL. **Step 3: Implement.**
- [x] **Step 4: Run** `npx vitest run && npm run lint && npm run build` green.
- [x] **Step 5: Commit** `feat(internal-columns): person picker`.

**What can go wrong**
- *AG Grid popup editor vs a portalled popover:* AG Grid treats a mousedown outside its popup element
  as leaving the editor, so a Radix portal would end editing before the pick lands, and Enter would be
  handled by both cmdk and the grid (`stopEditing` -> `getValue` reading the old value). Hence: cmdk
  rendered inside the editor popup (no portal); colDef `suppressKeyboardEvent` returns true for
  Enter/Tab/Escape/ArrowUp/ArrowDown while the editor is open; Enter toggles the highlighted person
  inside the editor (never ends editing); **Done** / Ctrl+Enter sets the editor's value first, then
  calls `params.api.stopEditing()` (Escape -> `stopEditing(true)`, cancel). Tests: a mouse click on
  an option adds that person and Done saves the list; Enter adds the highlighted person (not the
  old value); Escape saves nothing; Enter on a non-person cell still opens the detail (phase 1
  behaviour).
- *Popup clipped by the grid viewport:* AG Grid's popup layer sits above the viewport (set
  `popupParent` = document body if clipping shows in the browser check, Task 10 Step 3); the
  detail-panel Popover uses the shadcn portal default.
- *Accidental assignment by typing then tabbing away:* superseded by revision 2 (R2.9 U4): Tab saves
  like every other NYA column editor; only Escape cancels; the hint line says so.
- *INC 3 log "Engr" disagreement hidden:* never; every differing row is named in the warning and
  its row note (tests above).
- *Engr silently lost after the Text -> Person convert (converge r4.1):* `columnsForView` drops
  archived columns, so without the converted-texts read every unmatched / conflicting RFI would fall
  back to the response tag or a blank cell with no note; the old text, the row note and the warning
  list stay until a team is assigned (tests above).

**As built (2026-12-06; binding for Tasks 9b, 9c, 10):**
- `components/internal/PersonPicker.jsx`: `TeamPicker` (the body: team chips in order, first
  "Lead", inline "Make lead" / remove buttons, polite announcements, the shared `ComboList` with
  the new `inline` mode (listbox always shown in the flow; Escape / Tab / blur left to the
  parent) and `onKeyDown` pre-handler; "Show inactive / former" for `canSeeInactive`; the
  unnamed-member footnote and "Add people on Project setup" for managers; "Reload people" on no
  match; "Clear team"; hint line), `PersonCellEditor` (the grid's popup editor: every change goes
  to the grid as `{team, allowInactive}` through `onValueChange`, so a click elsewhere or an idle
  save keeps it like the built-in editors; Done / Ctrl+Enter / Tab call `api.stopEditing()` (Tab
  then `tabToNextCell`, Shift+Tab `tabToPreviousCell`), Escape `stopEditing(true)`; a typed key
  that opened the editor starts the search), `PersonPopover` (detail panel: the team as chips +
  "Change team for <column>" / "Assign people to <column>" opening the picker in the shadcn
  Popover) and `TeamCell` (grid cell: initials chips aria-hidden, "+N" past three, the lead's
  name from an 11rem container width (`@container` / `@min-[11rem]:inline`), the full team in an
  sr-only "Team: ..." line and the title; inactive / left chips dashed + "(inactive)" /
  "(left NYA)"). Pure rules and words in `lib/personPicker.js` (`pickerItems`, `toggleMember`,
  `makeLead`, `needsAllowInactive`, `teamSrText`, `personRefusal`, `PERSON_KEYS`, ...).
- Grid wiring: the Person colDef is `cellEditor: PersonCellEditor`, `cellEditorPopup: true`,
  `suppressKeyboardEvent: retryKey || lockKey || (editing && PERSON_KEYS)` (`retryKey` exported);
  `fromEditor` unwraps `{team}`; `RFITable` passes `allowInactive` from the editor value and
  takes a `personPicker` prop ({people, canSeeInactive, canManage, loading, error, reload,
  onOpenSetup}) into the grid context; MainPage builds it from `usePeople`. No `popupParent`
  was set (Task 10 Step 3 checks clipping in the browser).
- Detail panel (`InternalFields`): Person fields are editable; opening the popover reserves the
  cell (`cellLock.begin`, as the grid editor does), a close without a save frees it, Done saves
  with the reservation's options plus `allowInactive`; held / conflict lines show labels.
- Save refusals: `classifySaveError` has a `person` kind (403 `person_inactive` /
  `person_former`, 400 `person_unnamed`): toast "<Name> was marked inactive. Pick someone else,
  or ask a PM." (the UI-pass wording), no Retry action, and `setInternal`'s new
  `onPersonRefused` option reloads `GET /people` (MainPage passes `people.reload`).
- New NYA column dialog: `TYPE_WORDS` gains Person; choosing it locks the scope to "Whole
  project" ("This view" disabled with "A Person column belongs to the whole project, so every
  view shows the same team."); without `edit_settings` nothing can be added. `PERSON_COMING`
  now reads "Need to assign people? Use the Person type; a Text column's values can be
  converted to it."
- INC 3 log: `teamCellValue(column, header, value, people)` writes a Person team as its initials
  (also used by the Submittals log, which now passes the view's map); `exportInc3Log` takes
  `people` (ExportButton passes `lookups.internalPeople`) merged with the rows answer's
  `internalPeople` (`fetchInc3LogAnswer`); `convertedMapping` finds a converted Person column the
  layout maps and, only when some exported row has no team, reads `GET
  internal-columns/{id}/converted-texts?view=<v>` once (`api.convertedTexts`). Rows carry
  `disagree` / `oldText`; `disagreementMessage` counts only disagreements, `oldTextMessage`
  says "Engr not assigned since the convert (old text shown): RFI ...", a failed read warns
  "Old Engr texts could not be read; Engr shows the response tag for unassigned RFIs.". Tests in
  `lib/__tests__/inc3LogEngr.test.js` (not `inc3LogExport.test.js`).
- Backend: `GET /api/projects/{pid}/internal-columns/{id}/converted-texts?view=` (`export`
  right; 400 `view_required`, 404 unknown view or column, 400 `not_converted_column` for a
  column that is not a converted Person column) -> `{texts: {rfiId: [{viewName, text,
  thisView}]}}` for RFIs with no team, this view's source (and a project-scope source) first,
  blank texts skipped. Added to `tests/test_app.py` PROTECTED.

#### Revision deltas for Task 9b (binding over the Task 9b text below)

- Admin portal `pms` switch: `list_directory(pid)` filtered to `status == "active"` (which now also
  excludes firm-inactive and former people), kind `staff`, role `pm`; test
  `test_admin_responses_pms_skip_inactive_pm` adds a firm-inactive PM case.
- The tally lists firm-inactive and former people with their marker while they hold RFIs (never
  dropped), as for project-inactive people.
- The admin portal "People tab ... exactly as admin-portal §2.6 / Task 9 specify" bullet is
  **superseded** by Task 8b (firm People tab); `GET /api/admin/members` and `PeopleAcrossProjects.jsx`
  are not built.
- At revision time `backend/app_admin.py:430` is the `pms` read and `Store.internal_stamp` exists in
  `backend/pg_store.py:1416` (so the stamp fallback is not expected; Step 0 still checks).
- The Staff "You" chip is matched through the signed-in user's firm person (object id, else email for
  a row without one) to their staff directory row, not by `member_user_key` (no such column now).

### Task 9b: "Engr" tally strip (per-person awaiting / overdue + one Choice column's counts; replaces the log's header tally)

> **Revision 2:** binding over this task where they differ: R2.9 (U13 chip names) (section "Revision 2" above).

Why: the INC 3 log's header is a per-initials tally (Total / Overdue per AG, AM, AZ, YH, CB, ... plus
"Blue cells ready for PM review"), which PMs read daily to balance work and every engineer reads for
their own load. Without a count by person and by review state the PM keeps the Excel header even
after assigning in the app. Consistency pass 2026-12-05: the response dashboard is built **before**
this plan and already owns the shared "ball with NYA" helpers (`backend/nya_ball.py`) and
`Store.conditions_since`; this plan imports them and wires the dashboard's `byEngineer` to the
directory.

**Files:**
- **Reuse** `backend/nya_ball.py` (created by the response dashboard, stage 6; the **only** definition
  of these rules; this plan adds only what is missing, e.g. `nya_answered_since`, and changes no
  existing semantics): `STAMP_TOLERANCE =
  timedelta(seconds=1)`; `observed_entry(stamp, first_seen_at, conditions_since) -> datetime | None`
  (None for no stamp, an insert stamp `<= first_seen_at + STAMP_TOLERANCE`, or a stamp before
  `conditions_since`; the dashboard spec's `entry_at`, verbatim); `with_nya_since(entry_at,
  received_at) -> datetime | None` (the later of the two, None-safe); `nya_answered_since(data,
  since, user_id) -> bool` (`inc3_log.first_response_at(data, since, user_id) is not None`; with
  `user_id` None -> False); `ball_state(data, *, received_at, became_candidate_at, first_seen_at,
  conditions_since, user_id) -> "awaiting" | "answered_waiting"` for a group-1 RFI (`awaiting` = no
  NYA response at/after `with_nya_since(observed_entry(...), received_at)`); `is_overdue(state,
  due_day, today) -> bool` (`state == "awaiting"` and `due_day < today`, Pacific; due today is not
  overdue; no due date -> False); `due_day(data) -> date | None` (ACC `dueDate` as a Pacific day, the
  dashboard's reading).
- Create `backend/people_tally.py` (pure): `counts(items, values, people, *, today) -> dict` and
  `choice_counts(items, values, column) -> dict` (below).
- Modify **[HOT, cross-plan] `backend/views.py`** (run after every other `views.py` task on
  `release/next2`: internal-columns Task 4 is merged before this plan's branch is cut; nothing else in
  this plan touches it): new public `ViewService.group_items(view: dict, user, group: str = "1") ->
  GroupItems | None`, `GroupItems = (items: list[TallyItem], built: str, warnings: list[str])`,
  `TallyItem = (rfi: StoredRfi, received_at: datetime | None)` (frozen dataclass, slots). It goes
  through `_group_result` with **the rows route's current arguments, re-grepped at Step 0** (post
  retire-legacy signature: no `highlight_shadow`, which retire C2 deleted; `[]` filters,
  `saved_query=False`, same `project` / `group` / `gen` as the rows route; converge r1) with the **same `fields` the UI's
  rows request for the view uses** (the view's enabled columns after `split_fields`, so the cache key
  is unchanged and an open table makes this a hit), takes the listed ids of the result (`placed`;
  included + needs review, never rejected, as the table's group) and returns the `StoredRfi` of each
  from the `ROW_SNAPSHOTS` entry the result was built from (`self._rows(token)`, no new read) with
  `received_at` = `ViewService.shown_received(rfi.data, extra, spec)` (the "Received by NYA" the
  column shows; `extra` / `spec` from the same context `_build_group` used; grep `_received(` for the
  call site at build time). `built` = `hit | incremental | full` (the existing timing log's word).
  `None` while the group answer is "Preparing" (a build in flight past `GROUP_BUILD_WAIT_SECONDS`):
  the route answers 202 `{preparing: true}` and the strip retries with the rows (never counts from
  another row set). The tally reads `rfi.data["responses"]`, `rfi.data["dueDate"]`,
  `rfi.became_candidate_at`, `rfi.first_seen_at` from the `StoredRfi` (all on it today: `store.py`
  `StoredRfi`), never the group's built rows (which carry only the requested fields, so `responses`
  may be absent).
- **Reuse** `Store.conditions_since(project_id) -> datetime | None` (built by response-dashboard Task
  3b; consistency pass 2026-12-05: no hot store step for it here; definition for reference: `at` of the latest `audit_log` row `action = 'conditions_mode_set'` with
  `detail->>'after' = 'conditions'` and `detail->>'before' <> 'conditions'`, None when none; read-only;
  in the fake's `_GENERATION_NEUTRAL`).
- Modify `backend/app_admin.py` (or wherever admin Task 4b builds `GET /api/admin/responses`, grep
  `pms` at Step 0; converge r1): switch the Projects-overview `pms` read from `list_members(pid)` (role
  `pm`, stage 6) to `list_directory(pid)` filtered to `status == "active"` and role `pm`; test
  `test_admin_responses_pms_skip_inactive_pm` (two PMs, one marked inactive -> only the active one's
  name). Also at Step 0 grep every `list_members(` consumer present on the branch (stages 1-6
  included) and filter on `projectStatus == "active"` wherever "current members" is meant (list each
  call site and the decision in the commit message).
- Modify `backend/dashboard.py` / `backend/dashboard_metrics.py` (consistency pass): wire `byEngineer` to the
  project-scope Person column (`people_map`, `directory_labels`, `people_tally.counts`), replacing the
  `no_person_column`-only path the dashboard shipped with; test `test_engineer_counts_match_people_tally`
  (same RFIs, same per-person totals) in `tests/test_dashboard.py`.
- **Dashboard cache key for Person values (converge r3; handed here by response-dashboard
  converge r2, its lines "people-directory Task 9b adds `*extra_key`" and "`Store.internal_values_stamp`
  moved to people-directory Task 9b"):** `internal_values` and the directory tables are not
  `view_generation` inputs, so without this the `DASHBOARD_FACTS` entry (key gen + catalog source + PT
  date) keeps old per-engineer counts after a PM assigns or changes a team until something else moves
  the generation (a quiet sync does not; no sync 20:00-06:00 PT). Wire
  `DashboardService.summary(..., extra_key=(person_column_id, stamp))` into the `DASHBOARD_FACTS` key
  (`()` without a Person column), the engineer map read inside that keyed build. **Stamp source,
  decided at Step 0:** reuse phase 1's `Store.internal_stamp(project_id)` (internal-columns Task 2:
  count + sum(xmin) over `internal_values` and `internal_columns`, tombstones included,
  commit-order independent, already read-only and generation-neutral) when `grep -n "def
  internal_stamp" backend/store.py backend/pg_store.py tests/fakes.py` finds it in all three: no new
  store method (coarser than per column: any NYA value edit rebuilds the facts list, every memo row
  still a hit, so cheap). **Fallback only if absent** (record which in the commit message): [HOT]
  `Store.internal_values_stamp(project_id, column_id) -> str` in `store.py` / `pg_store.py` /
  `tests/fakes.py` (`count(*)`, `sum(xmin::text::bigint)` over the column's `internal_values` rows,
  tombstones included; not `max(updated_at)`, which phase 1 dropped because it misses out-of-order
  commits), in the fake's `_GENERATION_NEUTRAL`. Directory labels / active status stay resolved per
  request (never cached), so a mark-inactive needs no key part.
- Admin portal People tab (consistency pass): `GET /api/admin/members` + `PeopleAcrossProjects.jsx` and
  their tests, exactly as admin-portal §2.6 / Task 9 specify, as the last step of this plan's
  frontend work (Task 8 or a Task 8b).
- Modify `backend/app_internal.py` (route), `frontend/src/pages/MainPage.jsx` (strip above the
  table), `frontend/src/lib/api.js` (`columnTally(viewId, {person, status})`),
  `frontend/src/components/RFITable.jsx` (external filter by RFI id set).
- Create `frontend/src/components/internal/PersonTally.jsx`.
- Test `tests/test_nya_ball.py`, `tests/test_people_tally.py`, `tests/test_views_group_items.py`,
  `tests/test_app_internal.py`, `tests/test_store_contract.py`,
  `frontend/src/components/__tests__/personTally.render.test.jsx`. No migration.
**Invoke impeccable + taste skills before writing JSX.**

**Rules:**
- **Who sees it (round 3, Q11 default changed):** everyone with `view` on the project, as in the
  Excel log where every engineer reads the header tally (their own Total / Overdue included). The
  user can narrow it (Q11); a narrower answer still shows Staff their **own** chip ("You: 12 · 3
  overdue", matched by `member_user_key`) and the Unassigned chip.
- **Columns:** the strip has up to two parts, each with its own column pick remembered per view in
  localStorage (column id only): **Person** (a non-archived Person column; several -> a small select)
  and **Status** (one non-archived **Choice** column listable on the view, project or view scope, e.g.
  the preset's "NYA status"; several -> a small select; default the first Choice column whose folded
  name is "nya status", else none picked with a "Count a status column" select; nothing else
  hard-coded). Each part shows only when its column exists, so the Status part works without any
  Person column.
- **Rows counted:** the view's **"With NYA now"** group (group 1, `group_items`, the same listed
  RFIs the table shows for that group; a cache hit when the table is open).
- **Per RFI state (`nya_ball.ball_state`, round 3):** `awaiting` = NYA has no response at/after
  `with_nya_since(observed_entry(became_candidate_at, first_seen_at, conditions_since),
  received_at)`; else `answered_waiting` ("answered, waiting on others": NYA answered this round,
  still open in ACC). An RFI sent back to NYA (re-entry stamp after NYA's round-1 answer) is
  `awaiting` again, so it can be overdue. This is exactly the response dashboard's `ball_with_nya`
  (same module); `conditions_since` = one `Store.conditions_since(pid)` read per request. Responses
  match the connected account (`identity.user_id`) as the "Responded by NYA" column; no `user_id`
  -> every RFI `awaiting` and the strip says "No ACC account connected: answers can't be matched,
  so every RFI counts as waiting." (loud, never silent).
- **Person part (`people_tally.counts`):** per person in the Person column: `awaiting` (RFIs whose
  team lists them and whose state is `awaiting`; a team of two counts for both; the footer says so),
  `overdue` (`nya_ball.is_overdue`), `answeredWaiting` (state `answered_waiting`, shown apart, never
  in the workload number, as the dashboard), plus `lead` (how many of the awaiting ones they lead).
  One **Unassigned** entry (no Person value) with the same counts. An id the directory does not know,
  or a value that is not an id list -> "Unknown person" entry (never the id), WARNING. People sorted
  by `awaiting` desc, then label; inactive / former people listed with the marker (never dropped
  while they hold RFIs).
- **Status part (`people_tally.choice_counts`):** per option of the Choice column, in the column's
  option order: count of group-1 RFIs holding it (retired options keep their label and show while
  they hold RFIs, marked "(retired)"); a value that matches no option -> "Unknown option" count
  (WARNING, never the id); RFIs with no value -> "No status" count. Example line: "NYA status: Ready
  for PM review 4 · DPOR reviewed, needs follow-up 2 · No status 31". Option labels are data, nothing
  hard-coded; never an option id in the payload.
- **Route** `GET /views/{v}/column-tally?person=<id>&status=<id>` (`view`; retire-legacy C2 is
  merged, every project is in conditions mode, so no mode check and no 409; each given column must be non-archived, listable on this view and of the
  right type (Person / Choice), else 400 `not_person_column` / `not_choice_column`; at least one
  given, else 400): `{person?: {column: {name}, people: [{personId, label, initials, status,
  awaiting, overdue, answeredWaiting, lead, rfiIds, overdueIds}], unassigned: {...}, unknown?:
  {...}}, status?: {column: {name}, options: [{label, retired, count, rfiIds}], noValue: {count,
  rfiIds}, unknown?: {count, rfiIds}}, groupTotal, today, warnings, internalPeople}` (`rfiIds` /
  `overdueIds` only feed the table filter, never shown; `personId` only as the `internalPeople`
  key). Values read with **one** `get_internal_values` call for the given columns and the group's
  ids (the overlay's query; `rfi_ids` passed when <= 500, else whole columns). `groupTotal` (converge
  r3) = the number of distinct RFIs in `group_items` (group 1's `items` + `review` lists of the rows
  response, i.e. its bucket counts included + needs review), **not** the group badge count
  (`counts_by_group`, one project-wide `GROUP BY d.view_group`, `pg_store.py` `view_group_counts`,
  which ignores the view's increment placement and counts rejected RFIs); labels through
  `people_map`. Not cached (cheap: one query over <= a few thousand ids); not a view input; no
  prewarm (`_NO_PREWARM` gains `views/[^/]+/column-tally`, append-only).
- **Strip UI:** one line of compact chips "AG 12 · 3 overdue", "AZ 9", ..., "Unassigned 7 · 2
  overdue", then a quiet "+ 5 answered, waiting on others" (sum, click filters to them); a second line
  for the Status part ("NYA status: Ready for PM review 4 · ..."). Overdue in text (never colour
  alone). Clicking a chip's number filters the table to those RFIs (AG Grid external filter by RFI
  id set, a visible "Filtered: AG (12) ×" pill clears it); "overdue" filters to the overdue subset;
  a status count filters the same way ("Filtered: Ready for PM review (4) ×"). The strip refreshes
  with the rows (same generation) and after an internal value is saved in the view.

- [ ] **Step 1: Failing tests:** `tests/test_nya_ball.py`: only tests for what this plan adds
  (e.g. `test_nya_answered_since_none_user_false`, `test_nya_answered_since_at_or_after` if
  `nya_answered_since` is missing at Step 0); the entry / overdue / ball-state tests are the
  dashboard's and stay unchanged (converge r1); `tests/test_people_tally.py`:
  `test_tally_counts_each_team_member`, `test_tally_lead_counted`, `test_tally_unassigned`,
  `test_tally_answered_waiting_apart` (not in `awaiting`), `test_tally_inactive_person_kept_with_marker`,
  `test_tally_company_label_chip` (converge r4.2: a team holding company "SCHUFF" counts under the
  label "SCHUFF", never "S"),
  `test_tally_unknown_id_no_id_shown`, `test_choice_counts_option_order_retired_unknown_novalue`,
  `test_choice_counts_no_option_id`; `tests/test_views_group_items.py`:
  `test_group_items_hit_after_rows_request` (rows request then `group_items` -> `built == "hit"`,
  same ids as the group's placed rows, no rejected ids),
  `test_group_items_returns_snapshot_rfi_with_responses` (requested fields omit `responses`; the
  item's `rfi.data` still has them), `test_group_items_received_matches_column` (`received_at` ==
  the row's `receivedByNyaAt`), `test_group_items_cache_key_unchanged` (key equals the rows
  request's) (no `conditions_since` contract test here: the dashboard's
  `test_conditions_since_latest_switch_to_conditions` covers it);
  app `test_column_tally_route_permissions` (Staff with `view` 200),
  `test_column_tally_wrong_type_400`,
  `test_column_tally_preparing_202`, `test_column_tally_no_ids_outside_rfiIds_and_people_keys`,
  `test_column_tally_counts_match_group` (converge r3, fixture with an INC view placing a subset of
  group 1 and one rejected RFI: `groupTotal` == the number of distinct ids in the rows response's
  group-1 `items` + `review` lists (and != the group badge count in that fixture, so the test proves
  the right number); every RFI of `groupTotal` is Unassigned or in at least one person's `rfiIds`;
  the union of every person's `rfiIds` plus `unassigned.rfiIds` (plus `unknown.rfiIds`) equals the
  `group_items` ids; a team of two lists the RFI under both people; status counts (incl. No status
  and Unknown option) sum to `groupTotal`), `test_column_tally_status_without_person_column`;
  store (contract, both stores; converge r3) `test_internal_stamp_moves_on_person_set_and_clear`
  (set a Person value, change its team, clear it: the stamp read by the dashboard key — phase 1's
  `internal_stamp`, or the fallback `internal_values_stamp` named
  `test_internal_values_stamp_moves_on_set_and_clear` — differs after each write and
  `view_generation(pid)` is unchanged); dashboard `tests/test_dashboard.py`
  `test_engineer_breakdown_and_stamp_key` (summary once, assign a person to an open RFI, summary
  again with the generation unchanged -> `byEngineer` shows the new assignment; a second call with
  nothing changed is a facts hit);
  vitest: chips render sorted, a click filters the table and the pill clears it, Staff see the strip,
  the Status line renders without a Person column, the "answered, waiting on others" sum is apart.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement** (converge r3: one [HOT] store step first, run
  after Task 5b's store part and before any other hot-file work: the stamp contract test, plus the
  `internal_values_stamp` method in both stores and `_GENERATION_NEUTRAL` only under the Step 0
  fallback; then `nya_ball.py` additions only (`nya_answered_since` if missing), `views.py`,
  `people_tally.py`, route, dashboard `extra_key` + engineer map, admin `pms` switch, frontend).
- [ ] **Step 4: Run** fast suite green; `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_store_contract.py
  tests/test_views_group_items.py tests/test_app_internal.py -rs` (no skipped `db` test);
  `npx vitest run && npm run lint && npm run build`.
- [ ] **Step 5: Commit** `feat(people): Engr tally and status counts strip`.

**As built (2026-12-06; binding for Tasks 9c, 10):**
- Step 0: `nya_answered_since` was missing (added to `nya_ball.py`, tests in `test_nya_ball.py`);
  `Store.internal_stamp` exists in all three stores, so the dashboard key uses it (no
  `internal_values_stamp`, no store method; contract test
  `test_internal_stamp_moves_on_person_set_and_clear`).
- `ViewService.group_items(view, user, group="with_nya") -> GroupItems | None`
  (`GroupItems(items, built, warnings, ball)`): the group through `_group_result` with the rows
  route's arguments (no terms, `saved_query=True`, the view's enabled columns as `fields`; the
  cache key now comes from `_group_cache_key`, shared with `_group_result`, unchanged); items
  are the `StoredRfi`s of `_group_rows` (the row snapshot) for the placed included + review ids,
  `received_at` from one `get_rfi_derived` read and `shown_received`; `ball` =
  `people_tally.Ball(user_id, conditions_since, earlier_accounts)` from the build context (+ one
  `nya_seen_accounts` read, so the strip counts answers through earlier accounts as the
  dashboard does). None ("Preparing") while another build of the key runs past
  `GROUP_BUILD_WAIT_SECONDS`. RFI views only (`ValueError("rfi_only")`, route 400
  `not_rfi_view`).
- `people_tally.counts(items, values, people, *, today, ball)` / `choice_counts(items, values,
  column)`; `TallyItem` / `Ball` dataclasses live there (not in `views.py`). Entries carry
  `rfiIds` (awaiting: the chip number), `overdueIds` and `answeredIds` (answered-waiting, apart);
  the person part adds `answeredWaiting: {count, rfiIds}` (distinct). So the "union" invariant of
  `test_column_tally_counts_match_group` is over `rfiIds` + `answeredIds`. `noValue` carries
  `label: "No status"`.
- Route answers also `built` (hit | incremental | full); 400 `column_required` when neither
  column is given; a column must be live, of the right type and `may_list` on the view (it need
  not be listed in the view's columns). Loud lines in `warnings`: no ACC account, Unknown person,
  Unknown option. `_NO_PREWARM` gains `views/[^/]+/column-tally`.
- Admin `pms`: `list_directory` active staff PMs (test in `test_dashboard_firm_headlines.py`).
  Other `list_members(` consumers kept as they are (they mean "every member row", not "current
  members"): `app.py` GET /members (the member list shows project status), `app_highlights`
  `_Authors` (names of past authors), `app_people.member_is_caller`, `people_cli.deleted_members`,
  `projects_cli.backfill_member_names`.
- Dashboard: `DashboardService.person_columns()` / `engineers(column)`; `summary(...,
  person_column=None)`, key `(…, ctx_key, *extra_key, is_admin)`; engineers read inside the
  keyed build; labels per request through `people_map`; `_person` words statuses with
  `people_directory.display_suffix` ("(inactive)", "(left NYA)"). Parity test
  `test_engineer_counts_match_people_tally` and `test_engineer_breakdown_and_stamp_key` are in
  `tests/test_dashboard_service.py` (where the stage-6 engineer test lives), not `test_dashboard.py`.
- Review fix round (2026-12-06, binding over the route text above): the answer carries **no
  person id and no `internalPeople`**: people entries carry response-local keys `p1`, `p2`, ...
  (their order), `unassigned` / `unknown`; status entries `s<n>` (the n-th option of the column),
  `none`, `unknown` (typed: an option labelled "No status" never meets the empty bucket). The
  strip follows a filtered person across answers by label + initials, ties every answer and
  filter to its scope (view id + both column picks: another scope's counts are never shown and
  its filter is dropped; a failed refresh clears the chips), drops a column the server refuses
  (400 `not_person_column` / `not_choice_column`) and asks once with the next pick, matches
  view-scope columns on view id + creation time (views now carry `createdAt`), and restarts its
  202 retry count on every fresh request. MainPage applies the filter to the table and the
  review lists and announces the shown count; the strip refreshes on a fresh (non-cached) rows
  answer or a saved value, 300 ms debounced. People order shared with the dashboard
  (`people_tally.sort_key`). The firm headlines build reads no Person column.
- Frontend: `components/internal/PersonTally.jsx` (chips are `aria-pressed` buttons with the
  full name in a hover / focus tooltip; "N overdue" is its own button filtering to the overdue
  subset; status counts are buttons; pill "Filtered: AZ (3)" with "Clear filter <name>"; a polite
  "N RFIs shown"; 202 retried every 2 s up to 6 times; Retry on failure; warnings shown), pure
  rules and words in `lib/personTally.js`, `api.columnTally`, `RFITable` prop `idFilter` (one
  external filter with "Back with NYA"). Shown on RFI views in "With NYA now" only; the filter is
  cleared on a view / group change and follows its entry when the counts refresh (every new
  `data`, i.e. rows answers and saved values). The Staff "You" chip is not built: with the Q11
  default everyone sees every chip.

**What can go wrong**
- *Counts differ from the table:* both read the same group result for the same generation;
  `test_column_tally_counts_match_group`. `groupTotal` is the listed (included + needs review)
  count, never the project-wide group badge (converge r3).
- *Dashboard per-engineer counts stale after an assignment (converge r3):* Person values are not a
  view input; the `DASHBOARD_FACTS` key carries `(person column id, stamp)`;
  `test_engineer_breakdown_and_stamp_key`.
- *Overdue differs from the dashboard:* one module (`nya_ball`, the dashboard's), imported here,
  plus the parity test `test_engineer_counts_match_people_tally` this plan adds.
- *Sent-back RFIs missing from overdue (round 3):* measured from `with_nya_since`, not the first
  receipt; the dashboard's `nya_ball` re-entry test (imported module) plus the parity test.
- *Known limits shared with the dashboard* (a re-assignment back to NYA that never leaves group 1 is
  not a new start; the stamp is the first sync that saw the entry): stated in the strip's info
  popover in the dashboard's words.
- *Large teams double-count:* intended and stated in the footer ("An RFI with two engineers counts
  for both").
- *`views.py` collision:* the only `views.py` change in this plan, made after internal-columns Task 4
  is on `release/next2`; a public accessor, no change to `_group_result`'s key or behaviour
  (`test_group_items_cache_key_unchanged`).

#### Revision deltas for Task 9c (binding over the Task 9c text below)

- **Who sees it (user decision 2026-12-06, overrides the `can_see_people` default below):** every
  per-engineer number on the dashboard (`byEngineer`, `personColumns`, `byInitials`, detail
  `initials` / `engineers`) goes to everyone with `view` on the project, Staff included, as the
  Engr tally strip (Q11). `app_dashboard.can_see_people(access)` = `allowed(access, "view")`; the
  firm headlines builder still passes `can_see_people=False` (no people numbers there). Privacy
  unchanged: names / initials with the directory status words only, never an email, UPN or id
  (`test_dashboard_staff_engineer_rows_carry_no_email_or_id`). The "Add a project-wide Person
  column" prompt still follows `manage_members` / `edit_settings`; other viewers see "No
  project-wide Person column yet."

- Engineer rows carry the directory status words incl. "(inactive)" for firm-inactive people; labels
  through `directory_labels` (Task 3). At revision time `DashboardService.summary` already takes
  `engineers=None, engineer_column=None, engineer_labels=None` (`backend/dashboard.py:182-183`) and
  `dashboard_metrics.py:419` already words an unknown person; Step 0 re-greps both.

### Task 9c: Dashboard per-engineer, as handed over by response-dashboard converge r2 (after Task 9b)

Why (converge r4.1): response-dashboard's binding "Stage-6 engineer scope" block (its plan lines
~102-117, repeated in its Spec "Open RFIs per engineer", Task 4 `summary`, Task 5 route, Tasks 6-7)
moves **all** of the per-engineer work to this plan and builds none of it. Task 9b covers only the
backend wiring (`people_map` / `directory_labels` / `people_tally.counts`), the `extra_key` stamp,
`test_engineer_breakdown_and_stamp_key` and the parity test; without this task the server computes
`byEngineer` but the page keeps stage 6's "will appear once the people directory is set up" line
even after a Person column exists (a dormant feature), and several Person columns cannot be picked.
The dashboard Spec's "Open RFIs per engineer" bullet is the target; this task builds it.

**Files** (names re-grepped at Step 0 on the rebased branch; response-dashboard Task 7 created
them): `backend/dashboard.py`, `backend/app_dashboard.py` (or wherever `GET /dashboard` lives, grep
`invalid_weeks`), `frontend/src/lib/dashboard.js` (`buildDashboardSheets`, words),
`frontend/src/pages/DashboardPage.jsx`, `frontend/src/components/dashboard/` (new
`EngineerTable.jsx`, or `AssigneeTable.jsx` extended if its shape fits; decide at Step 0, record in
the commit message), `frontend/src/lib/api.js` (the dashboard call gains `person`); tests
`tests/test_dashboard.py`, `tests/test_app_dashboard.py`, `frontend/src/lib/__tests__/dashboard.test.js`,
`frontend/src/pages/__tests__/DashboardPage.test.jsx`. No migration, no hot store file (phase 1's
`Store.internal_column_values` already exists; Task 9b's stamp step is the only store work).
**Invoke impeccable + taste skills before writing JSX.**

**Backend:**
- `DashboardService.summary(..., person_column: str | None = None)`. Person-column lookup = the
  project's non-archived **project-scope Person** columns (`list_internal_columns`, never by a
  hard-coded name) ordered by position; `person_column` None -> the first; a given id that is not
  one of them -> `ValueError("invalid_person_column")` (checked after `invalid_weeks`). None exist
  -> `byEngineer = {"column": null, "reason": "no_person_column"}` as stage 6, plus `personColumns:
  []`.
- The payload gains `personColumns: [{id, name}]` (only when `can_see_people`, as `byEngineer`;
  since 2026-12-06 `can_see_people` holds for everyone with `view`).
- Engineers map: one `Store.internal_column_values(pid, column_id)` read **inside** the
  `DASHBOARD_FACTS`-keyed build (Task 9b's `extra_key = (person_column_id, stamp)`), each value
  parsed as the people-directory ordered id list (`people_directory` parser; a value that is not an
  id list -> "Unknown person", WARNING); passed to `summarize`'s existing pure `engineers` /
  `engineer_column` parameters; labels per request through `directory_labels` (Task 9b).
- Route: `GET /dashboard?...&person=<column id>` -> `summary(person_column=...)`; 400
  `{error: "invalid_person_column"}` for an unknown, archived, view-scope or non-Person column.

**Frontend (dashboard page):**
- "Open RFIs per engineer" table (everyone with `view` since 2026-12-06, as the payload): one row per person
  (label, initials, "(inactive)" / "(former)" marker in text, awaiting NYA, overdue, due soon,
  oldest age, lead), "No engineer assigned" row, a total row counting each RFI once; footer "An RFI
  with two engineers counts for both". Words in `lib/dashboard.js`.
- Picker: a small select "Person column" only when `personColumns.length > 1`, written to the URL
  as `person=<id>` through `readDashboardParams` / `writeDashboardParams` (default left out); a 400
  `invalid_person_column` (column archived meanwhile) -> drop the param and show the notice "That
  Person column is no longer available; showing <first>", never a blank page.
- No Person column: PM/Admin (`manage_members` / `edit_settings`) see "Add a project-wide Person
  column to see open RFIs per engineer" with a link to the "New NYA column" dialog (Task 9: Person
  type, project scope); Principals see "No project-wide Person column yet." **Stage 6's neutral
  line "Open RFIs per engineer will appear once the people directory is set up." is removed.**
- Export: `buildDashboardSheets` adds an "Open RFIs per engineer" sheet (same rows as the table,
  names not ids; absent without a Person column, the sheet list says why in the header note).

- [ ] **Step 0:** re-grep the dashboard file names, `summarize`'s engineer parameters and
  `readDashboardParams`; confirm Task 9b's `extra_key` is in place.
- [ ] **Step 1: Failing tests:** `tests/test_dashboard.py`
  `test_engineer_breakdown_without_person_column` (the view-scope part handed over: a **view-scope**
  Person column does not count -> `no_person_column`; stage 6 keeps the plain assertion),
  `test_engineer_breakdown_picks_person_column` (two project-scope Person columns: default the
  first by position, `person_column=<second>` uses the second, `personColumns` lists both in
  order), `test_engineer_breakdown_unknown_value_no_id`; `tests/test_app_dashboard.py`
  `test_dashboard_invalid_person_column_400` (unknown id, archived Person, view-scope Person, a
  Text column -> 400 each), `test_dashboard_person_columns_hidden_without_can_see_people` (2026-12-06: replaced by
  `test_dashboard_person_columns_shown_to_staff`); vitest
  `dashboard.test.js`: `engineer sheet rows match the table`, `no engineer sheet without person
  column`, `person param round-trips in the URL`; `DashboardPage.test.jsx`: `engineer table renders
  sorted with total row`, `picker shown only with several person columns`, `invalid person column
  falls back with notice`, `add person column prompt for PM only`, `stage 6 placeholder line gone`.
- [ ] **Step 2: Run** -> FAIL. **Step 3: Implement** (backend, then frontend).
- [ ] **Step 4: Run** fast suite green; `npx vitest run && npm run lint && npm run build`.
- [ ] **Step 5: Commit** `feat(dashboard): open RFIs per engineer`.

**As built (2026-12-06; binding for Task 10):**
- `GET /dashboard?person=` -> `summary(person_column=)`; 400 `invalid_person_column` for an
  unknown, archived, non-Person or view-scope column (a view-scope Person column cannot be created;
  the service test fakes one).
- Frontend: new `components/dashboard/EngineerTable.jsx` (not `AssigneeTable`: other columns:
  due soon, lead; "No engineer assigned" row; total row; footnote; "Person column" select when
  `personColumns.length > 1`). `readDashboardParams` / `writeDashboardParams` /
  `clearDashboardParams` carry `person`; `dashboardUrl(view, weeks, detail, person)`. A 400
  `invalid_person_column` drops the param and shows "That Person column is no longer available;
  showing <first>." No Person column: `edit_settings` users get "Add a project-wide Person column
  to see open RFIs per engineer." with "New Person column…" opening `InternalColumnDialog` on the
  dashboard (new prop `initialType="person"`; created without `addTo`, then the dashboard
  reloads); `manage_members` without settings rights see the sentence without the button;
  everyone else "No project-wide Person column yet." Export: "Open RFIs per engineer" sheet
  (`engineerRows`), else a Summary note saying why it is absent.

### Task 10: Docs, release checks, user / IT steps

> **Revision 2:** binding over this task where they differ: R2.2 (gate), R2.4 (observability runbook), R2.7 (local-db scrub), R2.8 (section "Revision 2" above).

**Files:** `CLAUDE.md` (Architecture: `people_directory.py`, `entra_people.py`, `entra_directory.py`,
`firm_refresh.py`, `app_people.py`, `people_cli.py`; Environment Variables: `FIRM_DIRECTORY_SOURCE`,
`FIRM_DIRECTORY_REFRESH_HOUR`, `FIRM_EMAIL_DOMAINS`; CLIs; Key Concepts "People": the NYA list (Entra
import, review, firm statuses, refresh only flags), per-project assignment, outside people / companies,
initials (firm-wide + per project, reserved forever), project / firm / left statuses, Person columns,
"`people` = ACC names, `firm_people` / `directory_people` = NYA people"), `docs/runbooks/firm-directory.md`
(new: the IT permission step with the exact PowerShell, how to verify, how to revoke, the CSV path,
how to un-mark a left Admin with `psql` if no other Admin exists), `docs/runbooks/local-db.md`
(`firm_people` copied to the local database), `docs/TODO.md` (Goal 1 items "Internal assignee" and
"People active/inactive"; the Monday IT item), the spec's status line, a short release note.

- [ ] **Step 1:** Update docs.
- [ ] **Step 2:** Full Postgres suite in the background (`cadocmgr_test_people`, full prefix, no `-n`)
  while one Codex + one Claude whole-branch review run in parallel; one fix round (a second only for
  blocker / major).
- [ ] **Step 3: Browser check locally** (`poetry run python -m backend.main` + `npm run dev`, dev auth,
  local database): NYA people tab: import the fixture CSV (preview, then import), review: select
  suggested, leave out, keep the rest; mark one person "Inactive at NYA" and one "Left NYA" (projects
  listed in the confirm); Refresh now with `FIRM_DIRECTORY_SOURCE=graph` and no credential -> the
  `graph_no_credential` banner (and, only if Task 0 Step 7 showed your Azure CLI sign-in can read users,
  one real local refresh against `cadocmgr_dev` with your OK); project setup: add NYA staff from the
  picker (a kept person, a new person with the confirmation sentence, an initials clash -> project-only
  initials), add an outside person and a company ("SCHUFF"), mark a member inactive and sign in as them
  (dev auth override) -> 404; create the "Engr" Person column, assign a two-person team (keyboard and
  mouse, make lead), export (Excel and INC 3 log), the Engr tally strip, the Text -> Person convert of
  two view-scope "Engr" columns, the response dashboard's per-engineer table; with the API stopped
  mid-check (or `/people` blocked) the setup page still lists members with the "being updated" note.
- [ ] **Step 4:** Commit `docs(people): CLAUDE.md, runbooks, TODO`; merge `feat/people-directory` into
  `release/next2` (no deploy). Stop and report.
- [ ] **Step 5 (you / IT, before or after the deploy; the build never waits for it):** grant the API's
  managed identity read access to the NYA user list (runbook `docs/runbooks/firm-directory.md`):
  1. An Entra **Privileged Role Administrator** (or Global Administrator) runs, in PowerShell 7 with the
     Microsoft Graph PowerShell module:
     ```powershell
     Connect-MgGraph -Scopes "Application.Read.All","AppRoleAssignment.ReadWrite.All"
     $mi    = Get-MgServicePrincipal -Filter "displayName eq 'nya-cadocmgr-api' and servicePrincipalType eq 'ManagedIdentity'"
     $graph = Get-MgServicePrincipal -Filter "appId eq '00000003-0000-0000-c000-000000000000'"
     $role  = $graph.AppRoles | Where-Object { $_.Value -eq 'User.Read.All' -and $_.AllowedMemberTypes -contains 'Application' }
     New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $mi.Id -PrincipalId $mi.Id -ResourceId $graph.Id -AppRoleId $role.Id
     Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $mi.Id   # verify: one row, Microsoft Graph, User.Read.All
     ```
     (If the filter finds no identity: the App Service's system-assigned identity must be on; its object
     id is on the App Service's Identity page. Azure caches managed-identity tokens for up to about 24
     hours, so a new grant can take up to a day to work and a restart does not speed it up; the app
     retries hourly; `people_cli graph-check` shows whether the token carries the role yet, R2.8.)
  2. With your OK, set the App Service setting `FIRM_DIRECTORY_SOURCE=graph` (and optionally
     `FIRM_EMAIL_DOMAINS`), which restarts the API.
  3. Revoke any time: `Remove-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $mi.Id
     -AppRoleAssignmentId <id from the verify line>`, then `FIRM_DIRECTORY_SOURCE=off`; the stored list
     stays and keeps working.
- [ ] **Step 6 (you, after the deploy):** NYA people tab: "Refresh now" (or upload the users CSV if
  Step 5 is pending) -> **prune once** (review everyone; "Select suggested" helps) -> check "Initials
  needed" and "Possible duplicates". Then UCSF: `people_cli reserve-from-audit --project ucsf` (dry
  run; supply "initials unknown" members in `backups/people-ucsf.json`), `people_cli import` dry run,
  then `--confirm`; then, if a Text "Engr" column was used meanwhile, run "Convert to Person column"
  (Task 5b).
- [ ] **Step 7 (you):** PR to `main` and merge (= Azure deploy) only with your OK, in build order.

---

## UI/UX pass (wording and flows; binding for Tasks 8, 8b, 9)

| Place | Today | New |
|---|---|---|
| Admin portal tab | - | "People" (Admins): header "NYA people", source line "From Microsoft Entra · refreshed today 5:02 AM · Refresh now" |
| First import | - | "Import the NYA list from Microsoft Entra" (graph on) or "Upload users file" (CSV); then the To review filter |
| Review (prune once) | - | filters "To review · NYA staff · Left NYA · Not NYA staff · All"; reasons "No first or last name", "Account disabled", "Email outside <domain>"; bulk "Keep in the NYA list" / "Not NYA staff 9" (eligible rows only); "Select suggested (9)"; chip "Check: same person?" with "Same person" / "New person"; nothing automatic |
| New hire later | - | review banner "3 people are new in the NYA list. Review them so PMs can add them to projects."; PMs can still add them (group "New in the NYA list (not reviewed yet)", "Adding them confirms they're NYA staff") |
| Entra flags | - | "Account disabled", "Not in Entra any more" chips; never a status change by themselves |
| Firm statuses | - | "Active", "Inactive at NYA", "Left NYA"; confirm for Left lists the projects: "They can't sign in to any project. History keeps their name." |
| Graph not available | - | "The app can't read Microsoft Entra yet. IT needs to grant it the User.Read.All permission; if they granted it recently, it can take up to a day to work. Until then, upload the users file." |
| Member row action | trash icon "Remove <name>" | menu "Mark inactive on this project" |
| Sign-in badge | green "Active" / grey "Invited" | none / "Invited" (avoid two meanings of "active") |
| Project status words | - | "Inactive on this project", "Inactive at NYA", "Left NYA" (lists, managers); "(inactive)" / "(left NYA)" (cells, picker); viewers without `manage_members` see "(inactive)" for both inactive kinds |
| Add button (setup) | "Add person" (email) | "Add people" -> NYA staff (search the NYA list) / Outside person / Company or group |
| Initials clash on add | - | "ES is used on this project by Eric Snow (outside). Give Eleanor project-only initials:" |
| Not in the list | - | "Not in the list? Ask an Admin to add them to the NYA list." |
| Picker switch | - | "Show inactive / former" (PM/Admin only); group "Inactive & former - assigning is recorded" |
| Picker (team) | - | chips in order, first shows "Lead", inline "Make lead" / remove buttons per chip, Backspace removes last, Done / Ctrl+Enter saves, Tab moves through the picker, Escape cancels, hint "Enter adds or removes · Tab reaches the team and buttons · Ctrl+Enter saves · Esc cancels", "Clear team" |
| Table cell | - | initials chips in order + lead's name when wide, "+2" overflow; the full team in sr-only text; inactive / left muted (`text-slate-600` or darker) with "(inactive)" / "(left NYA)" |
| Export cell | - | "Eleanor Siow (ES); Ana Zhou (AZ)"; company "HDR" |
| Text column menu (Task 5b) | - | "Convert to Person column…" (unchanged; unmatched parts also offer "Find in the NYA list…") |
| INC 3 log export | Engr from the response tag | unchanged from the earlier pass (team initials, disagreements named, old text after a convert) |
| Engr tally strip | log header tally in Excel | unchanged ("AG 12 · 3 overdue", ..., "Unassigned 7") |
| Setup page, old API | - | "People is being updated. Reload in a minute to add people from the NYA list." |
| Errors | - | "ES is already used by Eric Snow (inactive). Initials stay with one person for good." / "Jane Doe was marked inactive. Pick someone else, or ask a PM." / "You can't mark yourself inactive." / "Someone changed these people meanwhile; check and try again." / "Eleanor is on 2 projects (UCSF, ...). Mark her inactive there instead of leaving her out." |

Principles: sentence case; no ids (no Entra object id, firm id, directory id); reversible actions say
how to undo; no "Remove" / "Delete" for people (nothing is deleted); "Leave out" (reversible) for the
prune; status never by colour alone; combobox and listbox keyboard contracts (APG); bulk actions
announced politely; every loading state says what it waits for ("Reading Microsoft Entra…",
"Checking the file…"); every empty state says what to do next.

## Rollout and rollback

**Rollout (each step reversible, the app keeps working at every step):**
1. Build on `feat/people-directory`, merge into `release/next2` (no deploy). Local rehearsal on
   `cadocmgr_dev` (refreshed copy of live) with the CSV path; Graph only if Task 0 Step 7 allowed it.
   Gate (R2.2): the branch's backend starts on the freshly refreshed copy, `schema_migrations` holds
   25, and the three backfill gap counts are recorded.
2. Deploy (user's OK, PR to `main`) with `FIRM_DIRECTORY_SOURCE=off` (default): migration 25 builds the
   NYA list from today's members (all "kept", linked by object id where they signed in), reserves every
   member's initials, and the setup page works exactly as before plus outside people / companies; the
   Admin can already upload the CSV.
3. IT grants `User.Read.All` to the managed identity (Task 10 Step 5); the user sets
   `FIRM_DIRECTORY_SOURCE=graph`; an Admin clicks "Refresh now" (a `graph_forbidden` banner for up to
   a day after the grant is expected: token cache, R2.8; `people_cli graph-check` tells); existing
   members link by object id / UPN; everyone else arrives "To review".
4. The Admin prunes once. From then on the daily refresh (05:00 PT) only adds "To review" people and
   flags disabled / missing accounts.
5. UCSF people work (Task 10 Step 6), then Person columns.

**Rollback:**
- *Turn off Entra reading:* `FIRM_DIRECTORY_SOURCE=off` (no code change; the immediate kill switch,
  since a revoked app role can stay in the cached token for up to a day), optionally revoke the app
  role; the stored list stays and works.
- *Roll back the app version:* migration 25 is expand-only, the tables stay; old code ignores them.
  Known effects until re-deploy (release note): old `remove_member` deletes `project_members` rows again
  (directory rows and reservations stay, shown as "no name on file" after re-deploy); old
  `member_role` ignores project / firm statuses, so inactive and left people regain project access
  (sign-in through Entra still fails for disabled accounts); members added by old code get no firm link
  (healed on the next read after re-deploy).
- *Bad import / prune:* nothing is deleted; "Bring back to review", status "Back at NYA", and the audit
  log (Activity log tab, firm only) shows every change with who and when.
- *Data repair:* only through the app or the CLI; read-write `psql` on live only for the documented
  "un-mark a left Admin" case, with the user's OK.

## Open questions for the user

New with revision 1 (defaults used meanwhile; none blocks the build):

- **Q13 (Graph access)** Let the API's managed identity read the user list with the application
  permission `User.Read.All` (IT grants it once; daily refresh, no secret)? Alternative: an Admin
  refreshes by hand with their own sign-in (also needs admin consent, no daily refresh), or CSV uploads
  only. **Default:** managed identity + `User.Read.All`; CSV until IT grants it.
- **Q14 (who prunes / reviews)** Only Admins (`FIRM_ADMINS`) review the NYA list and set firm statuses?
  **Default:** yes.
- **Q15 (new hires)** May a PM add a not-yet-reviewed person to a project (which marks them reviewed and
  is audited), or must an Admin review them first? **Default:** PMs may (no Admin bottleneck); left-out
  people are never offered.
- **Q16 (disabled in Entra)** When an account is disabled or removed in Entra, only flag it (an Admin
  then marks "Left NYA"), or mark "Left NYA" automatically? **Default:** flag only (a disabled account
  can be temporary, e.g. leave; the app list is the master).
- **Q17 (initials)** One NYA-wide set of initials per person (the same "ES" on every project), unique
  across the firm and reserved forever, with project-only initials only when a project already uses
  them for someone else? Alternative: initials per project only (the earlier plan). **Default:**
  NYA-wide.
- **Q18 (inactive at NYA)** Does "Inactive at NYA" (e.g. on leave) also stop project sign-in like
  "Inactive on this project"? **Default:** yes (project roles off everywhere; env Admin / Principal keep
  their firm role); "Left NYA" stops all sign-in.
- **Q19 (refresh)** Full list once a day at 05:00 Pacific plus "Refresh now" (one or two Graph calls)?
  Delta query only if the tenant grows past ~5,000 users. **Default:** yes.
- **Q20 (which accounts)** Import every Entra member account (guests never) and let the prune remove
  rooms / shared mailboxes / service accounts, with an optional NYA email domain list used only for
  suggestions? **Default:** yes; set `FIRM_EMAIL_DOMAINS` if you want the domain hint.
- **Q21 (Principals)** May firm Principals see the NYA people tab read-only? **Default:** no (job
  titles, statuses; Admins only).
- **Q22 (stored Entra fields)** Store name, given name, surname, UPN, email, job title, department,
  account enabled, created date, and nothing else? **Default:** yes.
- **Q23 (duplicates)** Two firm rows for one human (signed in under two emails before): leave one out
  by hand (default), or build a merge later?
- **Q24 (non-NYA in the NYA list)** Contractors with NYA Entra accounts: in the NYA list (default,
  they're Entra members) or outside people per project?

Earlier questions (Q1-Q12; status after revision 1): Q1 unchanged (default: together). Q2 unchanged.
Q3 unchanged. **Q4 changed:** "left the company" is now the firm status "Left NYA", still blocking env
Admins / Principals (default yes) and still assignable only via "Show inactive / former", audited
(default yes); also see Q18. **Q5 changed:** anonymising a person must also set the name override, or
the next Entra refresh would show the Entra name again (default: anonymise via the override, keep
initials and history). Q6 unchanged (now covers firm initials too). Q7 unchanged (the Excel-log import
maps initials to directory people, staff resolved through the NYA list). Q8, Q9, Q10, Q11, Q12
unchanged. Their full text follows.

- **Q1** Ship "Mark inactive" (replacing Remove) early as a small fix, or with the whole directory +
  Person column release (default: together)?
- **Q2** Person columns are project-scope only (one owner per RFI). OK, or should INC views be able to
  carry their own Person column (e.g. "Reviewer" per increment)?
- **Q3** Excel export: "Eleanor Siow (ES)" in one cell, or initials only (the INC 3 log's "Engr" column
  holds initials)? Mark inactive/former people in exports or not (default: no marker)?
- **Q4** "Left the company" also blocks firm Admins/Principals listed in the env settings (default yes).
  And may PM/Admin still assign a **former** person via "Show inactive / former" (TODO says yes; the
  earlier note said "no assignment anywhere")? Default: yes, audited.
- **Q5** Never deleting people vs a privacy/erasure request: if someone asks to be forgotten, anonymise
  the name in place (keep initials and history) - acceptable as the future answer?
- **Q6** Initials reserved forever includes typos (a PM types "XQ" then fixes it: "XQ" stays reserved to
  that person). Acceptable, or allow an Admin to release a reservation never used in any value?
- **Q7** Excel-log import (spec phase 3) as its own plan right after this one, with a per-log cutover
  (import, then mark that Excel log read-only)? Until then, should phase 1's release note tell PMs
  to use NYA columns for **new** RFIs only and keep the Excel log for history? (Recommended default:
  yes to both; this plan provides `match_person_text` and the "unmatched initials -> no value,
  listed, Add as outside person" rule the import reuses.)
- **Q8** Text -> Person conversion writes inactive / former matches (they are historical
  assignments) with an `inactive_person_assigned` audit. OK, or should inactive matches be left
  unassigned and listed like unmatched ones? (Recommended default: write them, audited, shown with
  "(inactive)" in the preview.)
- **Q9 (round 2, blocker; decide before Task 5)** A Person value holds a **team**: an ordered list of
  people, first = lead (1,929 of the INC 3 log's 4,136 "Engr" cells name two or more: "AG, AZ",
  "AM, HDR", up to "CB, YH, HDR, SCHUFF"). Alternative: a fixed pair, "Engr" (lead, one person)
  plus "Also on it" (several). Recommended default, and what this plan is written for: the ordered
  list in one column (no schema change; the export writes "AG, AZ" as the log does; the tally
  counts each listed person).
- **Q10 (round 2)** The Excel log has one row per **round** (93 RFI numbers appear 2-4 times, e.g.
  RFI 1392.1 received 2025-09-30 with "CB, YH" and again 2025-11-25 with "CB, YH, HDR, SCHUFF").
  Recommended default (already the spec's internal-columns round-2 decision): NYA values (the Engr
  team included) belong to the RFI across every round; the current team is what the app shows and
  exports; earlier rounds' teams stay in the audit history; the INC 3 log export notes RFIs answered
  more than once. One export row per round is a logged follow-up. OK for the Engr team too?
- **Q11 (round 2, default changed round 3; answered 2026-12-06: everyone with `view`, the
  strip and the dashboard's per-engineer numbers alike)** Engr tally strip visible to everyone with `view`
  (**default**, as in the Excel log, where every engineer reads the header tally), or PM / Admin /
  Principal only? Even under the narrower answer, Staff see their own chip ("You: 12 · 3 overdue")
  and the Unassigned chip.
- **Q12 (round 3, decide before Task 5; consistency pass 2026-12-05: default now "phase 1 first")**
  Release cut: internal-columns phase 1 is built now and this plan after Monday, so the default
  meanwhile is **phase 1 ships before this plan** (Task 5b and internal-columns 8b's Text-"Engr" rule
  and Person help line are built). Alternative: hold phase 1 and ship it **together** with this plan
  (the earlier default; phase 1's success case "a PM adds ... Engr" needs the Person column), or phase
  1 alone first? Under "phase 1 first" (default): this plan's Task 5b (convert same-name Text
  columns to one Person column: hot store method, preview/convert protocol, view rewrites, dialog)
  and internal-columns 8b's Text-"Engr" override, disagreement rules and "A Person type is coming"
  help line are built; under "together" all of those are skipped. Same question as internal-columns
  open question 3 and the spec's "Release cut (call)".

## Cross-plan dependencies (for the other plan owners / orchestrator)

Revision 1 additions (binding over the earlier list below where they differ):
- **Submittals plan (`2026-12-06-submittals-view.md`):** migration 22, lock class 4; consumes the people
  directory unchanged and adds no people table (its line 26). It merged first (22, 23); this plan appends 25
  (Task 0). Both plans' hot tasks run one plan at a time. Its
  statement "the people-directory plan claims no new class" stays true.
- **Per-cell edit lock + live push plan (`2026-12-06-cell-lock-live-updates.md`, TODO answer 25):** its lock / presence table
  is migration 24 (after submittals' 22, 23); this plan adds none and appends 25 (Task 0 Step 2). Revision 2 (R2.7): its SSE stream's 60 s access re-check calls `member_access` and closes the stream on `left` or a lost role; it never re-checks through `member_role` / env roles alone.
- **Admin portal:** the People tab of admin §2.6 (`GET /api/admin/members`, `PeopleAcrossProjects.jsx`)
  is superseded by Task 8b's NYA people tab (`?page=admin&tab=people`, firm routes in
  `backend/app_people.py`); `admin_portal.py` gains the new audit words; `require_firm_viewer` builds on
  `require_user`, which refuses left users (revision 2, R2.7). TODO Monday item 42 is answered by this.
- **Multi-source intake (own plan, TODO "New facts"):** names from Procore, contractor email / PDF and
  Excel logs map to directory people through `match_person_text` / `match_person_cell`; staff are found
  through the project directory (staff assigned from the NYA list). Nothing here is ACC-specific.
- **Excel-log import:** unmatched staff initials offer "Find in the NYA list…" as well as "Add as
  outside person…".

Earlier list (2026-12-05, still binding unless changed above):

- Sequence (consistency pass 2026-12-05): `release/next2` -> small-batch (17) -> retire-legacy A-D (no
  migration) -> internal-columns (18) -> instrumentation (19) -> admin portal (20) -> response dashboard
  -> people (25; 22-24 = submittals, cell locks) -> Excel-log import (no migration expected). Each migration is checked as next free at
  build time by its plan's Step 0 (predecessor assert); a mismatch stops the builder, never a renumber.
- Integration branch `release/next2`: every plan's Step 0 gates check it, never `main`; PRs to `main`
  are separate **(you)** steps in the same order.
- Excel-log import (spec phase 3, new plan, orchestrator to schedule in `docs/TODO.md` with a per-log
  cutover step): reuses `people_directory.match_person_text` and the spec's phase-3 rule (unmatched
  initials write **no** Person value; listed in the dry run with "Add as outside person" / "Map to"
  actions), so a Person value is always a directory id.
- Internal-columns phase 1 (default "phase 1 first", converge r1): the "New NYA column" dialog's Text
  type help line "Need to assign people? A Person type is coming; Text values can be converted to
  it." and 8b's Text-"Engr" override / disagreement rules are built (internal-columns plan agrees),
  and this plan's Task 5b is built. Only under Q12 "together" with phase 1 not yet on `main` are
  all three skipped.
- **Internal-columns Task 2 (round 3):** `get_internal_values` selects `c.type` in its one
  statement and returns `{(column_id, rfi_id): (value_json_text, version, type)}` (fake: its
  column's type), so the overlay finds Person keys without a `list_internal_columns` read
  (`test_overlay_one_store_call` unchanged); the overlay ignores the third element in phase 1. If
  phase 1 is built without it, this plan's Task 5 [HOT] step adds it (Task 5 Step 0 checks).
- `_NO_PREWARM`: every plan appends alternatives; small-batch's entry should be `views/[^/]+/seen(/undo)?`.
- Each plan's worktree uses its own `PG_TEST_DB` (`cadocmgr_test_<plan>`), or one global PG turn.
- Internal-columns phase 1 could add `extra_audit` / `person_id` to `set_internal_value` up front; if it
  does, this plan's Task 5 [HOT] step shrinks to the person check only.
- Admin-portal `search_audit(firm_only=True)` is the only firm audit read (this plan builds no
  `GET /api/firm/audit`; converge r1).
- **Admin-portal `pms` (converge r1):** admin Task 4b (stage 6) reads `list_members(pid)` role `pm`
  (or ships `pms` absent with "No PM listed"); this plan's Task 9b switches it to `list_directory`
  active PMs with `test_admin_responses_pms_skip_inactive_pm`, because after Task 3 `list_members`
  also returns inactive members.
- **INC 3 log "Engr" owner (round 2):** Text "Engr" = internal-columns 8b (its round-2
  "team-or-server" rule); Person "Engr" = this plan's Task 9, extending the same 8b code path. The
  spec's Phase 4 heading names Task 9.
- **Rounds (round 2, plan "all"; Q10):** decided in the spec's internal-columns "Hardening round 2"
  (one row per RFI, values belong to the RFI across rounds, `nya_rounds` note in the INC 3 log
  export: internal-columns' owner). This plan follows it for the Engr team. Excel-log import plan:
  duplicate RFI numbers = rounds; take the **latest** round per field (Engr included, through
  `match_person_cell`) and list every other round in the dry-run report; never pick a row
  silently.
- **Excel-log import:** reuses `people_directory.match_person_cell` (team cells), not only
  `match_person_text`.
- **Response dashboard (round 3; flipped by the consistency pass 2026-12-05):** the dashboard is built
  first and owns `backend/nya_ball.py` (`STAMP_TOLERANCE`, `observed_entry`, `with_nya_since`,
  `ball_state`, `is_overdue`, `due_day`) and `Store.conditions_since` (its Tasks 1 / 3b). This plan's
  Task 9b imports them; this plan wires the dashboard's `byEngineer` to `people_tally.counts` (awaiting /
  overdue / answeredWaiting / lead per person; team cells count for each person) and adds the parity test
  `test_engineer_counts_match_people_tally`. The rest of the hand-over (route `person=` / 400, `personColumns`, page table, picker, sheet, prompt and their tests) is Task 9c (converge r4.1). `ViewService.group_items` (Task 9b) is available to the
  dashboard afterwards.
  Orchestrator: list "Engr tally (people Task 9b)" as the per-engineer item in `docs/TODO.md`.
- **Shell commands in other plans (round 2):** `rg` is not on PATH in Git Bash and `**` needs
  `globstar`; use `grep -rn ... | grep -iE "a|b"` and `grep -rn ... --include=*.test.jsx`, or the
  Grep tool (retire A1 Steps 1/4, internal-columns Task 3 Step 4; those owners). This plan uses
  neither.

## Sources

Microsoft Graph and Entra (read 2026-12-06):
- List users (permissions, `$select`, `$filter`, `$top` 100 / 999, `$skip` unsupported, ConsistencyLevel): https://learn.microsoft.com/graph/api/user-list?view=graph-rest-1.0
- user: delta (query parameters, `$filter` only by id, `$select` in the first call): https://learn.microsoft.com/graph/api/user-delta?view=graph-rest-1.0
- Delta query overview (state tokens, `@removed` reasons, replays, `410 Gone` resync, 7-day token duration for directory objects): https://learn.microsoft.com/graph/delta-query-overview
- Get incremental changes for users: https://learn.microsoft.com/graph/delta-query-users
- Paging Microsoft Graph data (`@odata.nextLink`): https://learn.microsoft.com/graph/paging
- Advanced query capabilities on directory objects (ConsistencyLevel eventual, `$count`): https://learn.microsoft.com/graph/aad-advanced-queries
- Permissions reference (User.Read.All, User.ReadBasic.All, admin consent required): https://learn.microsoft.com/graph/permissions-reference
- Throttling guidance (429, Retry-After): https://learn.microsoft.com/graph/throttling
- Service-specific throttling limits (identity and access: resource units per app + tenant, `x-ms-throttle-priority`): https://learn.microsoft.com/graph/throttling-limits
- Grant tenant-wide admin consent (application and delegated permissions; Privileged Role Administrator for app roles): https://learn.microsoft.com/entra/identity/enterprise-apps/grant-admin-consent
- Grant and revoke API permissions to managed identities (Entra PowerShell; Privileged Role Administrator for Microsoft Graph): https://learn.microsoft.com/powershell/entra-powershell/grant-api-permissions-managed-identity?view=entra-powershell
- Assign an app role to a managed identity (Graph PowerShell): https://learn.microsoft.com/entra/identity/managed-identities-azure-resources/assign-app-role-managed-identity-powershell
- Download a list of users (any user can download; CSV columns incl. objectId, accountEnabled, userType): https://learn.microsoft.com/entra/identity/users/users-bulk-download
- Access token claims (`oid`, `preferred_username`, `tid`): https://learn.microsoft.com/entra/identity-platform/access-token-claims-reference
- Default user permissions in Microsoft Entra ID (what a member sign-in can read; relevant to the local Azure CLI probe): https://learn.microsoft.com/entra/fundamentals/users-default-permissions
- DefaultAzureCredential (managed identity on Azure, Azure CLI locally): https://learn.microsoft.com/python/api/azure-identity/azure.identity.defaultazurecredential

Data and UI practices (checked 2026-12-05, still applied):
- Soft deletion with explicit status columns, keep foreign keys, append-only audit: https://evilmartians.com/chronicles/soft-deletion-with-postgresql-but-with-logic-on-the-database,
  https://alivedise.github.io/backend-engineering-essentials/distributed-systems/soft-deletes-and-data-retention,
  https://ankit-rana.com/logs/40-soft-deletes-schema-decision/ (erasure requests -> anonymise in place, Q5).
- WAI-ARIA combobox / listbox (focus stays in the input, `aria-activedescendant`, Enter accepts, Escape
  closes keeping the text): https://www.w3.org/WAI/ARIA/apg/patterns/combobox/,
  https://www.w3.org/WAI/ARIA/apg/patterns/combobox/examples/combobox-autocomplete-list/ (built with
  the shared `ComboList`, revision 2 R2.9; cmdk is not used: its `aria-selected` marks the highlight).
- Managed identity token caching (up to ~24 h; restart does not refresh): https://learn.microsoft.com/azure/app-service/overview-managed-identity,
  https://learn.microsoft.com/entra/identity/managed-identities-azure-resources/managed-identity-best-practice-recommendations
- Credential chains, usage guidance for DefaultAzureCredential (prefer ManagedIdentityCredential once
  deployed): https://learn.microsoft.com/azure/developer/python/sdk/authentication/credential-chains
- Download a list of users, improved bulk download (preview) exports the current view's columns:
  https://learn.microsoft.com/entra/identity/users/users-bulk-download

## Hardening log (revision 3, review council round 2, 2026-12-06)

Code checked on `release/next2` `f5c8211`. Each line: finding -> what was done (R3.x = section of
"Revision 3" above).

- R3-1 (major) UPN re-use at sign-in against oid-less firm rows: a new hire is locked out by the
  former holder's `left` row (email branch OR'ed with the oid branch, nothing clears it), or gets the
  former person's project role and binds their oid onto the former person's member row -> applied
  (R3.1: the token oid is authoritative, email branches skipped for rows of another firm person;
  `link_blocked` set on `upn_reused` adds and "New person", excluded from every email match; oid fill
  only on the token person's rows; S8 wording; the 2 named tests + 2).
- R3-2 (major) effective initials of staff rows without an override not reserved when the member's
  initials are NULL ("signed in to A, invited only to B"); an outside person or another member can
  show the same value in B -> applied (R3.2 invariant; backfill reserves member values first, then
  firm initials, conflicts flagged; heal / sign-in fill / assign / `set_firm_person` / keep derive a
  project-only override or flag; the cheap check and `initialsNotReserved` count effective initials;
  backfill test cases).
- R3-3 (major) C13 deferred FKs vs "clash flagged, never dropped" and R2.2: an unreserved override fails
  COMMIT (500 loop on old-code clashes, migration 25 outage on backfill clashes) -> applied (R3.3
  `conflict_initials` column, override only from `RETURNING`, "Initials needed",
  `test_heal_initials_clash_commits_and_flags`, `test_migration_25_override_clash_commits`; the
  gap-report test made consistent with the FK).
- R3-4 (major) synthetic `oid:` / `fp:` member keys shown as emails by `_member_view` / `list_members`
  readers, unaddressable by old routes, `fp:` people unmatched at sign-in -> applied (R3.4: the
  council's alternative: no synthetic key for the new person, the former holder's row re-keyed
  `former:<directory id>`; `email` stays an email, `addressable` + 409 `member_not_addressable`;
  sign-in / `memberships` also match through `firm_people`; 4 tests).
- R3-5 (major) refresh apply could hold firm row locks while waiting for the firm lock an Admin's
  review holds (deadlock) -> applied (R3.5: `_apply_plan` takes `_lock_people(conn, [])` first; lock
  test extended; `test_refresh_apply_and_bulk_review_no_deadlock`).

Not applied: none. No new questions for the user. Migration numbers unchanged (21 = this plan; new
columns stay inside migration 25's new tables).

## Hardening log (revision 2, review council round 1, 2026-12-06)

Code checked on `release/next2` `f5c8211`. Each line: finding -> what was done (R2.x = section of
"Revision 2" above).

Correctness, data model, concurrency:
- C1 (blocker) backfill leaves "signed in to A, invited to B" rows unlinked, the check raises, app 503
  forever -> applied (R2.2: link oid-less rows by email to any firm person, deterministic `LATERAL`;
  test case added; Step 0 count).
- C2 (major) `find_firm_person` by email never finds a signed-in person -> applied (R2.3 two modes; 4 tests).
- C3a/b/c (major) UPN re-use via refresh, assignment ids, old invite rows -> applied (R2.3: no link to
  left / excluded rows, `upn_reused`; random directory ids and `oid:` / `fp:` keys for new
  assignments; sign-in ignores rows of another oid's person).
- C4 (major) assign vs leave out / mark race -> applied (R2.5 `FOR UPDATE` re-checks; barrier test).
- C5 (major) sign-in fill outside the lock order -> applied (R2.5 `_lock_people`, grep test, sign-in in
  the deadlock test).
- C6 (major) two-appliers test hangs -> applied (R2.4 barrier before the first write, timeouts).
- C7 (major) lease without fencing / renewal -> applied (R2.4 240 s deadline, per-page renewal, fenced
  apply, `lease_lost`).
- C8 (minor) duplicate firm people on concurrent creation -> applied (R2.5 firm lock, `ON CONFLICT`).
- C9 (minor) PK retry aborts the refresh -> applied (R2.4 savepoint).
- C10 (minor) one row claimed by two users -> applied (R2.3 ambiguous).
- C11 (minor) `userType` filter drops null-type staff -> applied (R2.3: no server filter; O7's
  `or userType eq null` variant not taken because dropping the filter also removes the 400 risk).
- C12 (minor) row lock order, `version` -> applied (R2.4 id order; refresh never bumps `version`; test).
- C13 (minor) initials not tied to reservations -> applied (R2.1 deferred FKs).
- C14 (minor) long legacy initials stop the migration -> applied (R2.2 filters, Step 0 count).
- C15 (minor) `DATA_TABLES` order misstated -> applied (R2.1: no order requirement; exact append).
- C16 (minor) left Admin can finish an ACC connect -> applied (R2.7 `_still_admin` + test).
- C17a (minor) refresh loop runs before migration 25 -> applied (R2.4 tick waits for `db.ready`).
- C17b (minor) managed-identity token cache ~24 h -> applied (R2.8 runbook, banner, rollback).
- C18 (minor) firm-wide ban on outside initials -> applied (R2.6 per-project check; Q25 for the stricter rule).
- C19 (minor) open tabs keep old labels -> applied (R2.9 `peopleStamp`).
- C20 (info) migration ids by name -> applied (R2.0 Step 2 grep).

Security, access, privacy:
- S1 (major) HR status visible to viewers -> applied (R2.7 allow-list, status collapse in `GET /people`,
  `people_map`, 403 body; 3 tests).
- S2 (major) left check opt-in -> applied (R2.7 in `require_user`, deferred to `project_access` on
  project routes, route-walk tests, callback, SSE cross-plan line, grep pattern).
- S3 (major) UPN link merges a new hire with a former employee -> applied (R2.3 left / excluded never
  linked; created-after-row -> "Same person / New person" decision; R2.7 wording for oid-less "Left").
- S4 (major) erasure impossible with names in append-only audit -> applied (R2.7 person ids only,
  names resolved at read time; Q5 rewritten in R2.10; test aligned).
- S5 (major) CSV spooled to disk, cap ineffective -> applied (R2.7 raw streamed body, 413, no tempfile test).
- S6 (minor) `DefaultAzureCredential` for a directory-wide token -> applied (R2.8
  `ManagedIdentityCredential` / `AzureCliCredential`; Step 11 identity check; runbook names who can mint).
- S7 (minor) nextLink followed anywhere -> applied (R2.8 host / path check, no redirects, test).
- S8 (minor) Admins can lock each other out; self-check bypass -> applied (R2.7 `last_admin`, matcher on
  every caller row, env-settings warning, 2 tests).
- S9 (minor) CSV object ids trusted -> applied (R2.3 CSV never links, `oid_source`, token / Graph
  re-link of csv rows, GUID check).
- S10 (minor) PM assignment answers the Admin's review -> applied (R2.7 stays `new`, project-only
  initials until kept; Q15 default changed).
- S11 (minor) employment data on developer machines -> applied (R2.7 scrub in `local_db.py`, runbook).

UI/UX and accessibility:
- U1 (blocker) cmdk missing and cannot do multi-select ARIA -> applied (R2.9 shared `ComboList` from
  `ValuePicker`).
- U2 (major) Radix parts not installed; virtualisation -> applied (R2.9 dependencies via shadcn; no
  virtualisation).
- U3 (major) chip menu would end grid editing -> applied (inline chip buttons, "Lead" text, live region).
- U4 (major) Tab discards the team -> applied (Tab saves; hint line; revision-1 call reversed).
- U5 (major) `suppressKeyboardEvent` would drop `retryKey` -> applied (composed function, test).
- U6 (major) team only in `title` -> applied (sr-only full list, contrast floor).
- U7 (major) row click only -> applied (Name link button, return focus, select-all).
- U8 (major) sheet messages hidden by the modal -> applied (`<Toaster inline>` in the sheet).
- U9 (major) radios act on arrow keys -> applied (stage + "Save status"; own row disabled with reason).
- U10 (major) bulk leave-out fails whole batch -> applied (eligible ids only, names the rest).
- U11 (major) focus lost when a row leaves the filter -> applied (next row / heading, message).
- U12 (major) CSV instructions wrong for the new Entra download -> applied (wording, `no_account_enabled`).
- U13 (minor) tally chips unnamed -> applied (named `aria-pressed` buttons, clear button name, count).
- U14 (minor) staff search count -> applied (status line, grouped listbox).
- U15 (minor) "Left NYA" vs "Left out", "(former)" -> applied ("Not NYA staff", "(left NYA)").
- U16 (minor) refresh progress -> applied (`aria-disabled`, status, after-cap words).
- U17 (minor) file name, `ADMIN_TABS` allow-list -> applied (`InternalFields.jsx`; both lists; test).
- U18 (minor) inline staff initials -> applied (read-only chip; outside / company keep the input).
- U19 (minor) Undo toast too short -> applied (lasting way back named; pause on hover / focus).

Ops, Azure, failure modes:
- O1 (blocker) = C1, plus: the check now reports instead of raising (`peopleBackfillGaps`), re-created
  account case, gate against a refreshed `cadocmgr_dev` before merge -> applied (R2.2).
- O2 (major) singleton row deleted by `truncate_all` -> applied (R2.4 claim upsert; missing row = never ran).
- O3 (major) = C6 -> applied.
- O4 (major) stale plan after lease expiry; killed run blocks 10 min -> applied (R2.4 120 s lease renewed
  per page, deadline, fenced apply).
- O5 (major) MI token cache delay; identity check; 403 cache drop; `graph-check` -> applied (R2.0 Step
  11, R2.8).
- O6 (minor) = S5 -> applied.
- O7 (minor) null `userType` -> applied through C11 (no server filter; fixture user).
- O8 (minor) no stale alert -> applied (R2.4 `stale` flag, banner, one log line, observability runbook).
- O9 (minor) row-by-row writes -> applied (R2.4 set-based `entra_seen_at`, `executemany`, timing test).
- O10 (minor) loop cannot stop -> applied (R2.4 own `Event`, `stop()` in the lifespan).
- O11 (minor) CSV confirm uses a stale preview -> applied (R2.4 re-plan under the lease, both counts).
- O12 (minor) migrating role must own the tables -> applied (R2.0 Step 10 gate).

Not applied: none. Open for the user: Q5 (rewritten), Q15 (default changed), Q25 (new).

## Hardening log (revision 1, 2026-12-06)

- rev1: user decision 2026-12-05 "imported NYA employee list (active/inactive) for the firm, then per
  project assign people active/inactive" -> applied: firm list first (`firm_people` master with review
  state, firm status active / inactive / left, Entra state flags), staff directory rows reference firm
  people, outside people / companies stay per project; project-first Tasks 2, 3, 4, 6, 8, 10 rewritten,
  the old text moved to Appendix S; Tasks 1, 5, 5b, 7, 9, 9b, 9c kept with binding delta blocks.
- rev1: Graph research -> application `User.Read.All` on the managed identity (no secret), full list
  (`$select`, `$filter=userType eq 'Member'`, `$top=999`, nextLink verbatim) instead of delta
  (7-day tokens, no `userType` filter, 410 resyncs), `Retry-After` handling, CSV fallback without
  consent; IT step with exact PowerShell in Task 10 Step 5.
- rev1: UPN re-use could link or lock out the wrong person -> email / UPN matching only for rows without
  an object id, in sign-in, refresh and lookups; three tests.
- rev1: scale-out -> lease row (`firm_directory_sync`), idempotent apply, no status caches; tests
  `test_claim_firm_refresh_concurrent`, `test_two_appliers_one_set_of_writes`.
- rev1: a partial or filtered Entra answer could flag the whole firm missing -> missing only from a
  complete list, `missing_guard` at 50 %, CSV never complete.
- rev1: initials across firm and projects -> firm initials (firm-wide, reserved forever) + project
  reservations; outside / company initials avoid firm initials; firm initials avoid other people's
  project reservations; one lock order (firm lock, then project locks); backfill keeps conflicting
  historical initials as project-only overrides.
- rev1: migration number with submittals 22 possibly first -> Task 0 append-or-insert rule; no lock /
  presence table here (assumption, checked); no new advisory lock class.
- rev1: admin portal People tab ownership -> superseded by Task 8b; `pms` switch kept in Task 9b.
- rev1: open questions Q13-Q24 added; Q4 and Q5 reworded; none blocks the build.

## Hardening log (round 0)

- FK break on first sign-in (member without directory row) -> **applied**: `_ensure_member_rows` before
  every reservation (Task 3) + `test_sign_in_derives_initials_for_member_without_directory_row`.
- `_NO_PREWARM` collisions across plans -> **applied** (people part): append-only regex edits,
  parametrized route test incl. other plans' routes; small-batch / internal-columns parts noted above.
- Heal in `list_directory` hides initials clashes -> **applied**: heal under `_lock_initials`,
  `RETURNING` comparison, WARNING + `initialsConflict` on both rows, `test_heal_reports_initials_clash`.
- Backfill test unbuildable (`migrate` has no target version) -> **applied**: `_BACKFILL_DIRECTORY` /
  `_CHECK_DIRECTORY_BACKFILL` constants run directly, as `_migrate_12`.
- `DATA_TABLES` ordering -> **applied**: `directory_initials`, `directory_people` before `projects`,
  index-order assertion.
- Per-row person labels in `_internal` -> **applied**: one `internalPeople` map per response; label used
  for sort/filter/export; no-id test.
- Retire-legacy vs internal-columns cache-key order -> **rejected for this plan** (it edits no
  `_group_result` / `mirror_config` code); the sequence is recorded under Cross-plan dependencies.
- Task 5 relies on a non-existent `extra_audit` hook -> **applied**: explicit [HOT] store step with
  `extra_audit`, `person_id`, `FOR SHARE` lock, barrier test.
- Firm-level audit unreadable -> **applied**: Admin-only `GET /api/firm/audit` (`list_audit(None)`),
  superseded later by admin-portal `firm_only`.
- "Inactive" wording vs env Principals/Admins -> **applied**: Review focus 2 and Task 3 reworded; two
  app tests.
- Shared wiped `cadocmgr_test` across parallel plans -> **applied**: own `PG_TEST_DB` for this worktree
  (fallback: global PG turn).
- No master order with retire-legacy -> **applied** (people part): sequence in Global Constraints; the
  retire plan's C2 inventory is that plan owner's change.
- Backfill test on a fully migrated DB (duplicate of the above) -> **applied** with the same split; ON
  CONFLICT makes it rerunnable and the DO-block check keeps a skipped member loud.
- Rollback leaves member directory rows without `project_members` -> **applied**: LEFT JOIN, "Former
  member (no name on file)", WARNING, contract test, rollback note.
- Radix Popover inside AG Grid popup editor -> **applied**: cmdk directly as the grid editor body,
  `suppressKeyboardEvent`, set value then `stopEditing()`, click/Enter tests.

## Hardening log (round 1)

- R1-1 (major) floating migration number ("next free number") -> **applied**: 19 fixed, wording
  removed (Architecture, Global Constraints, Task 2), Step 0 gate `db.MIGRATIONS[-1][0] == 18`,
  `test_migration_19_objects_exist`, recovery = recreate local DBs; retire-legacy's 20 + its gate and
  `column_default` check recorded under Cross-plan dependencies for that owner.
- R1-2 (major) no Excel-log import plan -> **applied (people part)**: sequence slot after this plan,
  `match_person_text` (Task 1) for it, phase-3 rule fixed in the spec; writing the import plan and the
  TODO cutover step are the orchestrator's (Cross-plan dependencies, Q7).
- R1-3 (major) day-one Text "Engr" stranded + INC 3 "Engr" precedence -> **applied**: Task 5b
  "Convert a Text column to Person" (preview, values-hash CAS, one transaction, unmatched text kept in
  the archived Text column + summary audit, views re-pointed); phase-1 dialog hint recommended
  cross-plan; INC 3 rule fixed in spec phase 4 and a loud export note now (Task 9).
- R1-4 (major) Task 5 written against the pre-hardening overlay -> **applied**: `row[key]` = id
  Fragment, `_internal` version-only, Person-only parse, one `people_map` helper, `internalPeople` on
  all six carriers with one test each, `updatedByName` item removed (phase 1 `who()` covers it).
- R1-5 (minor) migration-number rule inconsistent across plans -> **applied** (same as R1-1).
- R1-6 (minor) phase-3 unmatched initials vs strict Person ids -> **applied**: spec phase 3 says
  unmatched initials write no value, listed with "Add as outside person" / "Map to"; Task 5b uses the
  same rule.
- R1-7 (major) unmerged `release/next2` ignored -> **applied**: verified (11 commits; pg_store/store/
  fakes/test_store_contract/app/conditions_cli/MainPage + `useToast.js`); sequence starts at it,
  Step 0 re-greps anchors by symbol, range lines found by grep, frontend toasts via `useToast`.
- R1-8 (major) cross-plan gates wait for user deploys -> **applied**: stacked `release/next3`
  integration branch, gates check it, "merged and deployed first" -> "merged into release/next3";
  PR/merge to `main` is an explicit (you) step (Task 10 Step 5).
- R1-9 (major) Tasks 5/7/9 use `_internal[key].value`, `updatedByName`, `InternalEditors.jsx` ->
  **applied**: Task 7 `displayInternal` reads `row[key]` + per-view `internalPeople` map merged from
  every response; Task 9 modifies `InternalCell.jsx` / `InternalField.jsx`.
- R1-10 (major) per-plan PG test DB not set up unattended -> **applied**: verified (`CREATEDB` on the
  app role, no `.env.local` in plan worktrees, `pg_guard` refuses exported `PG_TEST_DB` with `-n`);
  `createdb` as `cadocmgr_app` with inline `PGPASSWORD`, every PG command inline
  `ENV_FILE=<main checkout>/.env.local PG_TEST_DB=cadocmgr_test_people`, never exported (retire A1
  Step 5 fix belongs to that plan owner).
- R1-11 (minor) duplicate of R1-1 -> **applied** (same edits).

## Hardening log (round 2)

- R2-1 (major) Task 5b on the pre-round-1 model (`storage_view_id`, `(view_id, rfi_id)` matches) and
  multi-view "Engr" refused by `name_conflict` -> **applied** (verified: internal-columns plan "values
  carry no view id", `name_conflict` project-scope rule): Task 5b rewritten: `columnIds` (every
  same-name non-archived Text column), hash over `(column_id, item_id, version)`, matches by RFI,
  `conflicting` = different teams across source columns, all sources archived before the create,
  completeness check -> worded 409 `same_name_column_left_out`, every view re-pointed; tests incl.
  INC 2 + INC 3 merge and the ES/JB conflict.
- R2-2 (minor) migration 19 without `lock_timeout` -> **applied**: `SET LOCAL lock_timeout = '5s'`
  first, shape test + scratch-DB `LockNotAvailable` test (`tests/test_migration_19_lock.py`).
- R2-3 (minor) deploy skew, new UI vs old API 404 on `/people` -> **applied**: `usePeople`
  `oldServer` fallback to `/members` (Task 7), setup section keeps listing members with a quiet note
  (Task 8), vitest cases.
- R2-4 (blocker) Engr cells name teams (verified: 1,929 of 4,136 filled cells in the INC 3 log's
  RFIs sheet contain `,`, `/` or ` w/ `) -> **applied with the recommended default, Q9 for the
  user**: Person value = ordered id list (first = lead), `match_person_cell` splits and matches only
  when every part resolves, picker multi-select with lead, export "AG, AZ" / "Name (INI); ...",
  real-shape tests.
- R2-5 (major, all) one log row per round (verified: 93 duplicate RFI numbers; `inc3_log` returned =
  first response, text = latest) -> **applied (people part) + Q10**: values belong to the RFI across
  rounds (already the spec's internal-columns round-2 decision, `nya_rounds` note in the export);
  per-round rows (follow-up) and the import's latest-round rule routed under Cross-plan
  dependencies.
- R2-6 (major) assigned Engr never reaches the INC 3 log export -> **applied**: Task 9 owns the
  Person part, extending 8b's round-2 team-or-server path (Text "Engr" already mapped there by the
  internal-columns owner); Person > response tag, disagreement named per RFI in row note + warning;
  inactive keeps initials; "not in this log yet" note dropped; spec Phase 4 names the owner.
- R2-7 (major) no per-engineer tally -> **applied**: Task 9b "Engr" tally strip (Total / Overdue per
  person + Unassigned, dashboard's overdue rule, click filters the table), Q11 for visibility.
- R2-8 (major) duplicate of R2-1 -> **applied** (same rewrite; test names
  `test_convert_merges_same_name_view_columns`, `test_convert_cross_column_conflict_listed`,
  `test_convert_refused_when_a_same_name_column_is_left_out` used).
- R2-9 (major, all) INC 3 "Engr" has no owner -> **applied** (same as R2-6); the Text "Engr" part is
  already in internal-columns 8b (round 2); Person and Text "Engr" never coexist, so no precedence
  between them is needed.
- R2-10 (major) duplicate of R2-1 -> **applied** (same rewrite).
- R2-11 (minor) duplicate of R2-2 -> **applied** (same edits).
- R2-12 (minor) `member_access` / `firm_left` not in the fake's `_GENERATION_NEUTRAL` (verified:
  `tests/fakes.py` lists `member_role`, `memberships`; others bump) -> **applied**: Task 3 Step 3 +
  `test_member_access_and_firm_left_do_not_move_view_generation`.
- R2-13 (minor) `displayInternal` signature break -> **applied**: phase-1 two-argument form kept,
  optional `people` third argument, parity-fixture test.
- R2-14 (minor, all) `rg` / `**` shell commands -> **rejected for this plan** (it uses neither,
  grep-checked); fix recorded for the retire-legacy and internal-columns owners.

## Hardening log (round 3)

- R3-1 (major) tally overdue measured from the first receipt, so sent-back RFIs are never overdue
  and counts differ from the dashboard -> **applied** (verified: `inc3_log.first_response_at(data,
  received, ...)` at `backend/inc3_log.py:97`, dashboard `with_nya_since` / `observed_entry`): new
  pure `backend/nya_ball.py` owned here (dashboard imports it), `Store.conditions_since` moved here,
  state `awaiting` / `answered_waiting`, `answeredWaiting` counted apart,
  `test_tally_overdue_after_reentry` + parity tests.
- R3-2 (major) no count for the PM review queue -> **applied**: Task 9b Status part (one Choice
  column per view, e.g. "NYA status", option labels as data, retired / unknown / no value counted,
  click filters), works without a Person column; route generalised to `column-tally`. Shipping it in
  phase 1 is moot under the Q12 default (one release).
- R3-3 (minor) Staff can't see the tally Excel already shows them -> **applied**: Q11 default
  changed to everyone with `view`; a narrower answer still shows Staff their own chip + Unassigned.
- R3-4 (major) Task 5b / internal-columns 8b exist only for the phase-1-alone cut -> **applied as a
  user decision**: Q12 (recommended: ship together); Task 5b, its Task 10 checks, the UI row and the
  cross-plan help line are conditional on "phase 1 alone", stated as that answer's price; spec
  "Release cut" updated; 8b's Text-Engr part flagged for the internal-columns owner.
- R3-5 (major) overlay can't tell Person keys under the one-store-call contract -> **applied**
  (verified: internal-columns Task 2 `get_internal_values` returned `(text, version)`,
  `test_overlay_one_store_call`): `get_internal_values` also returns `c.type` (edited in the
  internal-columns plan's interface), Task 5 reads the type from it, Step 0 check + fallback hot
  step + `test_get_internal_values_returns_column_type`.
- R3-6 (major) Task 9b needs `views.py` internals no interface provides -> **applied** (verified:
  `_group_result` `views.py:1956`, `_GroupResult.placed`, `_Snapshot.rows`, `shown_received`):
  `ViewService.group_items` (hot cross-plan `views.py`, after internal-columns Task 4), returns
  snapshot `StoredRfi` + shown received date, cache key unchanged, 202 while preparing; four named
  tests in `tests/test_views_group_items.py`.
- R3-7 (minor, all) Postgres / timing commands without the inline prefix skip quietly -> **applied**
  (people part): Global Constraints "PG run" rule (full prefix, `-rs`, a skipped `db` / `timing`
  test fails the step); Tasks 2, 3, 4, 5, 5b, 9b Step 4 rewritten with the full prefix. The
  internal-columns commands (Task 4 Step 4, Task 10 Step 3) are that owner's.

## Hardening log (consistency pass, 2026-12-05)
- consistency pass: build order small-batch -> retire-legacy A-D -> internal-columns -> instrumentation ->
  admin portal -> response dashboard -> this plan (stage 7, after Monday); migration renumbered 19 -> 21
  (gate `MIGRATIONS[-1][0] == 20`; 19 = `sync_runs`, 20 = admin audit index; retire has none), every
  `test_migration_19_*`, `(19, ...)`, `list(range(1, 20))`, `make_scratch_db(18, "m19")` and `'migration-19'`
  above the hardening logs updated to 21 (nothing has run it yet, so no database holds 19 for it); one
  integration branch `release/next2`; `nya_ball.py` and `Store.conditions_since` ownership flipped to the
  dashboard (Task 9b reuses them; no hot store step for `conditions_since`); this plan adds the dashboard's
  `byEngineer` directory wiring + parity test and the admin portal's People tab; Q12 default now "phase 1
  first" (Task 5b built).

## Hardening log (converge r1, 2026-12-05)
- converge r1: left non-member env Admin/Principal kept project-route access (verified `pg_store.py:915` returns None before any left check; `api_deps.py:108-111`) -> applied (member_access computes `left` in the outer SELECT, member via LEFT JOIN LATERAL, one round trip; contract `test_member_access_nonmember_left_returns_none_true`, app `test_left_nonmember_admin_gets_404_on_project_routes`, `test_left_nonmember_principal_gets_404`)
- converge r1: body contradicted the consistency pass (5b conditional, legacy_mode 409s, gate 18, firm/audit route, highlight_shadow) -> applied (all five fixed in the task bodies; see the items below)
- converge r1: admin portal `pms` had no stage-7 owner and list_members would list inactive PMs -> applied (Task 9b switches admin `pms` to `list_directory` active PMs, `test_admin_responses_pms_skip_inactive_pm`, Step 0 grep of every `list_members(` consumer; cross-plan bullet; admin plan already reads list_members at stage 6 and names this switch)
- converge r1: legacy-mode branches in Tasks 5b/9b + `highlight_shadow` (exists today at release-next2 `views.py:1957`, removed by retire C2) -> applied (no mode check, `test_convert_legacy_mode_409` / `test_column_tally_legacy_409` removed, `group_items` uses the rows route's post-retire `_group_result` arguments re-grepped at Step 0)
- converge r1: Task 5b header said not built under the default -> applied (header rewritten: built by default; skipped only for Q12 "together" with phase 1 not on `main`; Step 0 records `release cut:`; Task 10 Steps 3/6, UI row, cross-plan bullet and Q12 wording updated)
- converge r1: Task 2 gate `== 18`, copied lock fixture `MIGRATIONS[:18]` -> applied (gate `== 20`; lock test `with make_scratch_db(20, "m21") as pool:` from `tests/scratch_db.py`, fixed DB name and copy fallback removed)
- converge r1: plan built other plans' work (`GET /api/firm/audit`, `conditions_since` contract test + hot store step) -> applied (route and `test_firm_audit_admin_only` dropped, firm sheet "Recent changes" reads admin `search_audit(firm_only=True)`, test `test_firm_left_event_in_admin_firm_audit`; 9b store step and contract test removed, dashboard's test covers it; `tests/test_nya_ball.py` keeps only `nya_answered_since`-level additions)
- converge r1: no new user-only questions (Monday section and docs/TODO.md unchanged)

## Hardening log (converge r2, 2026-12-05)
- converge r2: left env Admin/Principal kept the admin portal's firm routes (`require_firm_viewer` in `app_admin.py`, admin plan :136/:933, env-only `is_admin`/`is_principal` at release-next2 `auth.py:86-88`) -> applied (shared `api_deps.require_active_user` under `require_admin` and `require_firm_viewer`, Task 3 Step 0 grep of every firm dependency, parametrized `test_left_firm_user_refused_on_firm_routes` over all `/api/admin/*` + `/api/firm/*`, `test_left_admin_me_hides_admin`, Review Focus 2 extended)
- converge r2: `reserve-from-audit` silently missed sign-in-derived initials (verified release-next2 `pg_store.py:906-935` fill branch has no `_audit`; `remove_member` :895-904 audits no initials) -> applied (CLI lists every deleted member with initials source or "initials unknown", exit 1; `test_reserve_from_audit_reports_sign_in_derived_initials_unknown`; Task 3 sign-in fill writes `member_name_filled` with initials + `test_sign_in_name_fill_audits_initials`, `person_inactivated` carries initials; Task 3 "What can go wrong" names the import file as the only reliable source; Task 10 Step 6 runs reserve-from-audit first)
- converge r2: no new user-only questions (Monday section and docs/TODO.md unchanged; supplying NR/JP initials is a Task 10 Step 6 operator step, not a decision)

## Hardening log (converge r3, 2026-12-05)
- converge r3: dashboard `extra_key` / stamp handed to Task 9b but never built (verified response-dashboard.md :188, :191, :210-211, :671; no `internal_values_stamp` / `extra_key` in this plan) -> applied (Task 9b bullet wires `DashboardService.summary(..., extra_key=(person column id, stamp))` into `DASHBOARD_FACTS`; stamp = phase 1's `Store.internal_stamp` (count + sum(xmin), commit-order independent) when Step 0 finds it, else [HOT] fallback `internal_values_stamp` in both stores + `_GENERATION_NEUTRAL` (sum(xmin), not max(updated_at)); `test_internal_stamp_moves_on_person_set_and_clear`, `test_engineer_breakdown_and_stamp_key`; Step 3 "no hot store step" and Global Constraints Hot files fixed (Hot files also now name Task 5b's store part, which it already was))
- converge r3: Task 5b convert locked source columns before the project row, reverse of phase 1 create/update/archive (verified release-next2 `pg_store.py:680-685` `_lock_project`, `:1082-1085` `_locked_views`; internal-columns plan :479/:491/:575-576) -> applied (step 1 takes the project lock first, then columns in sorted id order; lock order project -> columns -> directory rows -> value rows; Postgres barrier test `test_convert_concurrent_source_rename_no_deadlock`)
- converge r3: Task 9b `groupTotal` compared with the project-wide group badge count (verified release-next2 `pg_store.py:2180-2187` `view_group_counts` GROUP BY view_group; `views.py:2128-2130` `counts_by_group`) and "each once" contradicted team-of-two -> applied (`groupTotal` = distinct `group_items` ids = group-1 items + review; test asserts against that, proves != badge in an INC fixture, union-of-rfiIds invariant, team of two under both; "What can go wrong" updated)
- converge r3: no new user-only questions (Monday section and docs/TODO.md unchanged)

## Hardening log (converge r4.1, 2026-12-05)
- converge r4.1: after the Text -> Person convert, unmatched / ambiguous / conflicting / too-many RFIs silently lost Engr in the INC 3 log (verified: Task 5b step 3 writes no Person value for them; internal-columns plan :1280 `columnsForView` = non-archived only, :1740 `fetchInc3LogRows` asks only listed keys; Task 9 "Response-tag initials only -> the server value") -> applied (Person column `origin.convertedFrom` source ids, test `test_convert_person_column_records_sources`; Task 9 "Unassigned since the convert" rule: old text + row note + warning list until assigned, read through new `GET internal-columns/{id}/converted-texts` over phase 1's `internal_column_values`, loud fallback on failure; vitest `engr unmatched after convert keeps old text with note` + 3 more, app tests `test_converted_texts_*`; Convert button sentence and Task 10 Step 3 updated; the block-the-convert alternative not taken)
- converge r4.1: Task 9b took only part of response-dashboard's per-engineer hand-over (verified response-dashboard.md :102-117, :181, :717, :886, :1052-1053; no `internal_column_values` / `invalid_person_column` / `personColumns` / dashboard page file in this plan) -> applied (new Task 9c: `summary(person_column=)`, `person=` + 400 `invalid_person_column`, `personColumns`, engineers map via `internal_column_values` inside the keyed build, "Open RFIs per engineer" table, picker, Excel sheet, PM "Add a project-wide Person column" prompt, stage-6 placeholder removed; tests `test_dashboard_invalid_person_column_400`, view-scope part of `test_engineer_breakdown_without_person_column`, page / export vitest; consistency-pass "For this plan" list, Task 9b note and Task 10 Step 3 updated)
- converge r4.1: no new user-only questions (Monday section and docs/TODO.md unchanged)

## Hardening log (converge r4.2, 2026-12-05)
- converge r4.2: companies with a one-word label over 4 letters got name-rule initials ("SCHUFF" -> "S", verified: release-next2 `backend/initials.py:36-41` `default_initials`, `:72-77` `check_initials` 1-`MAX_LENGTH`(4)), and the INC 3 log "Engr", `display_initials` and the tally print initials -> applied (option 1: `COMPANY_MAX_INITIALS = 8` + `check_company_initials`, one-token label of 1-8 letters = default initials, `pick_initials` / `set_directory_initials` / setup dialog check by kind, `directory_initials` CHECK `char_length <= 8`; tests `test_company_label_up_to_eight_letters_is_initials` (replaces `test_company_label_over_four_letters_uses_name_rule`), `test_company_label_taken_falls_back_to_name_rule`, `test_check_company_initials`, `test_display_initials_company_label_whole`, vitest `engr company label kept whole` and `company initials accept eight letters`, `test_tally_company_label_chip`). Part skipped: the "no disagreement against response tag SCHUFF" test, because a response tag cannot carry it (`backend/inc3_log.py:35` `_INITIALS` = 2-3 letters A-Z, one person); the round-trip test checks the exported cell instead
- converge r4.2: no new user-only questions (Monday section and docs/TODO.md unchanged)

---

# Appendix S: superseded project-first text (2026-12-05; NOT to be built)

Kept verbatim for the reasoning, tests and failure modes it holds; the revision-1 tasks above reuse
what still applies and say so. Where this appendix and the tasks above differ, the tasks above win.
Superseded in particular: kind `member` linked by `member_user_key` (now `staff` -> `firm_people.id`),
`firm_people` keyed by email with only `left_at` (now the master list with `firm_status`), PMs adding
members by typing an email, the Admin "firm people sheet" in Project setup (now the Admin portal People
tab), `set_firm_left` / `list_firm_people` / `POST /api/firm/people/left` as specified here, the
admin portal People tab hand-over (`GET /api/admin/members`), and the 2026-12-05 consistency pass's
stage list and gates (stages 1-6 are merged).

## S.1 Original Goal and Architecture (2026-12-05)

**Goal:** A per-project people directory (project members automatically, outside people, companies /
groups) with initials unique per project and reserved forever, per-project active / inactive, a
firm-level "left the company" flag, "Remove member" replaced by "Mark inactive", a read route for
pickers, and the **Person** internal-column type ("Engr" = a project-scope Person column) with a
picker that hides inactive / former people unless a PM/Admin asks for them (audited), exported as
name + initials. A Person value is an **ordered list** of people (first = lead; the Excel logs name a
team in 47% of "Engr" cells, e.g. "AG, AZ", "AM, HDR"; recommended default of Q9). The INC 3 log
export's "Engr" is filled from the Person column (Task 9), and an "Engr" tally strip (Task 9b)
replaces the log's per-initials Total / Overdue header.

**Architecture:** Three new tables in one expand-only migration (**21**, by build order: 17 = small-batch's
audit-log trigger, 18 = internal columns phase 1, 19 = instrumentation `sync_runs`, 20 = admin portal
audit index; retire-legacy has none; checked as next free at build time, see Global Constraints):
`directory_people` (one row per person in a project's directory, every kind; members linked by
`member_user_key`, their name/initials stay in `project_members`), `directory_initials` (every initials
value any person of the project ever held; primary key = the reservation, so "reserved forever" is a
database guarantee) and `firm_people` (firm-level "left the company", keyed by email; employment status
lives only in the database, never in git). None is a `view_generation` input. Member access
(`member_role`) learns "inactive on this project" and "left the company" in the same single query it
runs today. Person values are JSON arrays of directory ids in `internal_values` (`["a1b2c3d4e5f6",
"0f9e8d7c6b5a"]`, ordered, first = lead; no schema change: `internal_values.value` is jsonb); the
phase-1 per-request overlay
resolves them through one per-response `internalPeople` map (`{id: {label, initials, status}}`), so the table, the detail panel and the Excel export
never depend on a separately loaded directory and never show an id.

## S.2 Consistency pass 2026-12-05 and the original constraints

### [Superseded] Consistency pass 2026-12-05 (binding; supersedes any conflicting order, branch, migration-number or gate text below)

User decisions 2026-12-05: the user is away until Monday and wants unattended work. Legacy mode is
retired in practice (UCSF, the only project, runs conditions mode; `FIELD_CATALOG_SOURCE` is unset =
catalog), so retire-legacy Phases A-D are approved to **build now**, including deleting
`fieldList.json` and the legacy paths. No live database access, no deploy and no merge to `main`
without the user. Questions only the user can answer go to this plan's open questions (collected in
`docs/TODO.md` "For Monday") with the default used meanwhile; they never block the build.

- **One integration branch: `release/next2`** (worktree
  `C:/Users/abindal/Documents/00_Python/CA_document_manager/.claude/worktrees/release-next2`):
  origin/main + fastapi 0.165.2 / starlette 1.10.0, the scheduler full-sync window fix, the
  single-file download deadline, the migrate-legacy decision-copy audit, and refactors that
  **removed** `Store.detail_states`, `Store.rfi_folder_urns`, `Store.scope_without_detail`, added the
  `acc/client.py` paging helpers `_offset_pages` / `_link_pages`, and moved the toast stacks into
  `frontend/src/hooks/useToast.js`. Every feature branch is cut from the latest `release/next2` after
  the previous plan merged into it, and merges back into it. There is no `release/next3` or
  `release/next4`. Verify file:line against that worktree; cited lines are hints, Step 0 re-greps by
  symbol name.
- **Build order (one plan at a time; hot files strictly sequential):**
  1 small-batch -> 2 retire-legacy (A, then B0/B1/B2, C1/C2, C3, D1, all stacked on `release/next2`)
  -> 3 internal-columns phase 1 -> 4 instrumentation -> 5 admin portal -> 6 response dashboard ->
  7 people-directory (plan only; built after Monday) -> Excel-log import (own plan, after
  people-directory).
- **Migration numbers, assigned in build order:** 17 small-batch (audit log append-only) ·
  retire-legacy none · 18 internal-columns · 19 instrumentation `sync_runs` · 20 admin portal audit
  index · response dashboard none · 21 people-directory. Each still takes the **next free number at
  build time**: its Step 0 asserts `db.MIGRATIONS[-1][0]` equals the predecessor in this list; on a
  mismatch the builder stops and reports (never renumbers a migration any database has run;
  `migrate()` skips recorded versions without comparing DDL). The same commit bumps every
  `list(range(1, N))` in `tests/test_store_contract.py` (found by grep).
- **`backend/views.py` order:** retire A2 -> B2 -> C2 -> D1 -> internal-columns Task 4 ->
  instrumentation Task 2 -> admin portal Task 2 -> response dashboard Task 3 -> people-directory.
- **Cross-plan interfaces (resolved):**
  - *Instrumentation* owns `backend/obs.py` (incl. `obs.record_view_build`, the only view-build
    counter), the `sync_runs` table, `POST /api/client-events`, and creates `backend/app_admin.py`
    (its Task 6 moves `/api/admin/health` and `/api/admin/metrics` out of `app.py` and adds
    `/api/admin/sync-runs`). It adds no page of its own. *Admin portal* extends `app_admin.py`, reads
    `obs.metrics()["views"]`, owns `?page=admin` / `pages/AdminPage.jsx`, the audit search index and
    `GET /api/admin/responses`. *Response dashboard* owns `GET /api/projects/{pid}/dashboard`,
    `backend/dashboard*.py`, `?page=dashboard`, and never touches `app_admin.py`.
  - Admin before dashboard: admin Task 4b (`/api/admin/responses`, reads `DashboardService`) and the
    Projects-overview headline numbers are built **right after dashboard Task 4** (in stage 6), not in
    stage 5. Admin Task 6 adds `?page=admin` to `App.jsx` / `ProjectSwitcher.jsx` first; dashboard
    Task 7 rebases onto it. Instrumentation Task 9 (its sections inside the portal) is built in stage
    5 right after admin Tasks 6-9; instrumentation Task 8 (`App.jsx` telemetry init) in stage 4.
  - Dashboard before people-directory: the dashboard creates `backend/nya_ball.py`
    (`STAMP_TOLERANCE`, `observed_entry`, `with_nya_since`, `ball_state`, `is_overdue`, `due_day`)
    and `Store.conditions_since` (its Task 1 / 3b); people-directory Task 9b imports them instead of
    defining them. The dashboard builds the `byEngineer` contract but, until people-directory, only
    its `{"column": null, "reason": "no_person_column"}` answer can occur (internal-columns phase 1
    refuses `person` columns); the Person / directory wiring (`people_map`, `directory_labels`,
    `people_tally.counts`, parity test `test_engineer_counts_match_people_tally`) is a
    people-directory task. The admin portal's People tab (`GET /api/admin/members`, Task 9 part)
    reads the directory, so it is built in stage 7 with people-directory (admin Q4 default "wait").
  - Retire-legacy C2/D1 land before stages 3-6, so no later plan builds: a `legacy_mode` 409
    branch, a `LegacyMode` error, a `mirror_config` filter, a `migrate-legacy` / `conditions_cli
    mode` guard or warning, a `catalog_source` cache-key element, a `legacy` arm of
    `loadFieldSource`, a `fieldList.json` entry, the admin "Increment rules" column, a
    `notAvailable: "legacy_mode"` answer, or a `legacy` view-build kind. `conditionsShadow` and the
    highlight shadow are already gone from admin health when instrumentation Task 6 moves the route
    (it moves what is there; `conditionsMode` stays one release as retire C2 says).
- **Live and deploy:** none in this build. Retire-legacy's live gates run on the local copy of live
  (`cadocmgr_dev` via `.env.local`), and each is listed again as a **Monday live re-check** before
  any merge to `main`. PRs to `main` are user steps after Monday, in build order (default split:
  `docs/TODO.md` "For Monday" item 1).

**For this plan (stage 7, built after Monday):** branch from the latest `release/next2` (or `main`,
if stages 1-6 merged by then) after the response dashboard merged. **Migration 21**: the Task 2
gate is `db.MIGRATIONS[-1][0] == 20` (20 = admin portal audit index). Built before this plan and
consumed, not created, here: `backend/nya_ball.py` and `Store.conditions_since` (response dashboard;
Task 9b imports them), `search_audit(firm_only=True)` (admin portal; no `GET /api/firm/audit`).
Added by this plan on top: the dashboard's `byEngineer` wiring (`people_map`, `directory_labels`,
`people_tally.counts`, `test_engineer_counts_match_people_tally`), the rest of the dashboard's
per-engineer hand-over (Task 9c, converge r4.1: `summary(..., person_column=)`, `person=` + 400
`invalid_person_column`, `personColumns`, the engineers map via `Store.internal_column_values`, the
page's "Open RFIs per engineer" table, picker, Excel sheet and "Add a project-wide Person column"
prompt replacing stage 6's placeholder line, `test_dashboard_invalid_person_column_400`, the
view-scope part of `test_engineer_breakdown_without_person_column`, the page / export tests) and the admin portal's People tab
(admin Task 9 People part, `GET /api/admin/members`), and the admin portal's Projects-overview `pms`
switch (admin Task 4b reads `list_members(pid)` role `pm` at stage 6; this plan switches it to
`list_directory(pid)` status `active`, role `pm`; Task 9b, converge r1). Retire-legacy is complete, so no legacy branch
exists or is added. Release cut (Q12): internal-columns phase 1 may already be on `main`, so the
default is now **"phase 1 first"**: Task 5b (Text -> Person conversion) is built.

### [Superseded] Global Constraints

- **Cross-plan order (consistency pass 2026-12-05; one sequence, also in `docs/TODO.md`):**
  `release/next2` (already built, unmerged) -> small-batch (17) -> retire-legacy A-D (no migration) ->
  internal-columns phase 1 (18) -> instrumentation (19) -> admin portal (20) -> response dashboard (no
  migration) -> **this plan (21; built after Monday)** -> Excel-log import (no migration expected; needs
  Person, see Cross-plan dependencies). `backend/views.py` and `backend/runtime.py` count as hot across
  plans (one branch editing them at a time).
- **Stacked integration branch, no deploy waits (working rule 3):** the plans stack on one integration
  branch, `release/next2`; this plan's branch `feat/people-directory` is cut from it **after** the
  response dashboard (stage 6) merged into it (or from `main`, if stages 1-6 are merged by then).
  Nothing in the build waits for a deploy: the gates below check that branch. PRs to `main` stay
  separate steps that need the user's OK, in build order (see Task 10 Step 5, a **(you)** step).
- **Step 0 hard gate (before Task 2, re-checked before every hot-file task):** on the branch this plan
  is rebased onto, `poetry run python -c "from backend import db; print(db.MIGRATIONS[-1][0])"` prints
  **20** and `git log --oneline release/next2 | grep -iE "internal|dashboard"` shows phase 1 and the
  response dashboard merged. Anything else: stop and report to the orchestrator; never pick another
  number. Then re-grep every anchor this plan cites (see "Line numbers in this plan" above).
- **Own test database (no superuser, no exported variables):** this plan uses
  `cadocmgr_test_people`, created once **as the app role** (it has `CREATEDB`,
  `backend/local_db.py` `CREATE ROLE ... WITH LOGIN CREATEDB`), with the password read from the main
  checkout's `.env.local` and passed inline only:
  `PGPASSWORD=<PG_PASSWORD from C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local>
  createdb -h localhost -p <PG_PORT> -U cadocmgr_app cadocmgr_test_people` (no `createdb` on PATH:
  `psql -h localhost -p <PG_PORT> -U cadocmgr_app -d postgres -c "CREATE DATABASE
  cadocmgr_test_people"`). Plan worktrees under `.claude/worktrees/` have **no** `.env.local` (it is
  gitignored; without it `PG_HOST` falls back to the Azure default and `tests/pg_guard.py` refuses), so
  **every** Postgres command names both variables inline, never `export`ed (Bash calls keep no state,
  and an exported `PG_TEST_DB` makes `pytest -n auto` refuse):
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/<file>.py` (no `-n`). The fast suite runs as
  `ENV_FILE=<same path> poetry run pytest -n auto` (under `-n` the env file's `PG_TEST_DB` is ignored,
  `pg_guard.pg_test_db`). Never written into the shared `.env.local`. If the database cannot be
  created, Postgres steps wait for the orchestrator's global "one PG run at a time" turn instead.
- **Order:** phase 1 (internal columns), instrumentation, the admin portal and the response dashboard
  merged into `release/next2` first (deployed or not). This plan
  is one release (one PR to `main`): directory + mark-inactive + Person column together **(call)**,
  because a directory nobody can assign is a dormant feature (user rule "no dormant pushes").
  Mark-inactive alone could ship earlier as a small fix if the user wants (open question Q1).
- **Migration 21 (build order; still checked as "next free" at build time).** No "next free number" fallback: `migrate()` skips any version already in
  `schema_migrations` without comparing DDL, so a renumbered migration that a local or test database
  already ran would be silently skipped. If a renumber ever happens after a local run: drop and
  recreate `cadocmgr_test`, `cadocmgr_test_people` and `cadocmgr_dev` (`scripts/local_db_setup.py`,
  then `scripts/local_db_refresh.py`) before any further run. Expand-only, self-contained; bump every
  full-list `list(range(1, N))` in `tests/test_store_contract.py` (found by grep) to
  `list(range(1, 22))` in the same commit; `test_migration_21_objects_exist` proves the objects exist
  (the list asserts alone cannot catch a skipped migration); `DATA_TABLES` (`backend/db.py`) and
  `PROJECT_DATA_TABLES` (`backend/store.py`) gain the new project tables; `firm_people` goes in
  `DATA_TABLES` only (no `project_id`).
- **Hot files** (`backend/db.py`, `backend/pg_store.py`, `backend/store.py`, `tests/fakes.py`,
  `tests/test_store_contract.py`): Tasks 2 and 3, Task 5b's store part (convert transaction) and
  Task 9b's store step (contract test for the dashboard's stamp key; a store method only in its
  Step 0 fallback), run one after the other in that order, never in parallel with anything touching
  them (converge r3).
- **Never delete people:** no code path deletes `directory_people`, `directory_initials`, `firm_people`
  or (from now on) `project_members` rows. `unregister_existing` refuses while directory rows exist
  (as it refuses members, `pg_store.py:644-646`).
- **Initials:** stored uppercase; unique per project across every kind and all time
  (`directory_initials` PK `(project_id, initials)`); typed initials 1-4 letters A-Z
  (`initials.check_initials`) for members and outside people, 1-8 letters A-Z for companies
  (`people_directory.check_company_initials`, converge r4.2: the INC 3 log writes a company's
  initials as its "Engr" code, and the real log names "SCHUFF"); automatic ones may hold digits (`unique_initials`). A person's own old
  initials can be taken back by that person, by no one else.
- **Statuses** (per project, derived, one word in the API): `active`; `inactive` (off this project,
  `directory_people.inactive_at` set); `former` (left the company, `firm_people.left_at` set; wins over
  inactive). Members' sign-in state is a separate key `signIn: "signed_in" | "invited"`.
- **Assignability:** pickers list `active` people with a name. `inactive` / `former` people are
  assignable only by users with `manage_members` (Admin, PM, assigned Principal) who sent
  `allowInactive: true`; every such write is audited `inactive_person_assigned` in the same
  transaction as `internal_value_set`. A value already holding an inactive person is **shown** (with
  "(inactive)" / "(former)") and may be cleared by anyone with `edit_internal`. Person values are
  lists (first = lead): the inactive check applies only to ids **added** by a write; an inactive
  person already in the stored list may stay in it (or be removed) without the flag, so editing a
  team never forces a PM.
- **No ids in UI or export:** person ids, emails of members (to non-managers) and option ids never
  shown. Unknown/unresolvable person id (should not happen: nothing is deleted) shows
  "Unknown person" + a visible warning, never the id, never blank.
- **Privacy:** `GET /people` returns emails only to `manage_members`; the firm list only to Admins;
  no free-text "reason" field for leaving (HR data stays out of the app) **(call)**.
- Values / directory tables are **not** `view_generation` inputs; their write routes go in
  `_NO_PREWARM` (`backend/runtime.py:356-357`) by **appending** alternatives to the regex as it stands
  after small-batch and internal-columns merged (never restating the whole literal, so their entries
  such as `views/[^/]+/seen(/undo)?` and the internal-values route survive); the fake store lists the
  new write methods in `_GENERATION_NEUTRAL` (`tests/fakes.py:1927`).
- Commit only on a green fast suite (`ENV_FILE=<main checkout>/.env.local poetry run pytest -n
  auto`); Postgres variants of touched test files on `cadocmgr_test_people` (inline variables as
  above, no `-n`); frontend tasks invoke the **impeccable** and **taste** skills (user rule). Every
  "Run ... Postgres" step below means that inline form.
- **PG run (round 3; every Postgres variant and every `-m timing` run):** `PGRUN="ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people"`, written out in full in front of the command (Bash calls keep
  no state), always with `-rs` and never `-n`: `ENV_FILE=... PG_TEST_DB=cadocmgr_test_people poetry
  run pytest <files> [-m timing] [-k ...] -rs`. Acceptance: the `-rs` summary lists **no** skipped
  `db` or `timing` test; a skip (missing env file, `PG_TEST_DB` unset, guard refusal) is a **failed
  step**, never a pass, because without the prefix the `pg_store` fixture skips quietly
  (`tests/conftest.py`) and the step only looks green.
- Review tier: feature release -> one Codex + one Claude whole-branch review in parallel, one fix
  round; full Postgres suite once, in the background during the review.

### [Superseded] Review Focus (what reviewers must try to break)

1. Initials can never be handed to a second person: concurrent add of two people defaulting to "ES",
   a member whose initials change ES -> ESI (ES stays theirs), a person marked inactive (still
   reserved), an old app instance writing member initials during the deploy (Task 2 heal +
   contract tests `test_initials_reserved_across_kinds_and_time`,
   `test_concurrent_adds_get_distinct_initials`).
2. Inactive member loses their **project role** on the very next request (an env Principal then keeps
   only the firm-level view/export, an env Admin keeps everything: `resolve_access` is unchanged); a
   "left" user loses **all** access, env Admins/Principals included. No extra query per request (Task 3
   `test_member_access_single_query`, `test_left_admin_gets_no_projects`,
   `test_inactive_principal_member_keeps_firm_view_export`, `test_inactive_admin_member_keeps_admin`;
   firm routes too: every `/api/admin/*` and `/api/firm/*` dependency builds on `require_active_user`,
   `test_left_firm_user_refused_on_firm_routes`).
   A member without a directory row (old instance during the deploy) still signs in (Task 3
   `test_sign_in_derives_initials_for_member_without_directory_row`).
3. Nobody can lock the firm out: you cannot mark yourself left or inactive; the last active PM warning
   counts active PMs only (Tasks 3, 4, 8).
4. Person values never show an id and never disappear: inactive/former shown with a marker, export
   "Name (INI)", picker hides them unless PM/Admin asks; a Staff user cannot assign an inactive person
   even with a hand-crafted request (Task 5 `test_staff_cannot_assign_inactive_even_with_flag`).
5. Old frontend bundle (cached SPA) calling `DELETE /members/{email}` during the deploy marks inactive,
   never deletes (Task 4 `test_delete_member_route_marks_inactive`).

## S.3 Superseded tasks

#### [Superseded] Task 2: Migration 21 + directory store (hot files, part 1)

**Files:**
- Step 0 gate first (Global Constraints: `db.MIGRATIONS[-1][0] == 20` on the rebased branch; anchors
  re-grepped).
- Modify: `backend/db.py` (new `_MIGRATION_PEOPLE_DIRECTORY` = DDL + `_BACKFILL_DIRECTORY` +
  `_CHECK_DIRECTORY_BACKFILL`, append `(21, ...)` to `MIGRATIONS`, `DATA_TABLES`:
  insert `"directory_initials", "directory_people"` **before** `"projects"` (referrers before the
  referenced table, like `highlight_rules`), `"firm_people"` at the end), `backend/store.py` (protocol methods, `PROJECT_DATA_TABLES`,
  exceptions `PersonConflict`, `StalePerson`), `backend/pg_store.py`, `tests/fakes.py`
  (`InMemoryStore` + `_GENERATION_NEUTRAL`), `backend/local_db.py:57` (`COUNT_TABLES` += 
  `directory_people`, `firm_people`)
- Test: `tests/test_store_contract.py`

**Migration (expand-only; comment block above it like its neighbours; the comment says why the
`lock_timeout`: `REFERENCES projects(id)` takes SHARE ROW EXCLUSIVE on `projects`, which waits for
the old instance's `UPDATE projects` transactions (rescope / involvement hash / settings) and, with
`statement_timeout = 0` during `migrate`, would otherwise queue every later `projects` write behind
it with no limit; same rule as migration 17 (and 19 / 20 where they lock), small-batch R0-11):**
```sql
SET LOCAL lock_timeout = '5s';
CREATE TABLE directory_people (
    project_id      text NOT NULL REFERENCES projects(id),
    id              text NOT NULL CHECK (id ~ '^[0-9a-f]{12}$'),
    kind            text NOT NULL CHECK (kind IN ('member', 'outside_person', 'company')),
    member_user_key text,
    name            text,
    company         text,
    email           text,
    initials        text CHECK (initials = upper(initials)),
    inactive_at     timestamptz,
    inactive_by     text,
    version         int NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL,
    PRIMARY KEY (project_id, id),
    CHECK ((kind = 'member') = (member_user_key IS NOT NULL)),
    CHECK (kind = 'member' OR (name IS NOT NULL AND initials IS NOT NULL)),
    CHECK (kind <> 'member' OR (name IS NULL AND initials IS NULL AND email IS NULL)),
    CHECK ((inactive_at IS NULL) = (inactive_by IS NULL))
);
CREATE UNIQUE INDEX directory_people_member ON directory_people (project_id, member_user_key)
    WHERE member_user_key IS NOT NULL;
CREATE TABLE directory_initials (
    project_id  text NOT NULL,
    initials    text NOT NULL CHECK (initials = upper(initials) AND initials <> ''
                                     AND char_length(initials) <= 8),  -- companies up to 8 (converge r4.2)
    person_id   text NOT NULL,
    reserved_at timestamptz NOT NULL,
    reserved_by text NOT NULL,
    PRIMARY KEY (project_id, initials),
    FOREIGN KEY (project_id, person_id) REFERENCES directory_people (project_id, id)
);
CREATE TABLE firm_people (
    email      text PRIMARY KEY CHECK (email = lower(email)),
    entra_oid  text,
    left_at    timestamptz,
    left_by    text,
    version    int NOT NULL DEFAULT 1,
    updated_at timestamptz NOT NULL,
    updated_by text NOT NULL
);
CREATE INDEX firm_people_oid ON firm_people (entra_oid) WHERE entra_oid IS NOT NULL;
```
Data steps as separate constants (precedent: `_PIN_LEGACY_RECEIVED` / `_BACKFILL_CLOSED_RFIS`,
`db.py:491-546`, run directly by the migration-12 test), appended to the DDL string:
```sql
-- _BACKFILL_DIRECTORY (rerunnable): every member gets its directory row (deterministic id
-- = db.member_person_id(pid, key) = md5(pid || '/' || key)[:12]; the Python helper and this SQL
-- must agree, drift-guard test), every member initials a reservation
INSERT INTO directory_people (project_id, id, kind, member_user_key,
                              created_at, created_by, updated_at, updated_by)
SELECT project_id, substr(md5(project_id || '/' || user_key), 1, 12), 'member', user_key,
       added_at, added_by, now(), 'migration-21'
FROM project_members
ON CONFLICT DO NOTHING;
INSERT INTO directory_initials (project_id, initials, person_id, reserved_at, reserved_by)
SELECT m.project_id, upper(m.initials), d.id, now(), 'migration-21'
FROM project_members m JOIN directory_people d
  ON d.project_id = m.project_id AND d.member_user_key = m.user_key
WHERE m.initials IS NOT NULL AND m.initials <> ''
ON CONFLICT DO NOTHING;
-- _CHECK_DIRECTORY_BACKFILL: ON CONFLICT must never hide a member (md5 prefix collision) or a
-- reservation held by someone else: fail the migration loudly instead (its transaction rolls back,
-- DbState retries and logs)
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM project_members m WHERE NOT EXISTS (SELECT 1 FROM directory_people d
               WHERE d.project_id = m.project_id AND d.member_user_key = m.user_key))
     OR EXISTS (SELECT 1 FROM project_members m
               JOIN directory_people d ON d.project_id = m.project_id AND d.member_user_key = m.user_key
               JOIN directory_initials i ON i.project_id = m.project_id AND i.initials = upper(m.initials)
               WHERE m.initials IS NOT NULL AND m.initials <> '' AND i.person_id <> d.id)
  THEN RAISE EXCEPTION 'migration 21: directory backfill incomplete'; END IF;
END $$;
```
(Member names/initials are **not** copied: `project_members` stays their single source **(call)**, so
every existing member code path, `_Authors` and `projects_cli` keep reading one place. Outside people
and companies hold theirs in `directory_people`.)

**Interfaces (Produces, Store protocol; every write audited in the same transaction, under
`_lock_initials` (`pg_store.py:789`) when it touches initials, `version` compare-and-set):**
- `list_directory(pid) -> list[dict]`: every person, every status, sorted by `people_directory.sort_key`;
  dict keys `id, kind, name, initials, company, email, memberEmail, role, signIn, status,
  inactiveAt, inactiveBy, leftAt, version, initialsHistory` (members: `name/initials/role` from
  `project_members` via join, `memberEmail = user_key`; `status` from `inactive_at` + `firm_people`;
  `initialsHistory` = the person's other reserved initials, `initialsConflict` (bool, see heal),
  `memberRowMissing` (bool)). First heals, **under `_lock_initials`** (the GET takes the advisory xact
  lock only when the cheap check "member without row / member initials without own reservation" finds
  work, so normal reads stay lock-free): inserts the missing directory row for any member without one
  (`_ensure_member_rows`, shared with Task 3) and missing reservations for member initials with
  `ON CONFLICT (project_id, initials) DO NOTHING RETURNING initials`; every expected reservation not
  returned and not already the member's own is an **initials clash** (an old instance gave a member
  initials an outside person / company holds; old code checks members only, `pg_store.py:795-812`):
  logged at WARNING (project, both labels), and both rows carry `initialsConflict: true`, shown on the
  setup page ("ES is used by two people; change one") - never dropped quietly. A `kind = 'member'`
  directory row whose `project_members` row is gone (old code's hard `remove_member` during a rollback
  window) is listed as `name: null`, label "Former member (no name on file)", `status: "inactive"`,
  `memberRowMissing: true`, with a WARNING log; never dropped from the list (LEFT JOIN, not JOIN).
- `add_directory_person(pid, kind, *, name, company=None, email=None, initials=None, by,
  confirm_duplicate=False) -> dict`: kind `outside_person|company`; initials via `pick_initials` with
  `taken` = every reserved initials of the project (read under the lock); inserts person + reservation;
  same folded name + company already present -> `PersonConflict("person_exists", existing)` unless
  `confirm_duplicate`; > `MAX_PEOPLE_PER_PROJECT` -> `PersonConflict("directory_full")`; audit
  `person_added {kind, name, initials, company}` (no email in audit **(call)**: audit detail is shown to
  PMs; the email is not needed to explain the change).
- `update_directory_person(pid, person_id, *, expected_version, name=None, company=None, email=None,
  by) -> dict` (outside/company only; members -> `PersonConflict("member_fields_in_members")`);
  `StalePerson(current)` on version mismatch; audit `person_updated {before, after}` (changed keys only).
- `set_directory_initials(pid, person_id, initials, *, expected_version, by) -> dict` (outside/company;
  members keep using `set_member_initials`; checked by kind: company `check_company_initials` 1-8,
  outside person `check_initials` 1-4, converge r4.2): reserved by another person -> `ValueError(INITIALS_TAKEN)`
  carrying the holder's label; own old reservation reused; new value reserved; audit
  `person_initials_set {person, from, to}`.
- `set_directory_active(pid, person_id, active: bool, *, expected_version, by) -> dict`: sets/clears
  `inactive_at/by`, bumps version; audit `person_inactivated` / `person_reactivated {person, kind,
  name/email}`; no-op when already in that state (no audit, returns current).
- `directory_person(pid, person_id) -> dict | None` (one row; for value validation).
- `directory_labels(pid, ids: Iterable[str]) -> dict[str, dict]` (`{id: {label, initials, status}}`,
  one query; used by the overlay).
- `set_firm_left(email, left: bool, *, expected_version: int | None, by) -> dict` (upsert by email;
  copies `entra_oid` from any `project_members` row with that `user_key`; audit with
  `project_id NULL` `firm_person_left` / `firm_person_returned {email}`).
- `list_firm_people() -> list[dict]` (`email, name (any member display_name), leftAt, leftBy,
  version, projects: [{id, name}]`).

- [ ] **Step 1: Write failing contract tests** (both stores):
  `test_migration_21_is_additive` (word scan as the neighbours; `db._BACKFILL_DIRECTORY in sql`,
  `db._CHECK_DIRECTORY_BACKFILL in sql`, `"directory_people" in PROJECT_DATA_TABLES`,
  `DATA_TABLES.index("directory_initials") < DATA_TABLES.index("directory_people") <
  DATA_TABLES.index("projects")`),
  `test_migration_21_sets_lock_timeout` (shape: `db._MIGRATION_PEOPLE_DIRECTORY.lstrip()` starts
  with `SET LOCAL lock_timeout = '5s';`, and the `(21, ...)` entry of `db.MIGRATIONS` is that
  string, so the data steps appended to it run under the same limit),
  `test_migration_21_objects_exist` (Postgres only: `to_regclass('directory_people')`,
  `to_regclass('directory_initials')`, `to_regclass('firm_people')`,
  `to_regclass('directory_people_member')`, `to_regclass('firm_people_oid')` all non-null, and
  `SELECT 1 FROM schema_migrations WHERE version = 21`; catches a migration skipped because a local
  database already recorded 21 for something else),
  `test_migration_21_backfill_directory` (pattern of `_migrate_12`, `test_store_contract.py:3853`:
  Postgres deletes the directory rows, inserts members with initials, executes `db._BACKFILL_DIRECTORY`
  then `db._CHECK_DIRECTORY_BACKFILL` directly; the fake gets `_migrate_21()` doing the same; asserts
  directory row count == member count, reservation count == members with initials, a rerun adds
  nothing; Postgres-only: a planted foreign reservation on a member's initials makes the check
  `RAISE`), `test_member_person_id_matches_sql_md5` (drift guard),
  `test_list_directory_heals_member_without_row`, `test_heal_reports_initials_clash` (member row with
  initials "ES" inserted behind the store's back while an outside person holds "ES": both listed,
  both `initialsConflict`, nothing dropped), `test_list_directory_keeps_member_without_member_row`
  (delete the `project_members` row behind the store's back: still listed as "Former member (no name
  on file)", inactive), `test_list_audit_firm_rows` (`list_audit(None)` = rows with NULL project),
  `test_add_outside_person_and_company_default_initials`,
  `test_initials_reserved_across_kinds_and_time` (member ES; outside "Eric Snow" gets "ESN"/... never ES;
  member changes ES -> ESI; another person typing ES -> `initials_taken`; the member can take ES back),
  `test_concurrent_adds_get_distinct_initials` (Postgres: two threads add "Eleanor Siow"/"Eric Song",
  barrier before commit; both succeed, initials differ),
  `test_add_duplicate_name_needs_confirm`, `test_update_person_stale_version`,
  `test_set_directory_active_round_trip_audited`, `test_inactive_person_keeps_initials_reserved`,
  `test_directory_writes_do_not_move_view_generation` (pattern of
  `test_view_generation_moves_on_view_input_writes_only`),
  `test_list_directory_shape_has_no_raw_ids_except_person_id`,
  `test_set_firm_left_audited_with_null_project`, `test_list_firm_people_lists_projects`,
  `test_directory_labels_one_query`, `test_unregister_existing_refuses_with_directory_people`;
  bump every full-list `list(range(1, 21))` to `list(range(1, 22))` (find them with
  `grep -n 'list(range(1, ' tests/test_store_contract.py`; the `[:9] == list(range(1, 10))` prefix
  check stays; never edit by cited line number).
  Scratch-database lock test in `tests/test_migration_21_lock.py` (`with make_scratch_db(20, "m21") as
  pool:` imported from small-batch's shared `tests/scratch_db.py`, which migrates to 20, names the
  database from `PG_TEST_DB` + suffix, skips with a reason without CREATEDB and drops it afterwards; no
  copied fixture, no fixed database name): `test_migration_21_waits_at_most_lock_timeout`:
  connection A opens a transaction holding `LOCK projects IN ROW EXCLUSIVE MODE`; on B,
  `with conn.transaction(): conn.execute(db._MIGRATION_PEOPLE_DIRECTORY)` raises
  `psycopg.errors.LockNotAvailable` within ~6 s; afterwards `to_regclass('directory_people')`,
  `to_regclass('directory_initials')` and `to_regclass('firm_people')` are all null and
  `schema_migrations` has no 21 (nothing left behind). Mark `timing` if it proves flaky.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -k "directory or initials or firm" -n auto -q` -> FAIL.
- [ ] **Step 3: Implement** migration, protocol (docstrings state the rules above), Postgres store, fake
  (`_GENERATION_NEUTRAL` += `add_directory_person, update_directory_person, set_directory_initials,
  set_directory_active, set_firm_left, list_directory, directory_person, directory_labels,
  list_firm_people`), `unregister_existing` refusal ("project has people"), `PROJECT_DATA_TABLES` +=
  `directory_initials, directory_people` (in that order), `DATA_TABLES` as in Files (before
  `projects`; `firm_people` at the end); `list_audit(None, limit)` -> `WHERE project_id IS NULL`.
- [ ] **Step 4: Run** fast suite green; Postgres: `ENV_FILE=<main checkout>/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_store_contract.py
  tests/test_migrations_lint.py tests/test_db.py tests/test_migration_21_lock.py -rs` (no `-n`)
  green, no `db` test skipped.
- [ ] **Step 5: Commit** `feat(people): migration 21 and directory store`.

**What can go wrong**
- *Migration number clash / skipped migration:* number 21, Step 0 gate checks 20 is the
  last; `test_migration_21_objects_exist` catches a skip on any database that recorded 21 earlier.
  Recovery: recreate the local databases (Global Constraints).
- *Deploy blocked by a long `projects` transaction on the old instance:* `lock_timeout = '5s'`; the
  attempt fails as a whole (its transaction rolls back, no table left), `DbState` logs and retries,
  the old instance keeps serving, and no `projects` write queues behind the migration for longer
  than 5 s.
- *md5 id collision in the backfill* (two members of one project with the same 12-hex prefix): the PK
  makes the migration fail loudly, inside its own transaction (nothing half-applied, app keeps the
  old schema and `DbState` retries). Probability ~n²/2^49; accept, and the test asserts the backfill
  count equals the member count.
- *Existing duplicate initials across members?* Impossible (unique index from migration 7), so the
  reservation backfill cannot conflict. Case variants are folded by `upper()` in both.
- *Old app instance during the deploy* (Azure restarts in place; a request can still hit the old
  process after the migration ran): it may add a member without a directory row or give initials
  without a reservation (or initials an outside person holds). `list_directory` heals and reports
  clashes; every member write path and sign-in (`_derive_initials`, `set_member_initials`,
  `upsert_member`, Task 3) first ensures the member's directory row, so the reservation FK can never
  break sign-in. Old code never deletes reservations.
- *Random ids* (`secrets.token_hex(6)`): retry once on `UniqueViolation` of the PK, then raise
  (500, logged) - never silently reuse.
- *Lock order deadlock:* initials lock (advisory, class 3) first, then row locks - the same order the
  member code uses (`pg_store.py:789-791`); new methods document and follow it; a contract test runs a
  member initials change and a directory add concurrently.
- *Statement timeout on big directories:* `list_directory` is one join over <= 2000 rows + one
  `firm_people` lookup; index on `(project_id, member_user_key)`; speed checked in Task 4.
- *Local refresh* (`scripts/local_db_refresh.py`) copies `firm_people` into `cadocmgr_dev`: that is the
  local database on the user's machine, not git - consistent with "employment status not in git".
  Noted in `docs/runbooks/local-db.md` (Task 10).

#### [Superseded] Task 3: Member lifecycle on the directory (hot files, part 2; after Task 2)

**Files:**
- Modify: `backend/pg_store.py` (`_member_view` `:247`, `upsert_member` `:827`, `_derive_initials`
  `:795`, `set_member_initials` `:860`, `remove_member` `:895`, `member_role` `:906`, `memberships`
  `:937`), `backend/store.py` (protocol `:1850-1893`), `tests/fakes.py` (`:600-700`),
  `backend/api_deps.py:97-121`, `backend/app.py` (`/api/me` `:705`, `/api/projects` `:710`,
  `require_admin` users), `backend/app_admin.py` (`require_firm_viewer` builds on
  `require_active_user`), `backend/auth.py` (no change; `User` stays env-based)
- Test: `tests/test_store_contract.py`, `tests/test_app.py`

**Interfaces:**
- `list_members` adds keys (never removes): `personId`, `projectStatus` (`active|inactive|former`),
  `signIn` (`signed_in|invited`); `status` ("Active"/"Invited") kept for the old bundle.
- `upsert_member`: new member -> also inserts its `directory_people` row (+ reservation when
  initials are derived) in the same transaction. Existing **inactive** member -> raises
  `PersonConflict("person_inactive", member)` unless `reactivate=True` (then reactivates, audited
  `person_reactivated`, and applies the role). Role change of an inactive member refused the same way.
  Email of a firm-`former` person -> `PersonConflict("person_former")` (Admin must un-mark first).
- `_ensure_member_rows(conn, pid, key=None)` (caller holds `_lock_initials`): `INSERT INTO
  directory_people (...member row, id = member_person_id(pid, key)...) SELECT ... FROM project_members
  ... ON CONFLICT DO NOTHING` for that member (or every member when `key is None`, the heal). Called
  first by `_derive_initials`, `set_member_initials` and `upsert_member` (existing member), so a member
  added by an old app instance after migration 21 never hits the `directory_initials` FK.
- `_derive_initials`: `_ensure_member_rows` first; `taken` = every `directory_initials` of the project
  held by another person (plus other members' `initials`, for rows not yet healed); writes
  `project_members.initials` and the reservation.
- `set_member_initials`: conflict check against `directory_initials` (another person) instead of
  members only; own old reservation allowed; reserves the new value. `INITIALS_TAKEN` error gains the
  holder's label for PMs (`ValueError(INITIALS_TAKEN, holder_label)`; the route words it).
- `remove_member(pid, email, by)` -> **marks inactive** (`set_directory_active(..., False)`), returns
  True when the member exists (already inactive -> True, nothing written). Audit
  `person_inactivated` (plus the old `member_removed` action is **not** written any more). The
  `project_members` row stays.
- `member_access(pid, oid, emails, display_name="") -> tuple[str | None, bool]` = `(role, left)`:
  role is `None` when the matched member's directory row is inactive or the person is firm-left;
  `left` = any `firm_people` row with `left_at` set matches `emails` or `oid`. `left` is computed
  **independently of the member match** (converge r1): today's `member_role` returns early when no
  `project_members` row matches (`pg_store.py` `if row is None: return None`), so a non-member env
  Admin/Principal would never see `left`. **One round trip**: one statement whose outer `SELECT` holds
  the scalar `EXISTS` left subquery and reads the member through a `LEFT JOIN LATERAL` (the existing
  member match + `NOT EXISTS` inactive, `LIMIT 1`), so a non-member gets `(None, left)`; the
  name/oid fill branch keeps its current extra writes. `member_role` stays as a thin wrapper
  (`member_access(...)[0]`) for other callers.
- `memberships(oid, emails)` skips inactive memberships; new `firm_left(oid, emails) -> bool`.
- `api_deps.project_access`: `role, left = store.member_access(...)`; `left` -> `NotFound()` for
  everyone, env Admins/Principals included **(call: "left the company = no sign-in anywhere")**.
  Inactive (not left) only removes the **project role**: `resolve_access` is unchanged, so an env
  Principal marked inactive keeps `Access("principal", False)` = view/export and an env Admin keeps
  everything. The mark-inactive confirm says so for firm roles ("Still sees this project as a firm
  Principal").
- `/api/projects`: `firm_left` -> `{"projects": [], "left": true}`; `/api/me` adds `"left": bool`;
  `require_admin` refuses a left Admin (403 `left_company`). Firm routes (Task 4) use `require_admin`.
- **One shared left check (converge r2):** new `api_deps.require_active_user` = `require_user` +
  `store.firm_left(user.oid, user_emails(user))` -> 403 `left_company`. `require_admin` **and** the admin
  portal's `require_firm_viewer` (stage 5, `app_admin.py`: `require_user` + `is_admin or is_principal`)
  both build on it, so a left env Admin / Principal loses `GET /api/admin/overview`,
  `/api/admin/responses` and every other `/api/admin/*` and `/api/firm/*` route. `auth.User.is_admin` /
  `is_principal` stay env-only (`auth.py:86-88`); `/api/me` reports `isAdmin: false`,
  `isPrincipal: false`, `left: true` for a left user so the UI hides the Admin entry. **Step 0 grep**
  (on the rebased branch): `grep -n "is_admin or\|is_principal\|require_admin\|require_firm_viewer\|Depends(require_user)" backend/*.py`;
  every firm-level dependency found (any route that grants on `is_admin` / `is_principal` outside
  `project_access`) is switched to build on `require_active_user`; the list is recorded in the commit
  message. A firm dependency added later must use it (Review Focus 2).
- **Sign-in derivation is audited (converge r2):** `member_access`'s name-fill branch (today
  `member_role`, `pg_store.py:906-935`: `UPDATE ... display_name` then `_derive_initials`, no audit
  row) writes `member_name_filled` `{email, nameSet: true, initials}` (by = the member's own key) in the
  same transaction, like `_fill_name`; the reservation it now writes is the primary record, the audit row
  closes the recovery gap for later deletes. `remove_member` is no longer a delete, and the
  `person_inactivated` audit detail carries `initials`.

- [ ] **Step 1: Failing tests:** contract `test_remove_member_marks_inactive_keeps_row_and_initials`
  (replaces `test_remove_member` at `test_store_contract.py:1902`: list_members still lists them with
  `projectStatus == "inactive"`, audit `person_inactivated`), `test_inactive_member_has_no_role`,
  `test_former_member_has_no_role_anywhere`, `test_upsert_inactive_member_needs_reactivate`,
  `test_upsert_former_email_refused`, `test_member_initials_check_uses_reservations`,
  `test_sign_in_derived_initials_skip_reserved` (outside person holds "ES"; member Eleanor Siow signs in
  -> "ESI"), `test_sign_in_derives_initials_for_member_without_directory_row` (delete the member's directory row
  behind the store's back, call `member_access` with a display name: role returned, a reservation
  written, no FK error), `test_set_member_initials_without_directory_row`,
  `test_inactive_principal_member_keeps_firm_view_export`, `test_inactive_admin_member_keeps_admin`
  (both `test_app.py`, env-role users),
  `test_member_access_single_query` (Postgres: count statements via a psycopg
  `conn.add_notice_handler`-free approach: wrap the pool's connection `execute` in the test, matched
  member by oid -> exactly 1 statement), `test_memberships_skip_inactive`,
  `test_member_access_and_firm_left_do_not_move_view_generation` (fake and Postgres: read
  `view_generation`, call `member_access` (matched member, no name fill) and `firm_left`, read it
  again: unchanged; on the fake this fails unless both are in `_GENERATION_NEUTRAL`, because the
  fake bumps the generation on every public method not listed there and not named `get_*` /
  `list_*`, and `member_access` runs through `project_access` on **every** request);
  contract `test_member_access_nonmember_left_returns_none_true` (both stores: no `project_members`
  row, `firm_people.left_at` set -> `(None, True)`; not left -> `(None, False)`);
  app `test_left_nonmember_admin_gets_404_on_project_routes` and
  `test_left_nonmember_principal_gets_404` (env role, no `project_members` row, firm left mark set:
  `GET /api/projects/{pid}/views` and an Admin write route -> 404);
  app `test_inactive_member_gets_404_next_request`, `test_left_admin_gets_no_projects`,
  `test_left_user_me_reports_left`, `test_left_admin_cannot_create_project`;
  app `test_left_firm_user_refused_on_firm_routes` (converge r2; parametrized over every `/api/admin/*`
  and `/api/firm/*` route found by iterating `app.routes` (so a new route is covered automatically) x
  {left env Admin, left env Principal}: each -> 403 `left_company`; the same users not left keep
  their current status codes), `test_left_admin_me_hides_admin` (`/api/me` -> `isAdmin: false`,
  `isPrincipal: false`, `left: true`); contract `test_sign_in_name_fill_audits_initials`
  (`member_access` with a display name for a nameless invited member -> one `member_name_filled` row
  with the derived initials; a second call writes none).
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py tests/test_app.py -k "member or left or inactive" -n auto -q` -> FAIL.
- [ ] **Step 3: Implement.** In `tests/fakes.py` add `"member_access"` and `"firm_left"` to
  `_GENERATION_NEUTRAL` next to `"member_role"` and `"memberships"` (find it with
  `grep -n "_GENERATION_NEUTRAL = " tests/fakes.py`). Update every existing test that asserted
  deletion (grep `member_removed`, `remove_member`, `test_app.py:1222`).
- [ ] **Step 4: Run** fast suite green; `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_store_contract.py tests/test_app.py -rs`
  (no `-n`). Timing, on its own: `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_store_contract.py -m timing -k
  member_access -rs` (`test_member_access_under_3ms_p95`, 500 members, real index) - `project_access`
  is on every request. A skipped `db` / `timing` test in either run fails the step (PG run rule).
- [ ] **Step 5: Commit** `feat(people): mark inactive instead of removing; left-company access`.

**What can go wrong**
- *Lockout of the whole firm:* an Admin marks themself left -> refused in the route (Task 4,
  `cannot_mark_self`); a PM marks themself inactive -> refused unless they are an Admin
  (`cannot_mark_self`); the last active PM: the UI warns (counts `projectStatus == "active"` PMs only),
  the server allows it (Admins can always manage) - same policy as today's demote.
- *Env Admin marked left by another Admin* loses everything immediately: intended; the confirm dialog
  (Task 8) says "They lose access to every project now". Recovery: any other Admin un-marks; if none,
  the operator removes the row with read-write `psql` (runbook line in Task 10).
- *A member signed in through an alias email* (`user_emails` returns several): `firm_left` matches any
  of them and the oid; marking by the member's `user_key` copies `entra_oid`, so a later alias still
  matches by oid.
- *Rollback to the previous app version* after this deploy: old code's `remove_member` would DELETE
  `project_members` again - but the directory row and reservation stay (FK is on `directory_people`, not
  `project_members`), so initials stay reserved; inactive members would regain access on old code
  (old `member_role` ignores `inactive_at`). Old code's hard `remove_member` during the rollback window
  deletes `project_members` rows, leaving member directory rows without a name: after re-deploy
  `list_directory` shows them as "Former member (no name on file)" (inactive, WARNING), never drops
  them, and the PM can re-add the email (reactivates the same deterministic directory id). Documented
  in the release notes: rollback re-grants access to inactive members and may orphan names until
  re-deploy; acceptable for a short rollback, listed in Q4.
- *Removed-before-this-release members* (deleted rows, e.g. UCSF's NR, JP) have no row to mark:
  re-add them through `people_cli import` (Task 6) as inactive members. **The import file is the only
  reliable source of their initials** (converge r2): a member invited without a name got initials at
  sign-in (`member_role` fill branch), which wrote no audit row, and `member_removed` never recorded
  initials, so the audit log often has none. `reserve-from-audit` lists such members as "initials
  unknown" (exit 1) and never guesses; Task 10 Step 6 (you) supplies them in the file.
- *Audit action rename* (`member_removed` -> `person_inactivated`): audit list readers in the UI word
  unknown actions generically? Check `frontend/src/lib/setup.js` audit wording in Task 8; add the new
  actions.

#### [Superseded] Task 4: Directory and firm routes (`backend/app_people.py`)

**Files:**
- Create: `backend/app_people.py` (`add_people_routes(app)`, same shape as `app_fields.py`)
- Modify: `backend/app.py` (register; `DELETE /members/{email}` `:941-946` keeps its path, now
  "mark inactive", returns `{"removed": true, "inactive": true}`; `POST /members` body gains
  `reactivate: bool = False`; `PersonConflict` -> 409 `{error, person: {label, status}}`),
  `backend/runtime.py:356-357` (`_NO_PREWARM`: append `|people(/.*)?|members(/.*)?` to the regex as
  it stands after small-batch + internal-columns; do not restate the literal)
- Test: `tests/test_app_people.py`, route table in `tests/test_app.py:207-230`

**Routes** (`/api/projects/{pid}/...` unless noted):
- `GET /people` (`view`) -> `{people: [...], canSeeInactive: bool}`: every person, every status (so
  values of inactive people can be named everywhere); `email` / `memberEmail` only when the caller has
  `manage_members`; `role` only for `manage_members`; never `inactiveBy` for others.
  `Cache-Control: no-store`.
- `POST /people` (`manage_members`) `{kind, name, company?, email?, initials?, confirmDuplicate?}` ->
  201 person; 409 `person_exists` (+ existing label) / `initials_taken` (+ holder label) /
  `directory_full`; 400 `<PersonInputError.code>`.
- `PATCH /people/{id}` (`manage_members`) `{version, name?, company?, email?, initials?}` -> person;
  409 `stale_person` + current.
- `POST /people/{id}/inactive` and `/active` (`manage_members`) `{version}` -> person. Members: same
  effect as `DELETE /members/{email}` / reactivate; self -> 400 `cannot_mark_self` unless Admin.
- `GET /api/firm/people` (Admin, `require_admin`) -> `{people: [...]}` (`list_firm_people`).
- `POST /api/firm/people/left` (Admin) `{email, left: bool, version?}` -> row; self -> 400
  `cannot_mark_self`; unknown email allowed (pre-marking someone not yet a member) **(call)**.
- No `GET /api/firm/audit` (converge r1): firm-level events (`firm_person_left` /
  `firm_person_returned`, `project_id IS NULL`) are read through the admin portal's existing
  `search_audit(firm_only=True)` route (built at stage 5); the firm people sheet (Task 8) shows its
  last 20 rows under "Recent changes".

- [ ] **Step 1: Failing tests:** `test_people_route_permissions` (route table rows: GET `view`, writes
  `manage_members`, firm routes Admin only), `test_people_list_hides_emails_from_staff`,
  `test_people_list_includes_inactive_and_former_with_status`, `test_add_outside_person_201_audited`,
  `test_add_company_initials_default_label`, `test_initials_taken_409_names_holder`,
  `test_patch_person_stale_409`, `test_mark_member_inactive_via_people_route`,
  `test_delete_member_route_marks_inactive`, `test_cannot_mark_self_inactive_unless_admin`,
  `test_add_member_inactive_409_then_reactivate`, `test_firm_left_admin_only_and_not_self`,
  `test_people_writes_do_not_kick_prewarm` (parametrized over **every** new write path: `people`,
  `people/{id}`, `people/{id}/inactive`, `people/{id}/active`, `members`, `members/{email}`, plus
  asserting small-batch's `views/v/seen/undo` and the internal-values route still match `_NO_PREWARM`),
  `test_firm_left_event_in_admin_firm_audit` (a left mark shows in the admin portal's firm-only audit
  search),
  `test_people_list_no_store_header`,
  `test_people_list_300_people_under_50ms` (`timing`).
- [ ] **Step 2: Run** `poetry run pytest tests/test_app_people.py -q` -> FAIL.
- [ ] **Step 3: Implement.** Pydantic bodies with explicit max lengths (`Field(max_length=...)`) so
  oversize input is a 422 before the store.
- [ ] **Step 4: Run** fast suite green; `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  PG_TEST_DB=cadocmgr_test_people poetry run pytest tests/test_app_people.py -rs` and the timing test
  on its own (same prefix, `-m timing -k people_list -rs`); no skipped `db` / `timing` test.
- [ ] **Step 5: Commit** `feat(people): directory and firm routes`.

**What can go wrong**
- *Information leak:* Staff seeing member emails or who deactivated whom: shape test per role.
- *Enumeration of firm staff* via `POST /api/firm/people/left` with arbitrary emails: Admin only.
- *Prewarm storm:* without the `_NO_PREWARM` entry every people edit would kick the view pre-warm
  (`runtime.py:362` `PrewarmOnWrite`); tested.
- *Old bundle:* the old PeopleSection shows "removed" toast but the person is still listed on reload
  (now with "Inactive"): acceptable and honest; the new bundle ships in the same deploy.

#### [Superseded] Task 6: People CLI (`backend/people_cli.py`)

**Files:** Create `backend/people_cli.py`; Test `tests/test_people_cli.py`.
**Commands** (run from repo root; local DB unless `ENV_FILE=.env.production PG_ALLOW_REMOTE=1` with the
user's OK):
- `python -m backend.people_cli list --project <id> [--all]` (active by default; prints kind, label,
  status; emails only with `--emails`).
- `python -m backend.people_cli import --project <id> --file backups/people-<project>.json [--confirm]
  [--by <upn>]`: file (git-ignored `backups/`) = `{"members": [{email, name, role, initials?, inactive?}],
  "outside": [{name, company?, email?, initials?, inactive?}], "companies": [{label, initials?,
  inactive?}], "firmLeft": [email...]}`. Without `--confirm`: prints every row as `add|exists|
  reactivate?|conflict: initials NR held by ...` and exits 1 on any conflict; with it: one transaction
  per row (idempotent: existing same-name+kind rows are matched, never duplicated), prints every
  skipped row, exits 1 when any row was skipped. Members are added as inactive members when
  `inactive: true` (UCSF NR, JP) - they get directory rows and reserved initials but no access.
- `python -m backend.people_cli reserve-from-audit --project <id> [--confirm]`: lists initials from
  `member_added` / `member_initials_set` / `member_name_filled` audit entries of members no longer in
  `project_members` (deleted before this release) and, with `--confirm`, re-adds them as inactive
  members with those initials (conflicts printed, exit 1). **Converge r2:** it lists **every** deleted
  member it finds (emails in `member_added` / `member_removed` / `role_changed` / `member_name_filled`
  audit rows with no `project_members` row), one line each: `NR <email>: initials JP (from
  member_initials_set 2026-..)` or `<email>: initials unknown (derived at sign-in, never audited):
  supply them in the import file`. Exits 1 while any is unknown (even with `--confirm`, after writing
  the known ones); never guesses initials from the name.
- `python -m backend.people_cli firm-left --email <e> [--undo] [--confirm] [--by <upn>]`.
- Exit 2: unknown project / unreadable file.

- [ ] **Step 1: Failing tests** (fake store): `test_import_dry_run_reports_and_writes_nothing`,
  `test_import_confirm_idempotent`, `test_import_conflict_exit_1_lists_rows`,
  `test_import_inactive_member_has_no_access`, `test_reserve_from_audit_finds_deleted_members`,
  `test_reserve_from_audit_reports_sign_in_derived_initials_unknown` (member added by email without a
  name, then `member_role` fill as before this release (audit row deleted from the fake to model the
  old path), then deleted: listed as "initials unknown", exit 1, nothing written for it),
  `test_firm_left_cli_audited`, `test_unknown_project_exit_2`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_people_cli.py -q` -> FAIL. **Step 3: Implement.**
- [ ] **Step 4: Run** fast suite green. **Step 5: Commit** `feat(people): people CLI (import, audit reservations, firm-left)`.

**What can go wrong**
- *Employment status leaking into git:* the file lives in `backups/` (ignored, `.gitignore:219`); the CLI
  refuses a `--file` path inside a git-tracked folder other than `backups/` (check `git check-ignore`;
  if git is unavailable, warn) **(call)**.
- *Running against live by accident:* standard Settings guard (`PG_ALLOW_REMOTE`), and the CLI prints
  the database host before `--confirm` writes.

#### [Superseded] Task 8: Project setup - People section (directory, mark inactive, outside people, companies)

**Files:** Modify `frontend/src/components/setup/PeopleSection.jsx`, `frontend/src/lib/setup.js`
(`isLastPm` counts `projectStatus === "active"` only; `roleChangeWarnings`; error words for
`person_inactive`, `person_former`, `person_exists`, `initials_taken` (with holder), `cannot_mark_self`,
`directory_full`, audit action words `person_*`, `firm_person_*`, `inactive_person_assigned`);
Create `frontend/src/components/setup/AddPersonDialog.jsx`, `frontend/src/components/setup/PersonRowMenu.jsx`;
Tests `peopleSection.render.test.jsx` (update), `addPersonDialog.render.test.jsx`, `setup.test.js`.
**Invoke impeccable + taste skills before writing JSX.**

**UI (see the UI/UX pass below for the wording):**
- One list, three filters as a segmented control: **Active** (default) · **Inactive & former** ·
  **All**; counts in each. Kind shown as a quiet text tag ("Member · PM", "Outside · Arup", "Company").
- Member sign-in badge: "Invited" stays; the old green "Active" badge becomes no badge (signed-in is
  the normal case) **(call: "Active" now means "on this project")**.
- Row action menu (kebab) replaces the trash icon: "Mark inactive on this project" / "Make active
  again"; Admins also "Left the company…" / "Back at the company". Members: "Change role" stays inline.
- "Add person" button opens a dialog with a kind switch: **NYA staff member** (today's form: email,
  name, role) · **Outside person** (name, company, email optional) · **Company or group** (label,
  initials). Initials field pre-filled with the server's proposal (computed client-side with the same
  rules, the server has the last word); the field accepts up to 8 letters for a company, 4 otherwise
  (converge r4.2; vitest `company initials accept eight letters`, "SCHUFF" proposed for label
  "SCHUFF"); editing shows "Reserved for <label>" inline when taken.
- Mark-inactive confirm: "<Name> loses access to this project now. Their name and initials stay on
  every RFI they're assigned to; initials <ES> stay reserved for them. You can make them active again
  any time." Last-active-PM and self warnings as today.
- Left-the-company confirm (Admin): lists the projects affected; "They can't sign in to any project or
  be assigned anywhere. History keeps their name."
- **Old API during the deploy** (`usePeople().oldServer`, Task 7): the section lists the members
  from `GET /members` (never blank, never an error box), with a quiet note "People is being
  updated. Reload in a minute to manage outside people and inactive members."; the filters, "Add
  person" kinds other than staff member, the row menu and every directory write are hidden (the old
  API has no such routes); today's add-member form and role change keep working against the old
  routes. No `DELETE /members` from the new bundle (mark inactive needs the new API).

- [x] **Step 1: Failing tests:** filters + counts; Remove button gone, menu shows Mark inactive;
  mark-inactive calls `POST /people/{id}/inactive` with version and the row moves to "Inactive &
  former"; add outside person / company flows; initials taken shows holder; Admin-only firm actions;
  last-active-PM warning ignores inactive PMs; adding an inactive member's email offers "Make active
  again" (409 `person_inactive`); `old API (404 on /people) still lists members` (members shown,
  the "being updated" note, no row menu, no outside/company kinds, no error box).
- [ ] **Step 2: Run** `npx vitest run src/components/setup src/lib` -> FAIL. **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` green.
- [ ] **Step 5: Commit** `feat(people): directory in Project setup; mark inactive replaces remove`.

**What can go wrong**
- *PM marks the wrong person:* reversible in one click from the "Inactive & former" filter; toast has
  "Undo" (calls `/active` with the new version).
- *Long directories (hundreds of outside people):* list virtualised only if > 200 rows; search box on
  top (same `searchKey`).
- *Mobile/narrow:* the dialog stacks fields; menu items stay text (no icon-only actions).

#### [Superseded] Task 10: Docs, release checks

**Files:** `CLAUDE.md` (Architecture: `people_directory.py`, `app_people.py`, `people_cli.py`; Key
Concepts "People directory": kinds, statuses, reservations, firm-left, Person columns; CLIs list; the
"`people` = ACC names, `directory_people` = NYA directory" distinction), `docs/TODO.md` (Goal 1 items
"Internal assignee" and "People active/inactive" -> done once merged; NR/JP import step under "(you)"),
`docs/runbooks/local-db.md` (`firm_people` copied to the local DB), the spec's status line, a short
release note (rollback re-grants inactive members until re-deploy; how to un-mark a left Admin with
`psql`).

- [ ] **Step 1:** Update docs.
- [ ] **Step 2:** Full Postgres suite in the background (`cadocmgr_test_people`, inline variables, no `-n`) while one Codex + one Claude
  whole-branch review run in parallel; one fix round (second only for blocker/major).
- [ ] **Step 3:** Browser check locally (`poetry run python -m backend.main` + `npm run dev`, dev auth):
  add outside person + company, mark a member inactive and sign in as them (dev auth override), create
  "Engr" Person column, assign a two-person team (keyboard and mouse, make lead), export (Excel and
  INC 3 log: "Engr" initials, a differing response tag named in the warning), check the Engr tally
  strip filters the table and its "NYA status" line counts and filters (a sent-back RFI past its due
  date shows as overdue); convert two view-scope Text "Engr" columns (INC 2 + INC 3) into one
  (Task 5b; skipped only in its "together" case, see its header), then export the INC 3 log: an
  unmatched RFI ("JB w/ XQ") shows its old text with the row note and is named in the warning
  (converge r4.1); open the response dashboard: "Open RFIs per engineer" table and its Excel sheet,
  the picker with a second project-scope Person column, the "Add a project-wide Person column"
  prompt for a PM before any Person column exists, no stage-6 placeholder line (Task 9c);
  with the API stopped mid-check (or `/people` blocked in devtools), the setup page still lists
  members with the "being updated" note.
- [ ] **Step 4:** Commit `docs(people): CLAUDE.md, TODO, runbook`; merge `feat/people-directory` into
  the integration branch `release/next2` (no deploy). Stop and report.
- [ ] **Step 5 (you):** PR to `main` and merge (= Azure deploy) only with the user's OK, after the
  PRs of stages 1-6 in build order (consistency pass 2026-12-05; phase 1 may already be on `main`). The build never waits for this step.
- [ ] **Step 6 (you, after deploy):** first `people_cli reserve-from-audit --project ucsf` (dry run):
  every member it lists as "initials unknown" (members deleted before this release, e.g. NR, JP) gets
  their initials written into `backups/people-ucsf.json` as an inactive member (the file is the only
  reliable source); then `people_cli import` dry run for UCSF from
  `backups/people-ucsf.json` (converted from `backups/people-ucsf.md`), then `--confirm`; then, if a Text "Engr"
  column was used meanwhile (phase 1 shipped first, the default), run "Convert to Person column"
  (Task 5b) and add the reported unmatched initials as outside people first.

---

### [Superseded] UI/UX pass (wording and flows; binding for Tasks 8-9)

| Place | Today | New |
|---|---|---|
| Member row action | trash icon "Remove <name>" | menu "Mark inactive on this project" |
| Sign-in badge | green "Active" / grey "Invited" | none / "Invited" (avoid two meanings of "active") |
| Status badge | - | "Inactive" (grey), "Former staff" (grey, Admin tooltip with date) |
| Section title | "People" | "People" with filter "Active · Inactive & former · All" |
| Add button | "Add person" (members only) | "Add person" -> kind switch: NYA staff member / Outside person / Company or group |
| Picker switch | - | "Show inactive / former" (PM/Admin only); group header "Inactive & former - assigning is recorded" |
| Picker (team) | - | chips above the input in order, first "Lead", "Make lead", Backspace removes last, Done / Ctrl+Enter saves, Escape cancels, "Clear team" |
| Table cell | - | initials chips in order (lead first) + lead's name when wide, "+2" overflow with full list in the title text; inactive/former muted with "(inactive)" / "(former)" |
| Export cell | - | "Eleanor Siow (ES); Ana Zhou (AZ)"; company "HDR" |
| Text column menu (Task 5b; built by default) | - | "Convert to Person column…" (PM/Admin) -> every same-name Text column across views pre-selected and named ("Engr in INC 2, INC 3 and INC 4 become one project-wide column"), preview in sentences, unmatched parts with "Add as outside person…", RFIs with different teams per view listed, Convert button says exactly what is written and what stays in the archived Text columns |
| INC 3 log export | Engr from the response tag | assigned team's initials ("AG, AZ"), else the response tag; a disagreement: assigned shown, RFI numbers named in the warning and row note; after a convert, an unassigned RFI shows its old text with a note and is named in the warning (converge r4.1) |
| Engr tally strip | log header tally in Excel | "AG 12 · 3 overdue", ..., "Unassigned 7", "+ 5 answered, waiting on others"; second line "NYA status: Ready for PM review 4 · ..." (one Choice column, picked per view); click filters the table, pill "Filtered: AG (12) ×" clears; everyone with `view` (Q11) |
| Setup page, old API | - | members listed from the old route + "People is being updated. Reload in a minute to manage outside people and inactive members." |
| Errors | - | "ES is already used by Eric Snow (inactive). Initials stay with one person for good." / "Jane Doe was marked inactive. Pick someone else, or ask a PM." / "You can't mark yourself inactive." |

Principles applied: sentence case; no ids; reversible actions say how to undo; destructive-sounding
words avoided ("Remove", "Delete") because nothing is deleted; status never conveyed by colour alone
(text marker); picker meets the APG combobox keyboard contract; empty states say what to do next
("No outside people yet. Add consultants or companies you assign RFIs to.").
