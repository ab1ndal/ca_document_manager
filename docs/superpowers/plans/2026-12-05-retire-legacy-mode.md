# Retire the legacy increment mode — spec + implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development (or
> superpowers:executing-plans). Steps use checkbox (`- [ ]`) syntax. **Buildable now** (user
> decision 2026-12-05: Phases A-D approved to build, stage 2 of the build order; merge to `main` only
> after the Monday live re-check, §4a, and the user's OK). TODO board item #4.

**Goal:** every project, new and existing, runs on one path (conditions mode, catalog field
names, highlight rules). New projects start in conditions mode and the setup page offers to create
their views. Then the three legacy axes are removed one at a time, each behind a proof gate:
**catalog** (`FIELD_CATALOG_SOURCE=legacy`, `fieldList.json`; Piece 2 Task 17), **conditions**
(`legacy` / `shadow` modes, `config:increments`, the INC classifier; condition-builder Task 25),
**highlights** (`flags.json` and the legacy shadow; highlight-rules Task 12).

**Architecture:** the "expand, then contract" pattern (Fowler, *Parallel Change*) applied to code
paths. (1) **Expand:** new projects get the live path, and the setup page can create their views.
(2) **Gate:** read-only checks show that no project uses a legacy value (local copy of live during
the build; repeated against live on Monday, §4a), and a snapshot proof (local copy of live) shows
the code change changes no view. (3) **Contract the
code:** delete one axis per PR, frontend callers first, then the backend routes. (4) **Contract
the schema:** a later, separately approved release drops the columns and tables (not in this
plan). Feature-flag cleanup practice says the same (sources at the end): confirm that production
state equals the value being hard-coded, delete the losing branch together with its tests,
fixtures and docs (not just flip a default), remove the code before the stored flag, and ship
each removal on its own so a revert is one PR.

**Tech stack:** FastAPI / psycopg 3 / Postgres; React + Vite + vitest; pytest (`-n auto` fast
suite; Postgres variants on the local DB only).

---

## Consistency pass 2026-12-05 (binding; supersedes any conflicting order, branch, migration-number or gate text below)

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
  1 small-batch -> 2 retire-legacy (A, then B0/B1, C1/C2, C3, B2, D1, all stacked on `release/next2`;
  converge r3: B2 runs **after** C2/C3, so `fieldList.json` goes only once the classifier, the legacy
  view path and their tests are gone)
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
- **`backend/views.py` order:** retire A2 -> C2 -> B2 -> D1 (converge r3: inside stage 2, C2 before
  B2; the other plans' copy of this line still reads A2 -> B2 -> C2 -> D1, which only orders stage 2
  internally, so this plan's order wins) -> internal-columns Task 4 ->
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

**For this plan (stage 2):** Phases **A, B, C and D are approved and buildable now**, one after the
other, all stacked on `release/next2` (they no longer branch from a deployed `main`). The "needs the
user's OK" marks below now mean: **merge to `main` needs the Monday live re-check (§4a) and the
user's OK**; building does not wait. Every phase's Step 0 asserts `db.MIGRATIONS[-1][0] == 17`
(this plan adds none). Live gates G-B0, G-B1, G-B2, G-C0, G-C1 and G-D0 run on the local copy of
live (`cadocmgr_dev`) during the build and are repeated on Monday (§4a). Not built in this round:
B3 (`/rfis/attributes` alias removal) and the removal of the two `/config/increments` routes, which
wait for the release after this one deploys (stale browser tabs; C2 keeps them as stubs: GET
returns the stored `config:increments` unchanged, POST always answers 410 `retired`), and the C3
real-sync check against ACC (needs the user's OK to connect ACC locally, Q8; Monday).
Internal-columns, instrumentation, the admin portal and the dashboard are built **after** this plan,
so C2 finds none of their legacy artifacts and they never add any.

## 0. Where we stand (verified 2026-12-05 against the code and the local copy of live)

Local `cadocmgr_dev` (a live copy; read-only query, `default_transaction_read_only=on`):

| Fact | Value |
|---|---|
| Projects | 1: UCSF `b473ef72-…` (`19361 - UCSF HDH`), status `active` |
| UCSF `conditions_mode` / `highlight_source` | `conditions` / `rules` (so all three legacy axes are already rollback-only for UCSF) |
| Shared views | 6 (`inc-1..inc-6`) |
| Highlight rules (UCSF) | 2 |
| `app_config` legacy keys | `increments` (the mirror still written by `_mirror_increments`), `catalog:history_names` |
| `attribute_labels` rows (UCSF) | 89 |
| Schema | migrations 1-16 |

**Re-check on live before merging to `main`** (Monday, §4a): the local copy can be days old.

What is **not** done from the earlier plans:
- Condition-builder **Task 22** ("new projects start in conditions mode") was never built.
  `pg_store.create_project` (`backend/pg_store.py:687-703`) inserts without `conditions_mode`, so
  the column default `'legacy'` (`backend/db.py:401-402`) applies; `tests/fakes.py:544` mirrors
  this. New projects already get `highlight_source='rules'` (`db.py:453`, `fakes.py:545`), the
  empty scope (`store.default_scope`, `store.py:113-117`) and `DEFAULT_RECEIVED`
  (`conditions/history.py:26-32`, used when no `received:rfi` document exists,
  `conditions/project.py:83-86`).
- Field-catalog **Task 17**, condition-builder **Task 25**, highlight-rules **Task 12**: not started.
- User decision 7 (condition-builder plan): clean up "after v1 retirement". v1 Render/Vercel was
  deleted on 2026-12-04, so that precondition is met. The decisions-table end state (decision 1)
  still needs a choice (Open question Q3).

---

## 1. Inventory of legacy code paths (file:line, 2026-12-05 HEAD `37fc325`)

### 1a. Catalog axis (`FIELD_CATALOG_SOURCE`, `fieldList.json`)

| Where | What | Fate |
|---|---|---|
| `backend/catalog.py:3-11, 33, 305-326` | `_SOURCE_ENV`, `CATALOG_SOURCES`, `default_source()`, the `legacy` branch of `load_catalog` | remove the source switch; `load_catalog(store, pid, item_kind)` always builds from the store |
| `backend/catalog.py:145-170` | `attribute_labels()` / `option_labels()` Catalog methods (names reused by callers) | **keep** (catalog methods, not the legacy module) |
| `backend/catalog_legacy.py` (whole file; `LEGACY_VERSION = -1` at :13) | legacy catalog from `fieldList.json` + `attribute_labels` | delete |
| `backend/views.py:30-31, 1198-1199, 1235, 1236-1246 (_detail_order legacy sort), 1921, 1952, 2035` | `catalog_source` override, `LEGACY_VERSION`, cache key component | remove the override and the legacy sort; the cache keys lose one tuple element |
| `backend/fields.py:11, 25-35 (_field_list, load_field_list), 37-41 (increment_options), 44-46 (attribute_label), 64-88 (_attribute_labels, attribute_labels, option_labels), 91-123 (field_catalog, custom_field_order)`, `:238-245` (`option_labels(labels)` default in a value formatter) | readers of `fieldList.json` | delete; the formatter at :238 must take `options` from the caller (catalog) |
| `backend/named_fields.py:14, 59-70` | `increment_field` options = field list first, catalog second | catalog options only (**gate G-B1**) |
| `backend/import_acc_export.py:36-37, 397-398, 539-545, 562` | known names = `attribute_labels(current)` (field list + learned) ∪ catalog; dual write `merge_attribute_labels` | known names from the catalog only (**gate G-B2**); stop the `attribute_labels` write |
| `backend/catalog_cli.py:9-16, 36, 40-41, 87, 254` | `seed-legacy` | delete the subcommand (`discover`, `names-from-history` stay) |
| `Store.set_catalog_names(..., source="seed")` (`store.py`, `pg_store.py`, `fakes.py`) | only `seed-legacy` uses `"seed"` | remove the `"seed"` source |
| `backend/app_fields.py:2, 102, 232` + `backend/app.py:1096, 1109` | `GET /rfis/attributes` alias | delete **one release after** the frontend stops calling it (Task B2 then B3) |
| `frontend/src/lib/fieldCatalog.js:11, 166-216, 241-270` | `legacyPickerFields`, cached legacy list, `/rfis/attributes` fallback when `/fields` 404s | delete the fallback; drop the legacy localStorage key once |
| `backend/snapshot_cli.py:938` (`AXES["catalog"]`), `:995-997` (`NOTES["catalog"]`), `:1361, 1381, 1540` (`--catalog-source`) | proof machinery for this axis | delete with the axis |
| `backend/flags.py:6` (docstring), `backend/lookups.py:106` (docstring), `backend/acc/fields.py:44` (comment), `backend/app.py:1118` ("database + field list only") | wording | update |
| `backend/userInput/fieldList.json` | project data in code | delete (keep `userInput/` until Phase D removes `flags.json`) |
| `attribute_labels` table (`db.py:256-275`, `DATA_TABLES` `db.py:650`, `store.PROJECT_DATA_TABLES` `store.py:102`, `pg_store.py:285` generation, `pg_store.py:759` platform-change clear, `pg_store.py:1674-1710`) | learned labels | **keep the table and the clears** (schema contract later); stop the writes; `get_attribute_labels` stays only for the gate CLI and is removed in Phase E |

### 1b. Conditions axis (`legacy` / `shadow` modes, increments config, classifier)

| Where | What | Fate |
|---|---|---|
| `backend/store.py:120-133` (`CONDITIONS_MODES`, `check_conditions_mode`), `store.py:1531-1533` / `pg_store.py:984-995` / fakes (`set_conditions_mode`) | the mode column API | `set_conditions_mode` refuses anything but `conditions` (ValueError "legacy mode is retired"); the column stays |
| `backend/conditions/project.py:360-366` (`effective_mode`) | override + column | return `"conditions"` for a `conditions` row; a `legacy`/`shadow` row -> `"conditions"` **plus a once-per-process ERROR log** (loud; see Task C3 "What can go wrong") |
| `backend/views.py:6-12` (docstring), `:88-89` (`SHADOW_RATE`, `SHADOW_MAX_LINES`), `:1176-1218` (`conditions_mode`, `shadow_sample`), `:1280-1310` (`_base_context`: increment options for the classifier), `:1350-1380` (`_bucket`), `:1468-1560` (`view()` legacy branch, `_legacy_view`), `:2120-2230` (`_sampled`, `_shadow`, `_differences`), `:2335-2385` (`decide` legacy branch, `_legacy_mirror`), `:2396-2440` (`_decide_view` mirror into `review_decisions`) | legacy views, shadow, decision mirror | delete; `decide` by name keeps only the `_alias` branch |
| `backend/classify.py` (250 lines), `tests/test_classify.py` (507) | INC classifier | delete **after** its rule moves to `conditions/presets.py` (Task A2) and its cases are pinned there |
| `backend/conditions_legacy.py` (231 lines) | legacy -> data converter, `legacy_base_filter(_v1)`, `mirror_config`, `legacy_signature_fresh` | split: the **current** rule moves to `conditions/presets.py` (Task A2, kept: new projects need it); `column_keys`, `legacy_columns` (renamed `view_columns`; `app_conditions._view_json` uses it for every listed view) with `_field_meta`, `_is_label`, `_BUILTINS`, `DEFAULT_FIELDS` move to `conditions/presets.py` (kept); `classify.parse_view_increment` + `VIEW_RE` move to `conditions/tags.py` (kept: the conditions-mode `?view=` alias, `views.py:1681-1683`); the rest is deleted in Phase C |
| `backend/app.py:661-700` (`_mirror_into_views`, imports `classify.parse_view_increment` :666), `:1121-1136` (`GET/POST /config/increments`) | legacy config routes | delete (the POST already returns 410 in conditions mode) |
| `backend/app_conditions.py:820-845` (`_mirror_increments`) | view -> `config:increments` mirror | delete (stops writing `app_config.increments`) |
| `backend/app.py:1067-1075` | admin health `conditionsMode`, `conditionsShadow` | drop `conditionsShadow`; `conditionsMode` stays one release (ops readers), then goes |
| `store.SHADOW_KEY` / `empty_shadow` / `plan_shadow` / `record_shadow` / `get_shadow` (`store.py:1093-1125, 1395-1402`, `pg_store.py:1035-1053`, fakes) | shadow counters | delete the code; the `shadow:conditions` app_config rows stay until Phase E |
| `store.get_decisions` / `decide_atomic` (`store.py:1264-1289`, `pg_store.py:1892-1938`), `review_decisions` in `_GEN_CONTEXT` (`pg_store.py:279`) | legacy decisions | stop writing (Q3); reads: only `snapshot_cli` history and the gate; keep the generation entry until the table is dropped |
| `rfi_rules.is_candidate` (`:33`), `legacy_in_scope` (`:81-83`), `store.candidate_ids` / `open_candidates` (`store.py:1573-1574`, pg/fakes), `sync.py:84, 360-403, 875-882, 1018-1026, 1546-1556` | legacy scope / candidate reconcile in sync | **Phase C2 (separate, last):** the `scope_mode == "legacy"` branches go; the "assigned to the connected account" rule stays as the *unusable scope* fallback (renamed `fallback_in_scope`, loud warning already there) |
| `activity.received_at` (`activity.py:100`), `sync.py:1653` (`received_at(entries, user_id)` -> `rfi_derived.received_at`) | v1 received date | keep writing until Phase E (`views.py:~1444` shows the old value until re-derived) |
| `backend/conditions_cli.py:7, 23, 104, 115, 164, 330, 433, 566 (migrate-legacy), 582 (mode), 604 (inc-rule), 655-658` | legacy CLIs | delete `migrate-legacy`, `mode`, `inc-rule`; `received-check`, `rules`, `add-columns` stay |
| `backend/snapshot_cli.py:938-940` (`AXES["conditions"]`), `:948-966` (`_rebuild` modes), `:1133-1134`, `:1362, 1382`, `:307` (reads `config:increments`) | proof machinery | delete the axis; `take`/`compare`/`gate`/`moves`/`reconcile-log` stay |
| `frontend/src/lib/increments.js`, `pages/MainPage.jsx:30, 58, 72-73 (LEGACY_LISTING), 101-110 (increments localStorage), 216-221, 312-313, 398-427 (INC flow), 443, 607-660 (legacy save), 664-708 (legacy names/errors)`, `components/ConfigTab.jsx:70, 151` (Increment settings), `components/ColumnsPanel.jsx:50, 74`, `lib/columnsPanel.js:115`, `hooks/useView.js` (`byId` false path), `lib/viewCache.js`, `pages/ProjectSetupPage.jsx:129-158` (`showConditionSettings` mode check) | legacy UI | delete the legacy branches; `isConditionsMode` becomes "always" and is removed |

### 1c. Highlights axis (`highlight_source = legacy`, `flags.json`)

| Where | What | Fate |
|---|---|---|
| `backend/highlights.py:1-31 (SOURCES, DEFAULT_SOURCE="legacy"), 116-150 (SHADOW), 171-223 (legacy branch, legacy_inactive), 244-260 (_shadow_rules)` | legacy flags + shadow | rules only; `DEFAULT_SOURCE` irrelevant |
| `backend/flags.py`, `backend/userInput/flags.json`, `backend/highlights_legacy.py` | legacy flag rules | delete |
| `backend/highlights_cli.py:117 (import-legacy), 128 (set-source)` | import + switch | delete `import-legacy`; `set-source` refuses `legacy` then goes in Phase E |
| `backend/views.py:676-681 (NotCacheable for legacy-vs-rules)`, `:693, 715-747, 823-843, 1092` (`highlight_shadow` in prewarm records), `:1178, 1203-1206, 1249-1272`, `:1559-1561` (`WARN_FLAGS_INACTIVE`), `:1950-1974, 2038-2104` | override + shadow plumbing + cache keys | remove; persisted prewarm records keep parsing old `shadow` fields (`views.py:720-740` already defaults) |
| `backend/app.py:1067, 1073-1075` | admin health highlight shadow | drop |
| `store.check_highlight_source` / `set_highlight_source` (`store.py:897-910, 1389-1391`); `register_existing` writes `legacy` (`store.py:1908`, `pg_store.py:593+`) | switch | refuse `legacy`; `register_existing` -> `rules` + `conditions` (Task A1) |
| `backend/snapshot_cli.py:940` (`AXES["highlights"]`), `--highlight-source` | proof | delete |
| tests: `test_flags.py`, `test_highlights_legacy.py`, `test_highlights_equivalence.py`, legacy cases in `test_highlights.py` (:213-350), `test_highlights_cli.py` | | delete / rewrite on `rules` |

### 1d. Who else says "legacy" and stays

`LEGACY_CONNECTION_ID` / `register-existing` / `unregister-existing` (pre-projects connection
relabel; `pg_store.py:593-663`, `projects_cli.py`), `LEGACY_RECEIVED` (`conditions/history.py:33-38`,
pinned by migration 12 for old projects), `db._LEGACY_RECEIVED_JSON`, "legacy rows" without the
`enc:v1:` token prefix (`secrets_box.py`). These are not the increment mode and are **out of
scope** (separate cleanup, Phase E list).

Inventory gate for every PR: `grep -rn "<axis terms>" backend frontend/src tests` lists only the
1d keep-list (exact commands in each task).

---

## 2. Global constraints (binding)

1. **No migration in this plan (Phases A-D are code only; round 3).** A1 makes new projects
   start in conditions mode in code: `create_project` and `register_existing` write
   `conditions_mode = 'conditions'` explicitly (SQL literal). The column default stays `'legacy'`
   (`db.py:401-402`) until Phase E drops the column. The earlier migration 20 (`ALTER ... SET
   DEFAULT 'conditions'`) is **dropped**: it only narrowed the deploy-swap window (an old API
   instance creating a project in the seconds of a deploy), it took an ACCESS EXCLUSIVE lock on
   `projects`, which every project route reads (`api_deps.py:105`) with a 5 s statement timeout
   (`app.py:158` `REQUEST_STATEMENT_TIMEOUT_MS = 5000`), so a blocked ALTER made queued requests
   **fail**, not wait; and its fixed number tied Phase A behind two large plans for no
   technical reason (`db.migrate` skips recorded versions and needs no contiguity,
   `db.py:673-675`). The swap window is covered by: (a) the post-deploy read-only check in the
   Phase A PR (`SELECT id, name FROM projects WHERE conditions_mode <> 'conditions'`; a hit is
   fixed with `conditions_cli mode --project <id> conditions --confirm`, which exists until C2),
   (b) gate G-C0, (c) the C2 ERROR fallback, (d) the Views-section notice for a non-conditions
   listing (A4).
   **Migration-number rule (same in all plans; consistency pass 2026-12-05):** numbers assigned in
   build order, 17 = small-batch, 18 = internal-columns, 19 = instrumentation `sync_runs`, 20 =
   admin portal audit index, 21 = people-directory; each still checked as "next free at build time"
   by its plan's Step 0 (`migrate()` skips any recorded version without comparing its DDL, so a
   mismatch stops the builder, never a renumber). This plan owns **no** number.
   The schema contract (drop `conditions_mode` / `highlight_source` /
   `attribute_labels` / `review_decisions` or `view_decisions` / `config:increments` +
   `shadow:conditions` rows / `rfi_derived.received_at`) is Phase E: a separate plan, a separate
   user OK and a raised `GRANDFATHERED_THROUGH`.
1a. **Master order across plans (consistency pass 2026-12-05; binding):** see "Consistency pass"
   at the top. This plan is stage 2: release/next2 (already built) -> small-batch (17) -> **retire A
   -> B0 / B1 -> C1 / C2 -> C3 -> B2 -> D1** (no migration; tags `retire-before` before A and
   `retire-after` after D1, §4a) -> internal-columns (18) ->
   instrumentation (19) -> admin portal (20) -> response dashboard -> people-directory (21, after
   Monday) -> Excel-log import. `views.py` is treated as hot throughout. **Why A first:** TODO Goal 2
   says a second project is coming soon, and until A ships `create_project` stores `legacy` (column
   default). **Why B-D now:** the user retired legacy mode (2026-12-05) and approved the cleanup, and
   the later plans then never build legacy branches (no `legacy_mode` 409s, no `mirror_config`
   filter, no `catalog_source` key element).
   **Branching (one stacked integration branch):** every phase branches from `release/next2` after
   the previous one merged **into it**; its Step 0 gate checks that branch, not `main`
   (`db.MIGRATIONS[-1][0] == 17` on the base, and still 17 after the phase). Gates that used to read
   live (G-B0/B1/B2 needed the B0 command deployed, G-C0 ran `inc-rule` from deployed `main`, G-D0
   read live) now run on the local copy of live (`cadocmgr_dev`, `.env.local`) from the branch, and
   are repeated on Monday (§4a) before any PR to `main`. PRs to `main` (merge = deploy) are
   separate **(you)** steps after Monday, in build order (default split: TODO "For Monday" item 1).
   **Step 0 of every phase:** re-grep each anchor this plan cites (function/constant names, not
   line numbers) on the branch it is based on; §1's line numbers are from `37fc325` and are
   hints only (`release/next2` already moves `pg_store.py` -23, `test_store_contract.py` -24,
   `MainPage.jsx` toast code into `useToast`, `ProjectSetupPage.jsx`). Internal-columns rewrites
   `_group_result`, `prewarm_group`, `entry_groups`, `mirror_config`, `loadFieldSource`,
   `_NO_PREWARM`. Frontend toasts in Phase A use `hooks/useToast.js` (`toastMsByKind`).
   **Excel-log import:** not part of this plan (outline only in the internal-columns spec; its
   own plan, owned by the orchestrator, slots after people-directory because it maps Engr
   initials to people). Retire A does not depend on it and now runs before it (round 3); both
   touch `store.py` / `pg_store.py` (hot files), so they never run at the same time. The import
   needs a rule for **duplicate RFI numbers** (the Excel log has one row per round:
   93 numbers appear 2-4 times): latest round per field, the other rounds listed in the dry-run
   report, never a silently picked row. Retire changes neither the round semantics ("Received by
   NYA" = first time, `conditions/history.py` `first_true_in_history`; INC 3 log Returned = first
   NYA response, Response = latest, `backend/inc3_log.py`) nor the INC 3 log's Engr column; the
   rounds flag/header note and the Engr owner (people-directory Task 9) belong to those plans.
   Gates G-B1 / the C-phase snapshot compares must not treat those export fields as changed by
   this plan: any difference in them is a regression here.
1b. **Separate Postgres test DB per worktree** (all plans run in parallel; `cadocmgr_test` is
   wiped per test by `conftest.py` → `truncate_all`). This plan's worktree uses
   `PG_TEST_DB=cadocmgr_test_retire`, created once **as the app role** (it has `CREATEDB`,
   `backend/local_db.py:167`; no superuser password, no user step):
   `PGPASSWORD=<PG_PASSWORD from the main checkout's .env.local> createdb -h localhost -p <PG_PORT> -U cadocmgr_app cadocmgr_test_retire`
   (after small-batch Task 0 the name must match `db.TEST_DB_PATTERN`,
   `^[a-z0-9_]*_test(_[a-z0-9_]+)?$`; `cadocmgr_test_retire` does). Worktrees under
   `.claude/worktrees/` have no `.env.local` (gitignored), and agent Bash calls keep no exported
   variables, so **every** Postgres command names both variables inline, never exported:
   `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_retire poetry run pytest tests/<file>.py`
   (no `-n`: pg_guard refuses `PG_TEST_DB` from the environment with `-n`). The fast suite runs
   as `ENV_FILE=<same path> poetry run pytest -n auto` (the file's `PG_TEST_DB` is ignored under
   `-n`). `ENV_FILE` is needed for any command that opens the local DB (`snapshot_cli`,
   `local_db_refresh`); without it `PG_HOST` falls back to the Azure default and pg_guard /
   `APP_ENV=dev` refuse. The full PG suite of a phase runs only in `cadocmgr_test_retire`.
   **Every Postgres or timing run adds `-rs`, and any skipped `db`- or `timing`-marked test in it
   is a failed step, not a pass** (a missing prefix makes the `pg_store` fixture skip quietly,
   `tests/conftest.py`). Below, "PG run of X" means exactly
   `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_retire poetry run pytest -rs X`
   (no `-n`).
2. **Hot files run one task at a time** (`sync.py`, `pg_store.py`, `store.py`, `db.py`,
   `tests/fakes.py`, `tests/test_store_contract.py`). Tasks that touch them are marked **[HOT]**
   and run in order. `views.py` is not on the list, but every phase edits it heavily, so
   treat it as hot too.
3. **One axis per PR to `main`** (merging deploys). A PR merges only complete and switched on
   (no dormant pushes). **Frontend first** whenever the backend removes a route the old frontend
   calls: the SWA and the API deploy separately, and a browser tab can be days old.
4. **Loud failures.** A project row still on a retired value is never served silently. The server
   logs ERROR once per process and project, admin health shows it, and the views serve the
   conditions path (it exists for every project after Task A1 + gate). No data is deleted.
   Fields that hold data are never hidden. No ids in the UI or in exports.
5. **Proofs and gates run on the local copy of live** (`cadocmgr_dev`, refreshed 2026-12-05;
   `snapshot_cli take` with the old and the new code; the gate commands with `ENV_FILE=<main
   checkout>/.env.local`). No live access in this build. Live is touched only on Monday, with the
   user's OK, for the re-check in §4a (a fresh read-only copy via `scripts/local_db_refresh.py
   --yes`, read-only `psql` with `default_transaction_read_only=on`, the `az` settings read) and
   post-deploy `take` from a **deployed-`main` worktree** (`ENV_FILE=.env.production
   PG_ALLOW_REMOTE=1`). No branch code runs against live (rule 5; there are no migrations
   anyway).
6. **Tests:** `poetry run pytest -n auto` green before every commit. Postgres variants of the
   touched test files run without `-n` on the local test DB. The full Postgres suite runs once per
   phase PR, in the background during review. Frontend: `cd frontend && npx vitest run && npm run
   lint && npm run build`.
7. **Frontend tasks** use the `impeccable` skill before and `taste` after (user rule). All words
   come from pure `src/lib/*.js` view-models with vitest tests (house pattern: no render tests).
8. **Review tier:** each phase PR is a feature/release: one Codex + one Claude review in
   parallel, one fix round (a second only for blocker/major).
9. Conventional commits; commit after every task; never commit on red.

## 3. Review focus (where a reviewer should push hardest)

1. **A project created by an old API instance during the Phase A deploy swap** lands in
   `legacy` (column default; no migration in this plan, §2 item 1). Expected: the Phase A
   post-deploy read-only check finds it and `conditions_cli mode ... conditions --confirm`
   fixes it; later gate G-C0; after C2, `projects_cli set-conditions-mode` and the ERROR-logged
   conditions path.
1b. **RFIs in no view.** With increment views only, an RFI NYA took part in that names no
   increment would appear nowhere. Expected: the increments starter always offers "All RFIs"
   with them, on by default (Phase A spec), pinned by
   `test_increment_starter_leaves_no_rfi_unlisted`; a general "in no view" notice is Q11.
2. **Increment options switch source** when `fieldList.json` goes (`named_fields.py:59-70`). If
   the UCSF catalog names an option differently from the field list, conditions views would not
   move (stored view rules keep option **ids**), but `inc-rule`-style rebuilds and the Increment
   *labels* in cells/exports would. Gate G-B1 compares them key by key, and a difference blocks
   the step.
3. **Import known names** after the `attribute_labels` dual write stops. A label that exists only
   in `attribute_labels` (never copied to `name_import`) would be "new" on the next import. Gate
   G-B2: every `attribute_labels` row has a catalog name for the same key/option.
4. **Starter views race:** two admins press "Create views" at once, or a sync rescopes meanwhile.
   Expected: one transaction under the project row lock; the second gets `409 views_exist` and no
   duplicates.
5. **Stale browser tabs** after each deploy: an old MainPage still calling `/config/increments`
   or `/rfis/attributes`. Expected: routes removed only one release after the frontend stops
   calling them; the old tab gets a 404 that the existing error copy handles (no blank page).
6. **Rollback after Phase C is one-way for data:** decisions made after C stop reaching
   `review_decisions`, and `config:increments` stops being mirrored. Reverting the PR gives
   working conditions-mode code, but switching UCSF *back to legacy* would show stale data. The
   user accepts this explicitly (Q2).
7. **Prewarm / view caches:** cache-key tuples lose elements (`views.py:1921, 1950-1974`).
   Process restart clears them, but persisted `view_prewarm_recent` records from the old version
   must still parse (`views.py:720-740`).

---

## 4. Phases, gates, rollback, user touch points

| Phase | PRs | Gate before merge | Rollback | Needs the user |
|---|---|---|---|---|
| **A** New projects start in conditions mode + setup "Views" | A (backend + frontend, one PR; no migration) | fast suite, PG variants, **local** browser check (`AUTH_MODE=dev`, `cadocmgr_dev`) | revert PR (old code runs conditions projects fine; nothing in the schema changed) | OK to merge (after Monday); Q1, Q4, Q11 |
| **B** Retire the catalog axis (Piece 2 Task 17) | B1 frontend, B2 backend (B3 alias route: next release) | G-B0 Azure setting (user-confirmed unset; Monday `az` read), G-B1 Increment options, G-B2 labels on the local copy, local `take`/`compare` identical; Monday re-check §4a | revert PR; `fieldList.json` returns with it | approved to build 2026-12-05; merge after the Monday re-check |
| **C** Retire legacy/shadow modes + increments config + classifier | C1 frontend, C2 backend, C3 sync fallback rename | G-C0 all projects `conditions` (local copy), local `take`/`compare` identical, `prove` none; Monday re-check §4a + `pg_dump` | revert PR = code back; legacy *data* stale (Q2) | approved to build 2026-12-05; merge after the Monday re-check (point of no return for legacy data) |
| **D** Retire legacy highlights | D1 (backend + tiny frontend) | G-D0 all projects `rules` (local copy), `take`/`compare` identical; Monday re-check §4a | revert PR | approved to build; merge after Monday |
| **E** Schema contract + leftovers | separate plan | one release after D, user OK | restore from `pg_dump` | yes |

**Branch bases (consistency pass 2026-12-05; order converge r3):** A, B0, B1, C1, C2, C3, B2 and
D1 all stack on `release/next2`, in that order, each after the previous merged into it. The
unattended build runs through D1; nothing waits for a deploy. **Why B2 after C:** B2 deletes
`fieldList.json` and `fields.increment_options`; `tests/test_classify.py:10-19` reads the file at
import and `test_views.py` / `test_views_conditions.py` / `test_conditions_cli.py` import
`increment_options` for the legacy classifier paths that C2 deletes, so B2 before C2 cannot reach a
green fast suite. **Proof tags (local, not pushed):** `retire-before` = the `release/next2` commit
just before Task A1 (small-batch merged, migration 17); `retire-c3` = the C3 commit (Task C3
real-sync check; before side `retire-c3^`; converge r4.2); `retire-after` = the D1 commit, set before
internal-columns branches. Both are at migration 17, so neither migrates the copy past the other. B3 and the `/config/increments` route removal are not
built in this round (next release).

### 4a. Monday live re-check (before any PR of this plan to `main`; user present, read-only)

1. **(you)** OK to touch live read-only. `MSYS_NO_PATHCONV=1 az webapp config appsettings list -g
   projectfinder -n nya-cadocmgr-api --query "[?name=='FIELD_CATALOG_SOURCE']"` -> empty or `catalog`
   (G-B0; the user said it is unset).
2. Read-only `psql` on live (`SET default_transaction_read_only = on`): `SELECT id, name,
   conditions_mode, highlight_source FROM projects;` -> every row `conditions` / `rules` (G-C0 /
   G-D0); a second project created since 2026-12-05 is the case to look for.
3. `poetry run python scripts/local_db_refresh.py --yes` (read-only dump of live -> fresh
   `cadocmgr_dev`), then rerun on that copy, from a worktree at tag `retire-gates` (the last
   `release/next2` commit before B2 deletes `catalog_cli legacy-check`; the tag is set in Task B0):
   G-B1 / G-B2 (`catalog_cli legacy-check`), G-C0's `conditions_cli inc-rule --project <id>` dry run,
   G-C1; then the retire proof on the same fresh copy: `snapshot_cli take` first from a worktree at
   tag `retire-before` (`backups/retire-monday-before.json`), then from a worktree at tag
   `retire-after` (`retire-monday-after.json`), `compare` identical and `moves` no move. Any
   difference: stop, nothing merges (a G-B1 `note:` for a catalog-only option, Task B0, is not a
   difference; converge r4.2). Not `main` vs `release/next2` HEAD: by Monday HEAD also holds
   stages 3-6 (internal-columns adds the "Back with NYA since" field to the `fields` section,
   `2026-12-04-internal-columns.md:769-770`), whose intended differences would hide a retire
   regression. A `main` vs HEAD `compare` may be run afterwards as **informational only**, each line
   attributed to the stage that intends it (never a gate for this plan).
4. **(you)** `pg_dump` backup of live (`backups/cadocmgr-pre-retire-C-<date>.dump`) before the PR
   carrying C2 merges.
5. C3 only: the real-sync check (Task C3) if the user OKs connecting ACC locally (Q8); C2 / C3 merge
   in the weekday 06-18 PT window.

Order rationale: A first (new projects stop entering legacy at all, so the gates stay true). B0/B1
next (gate command + `retire-gates` tag; frontend stops reading `/rfis/attributes`). C1-C3 then
remove the classifier and legacy view path, and B2 removes the catalog axis only after them
(converge r3: B2 first would delete `fieldList.json` under tests C2 deletes later). C is the largest. D is independent of C but touches the same `views.py` lines,
so it runs after C (hot-file rule).

---

## Phase A — new projects start in conditions mode; setup offers view creation

### Spec (Phase A)

- `create_project` stores `conditions_mode='conditions'` explicitly (code only; the column
  default stays `'legacy'` until Phase E; the deploy-swap window is handled by the post-deploy
  check, §2 item 1).
  `register_existing` stores `conditions` + `rules`: it only ever registered UCSF,
  which is now on both. A re-registration after `unregister-existing` must not resurrect legacy.
- A new project has **no views** at creation (Q1 default; condition-builder Q4 proposed one "All
  RFIs" view at creation, but the setup page now offers the choice, and an implicit view would
  have to be deleted by hand if the PM wants increments).
- **Who may do what (one rule):** creating starter views is a project-setup action, so both
  presets require `edit_settings` (PM, assigned Principal, Admin; Staff and unassigned Principals
  get 403). The setup page itself opens only for `manage_members` (`App.jsx:35`), which in
  `access.py` is held by exactly the same roles as `edit_settings` (`_FULL` = the first six
  actions). Staff (`edit_rules` without either) never sees the section.
- **Starter view ids are generated** with `store.new_view_id(name)` (slug + 6 random hex digits,
  `store.py:681`), never fixed `{tagSet}-{n}` ids: `view_decisions` (keyed `project_id, view_id,
  rfi_id`, `db.py:431`) and `user_visits` (`db.py:221`) outlive a deleted view
  (`pg_store.delete_view`, :1140-1145, removes only the `views` row), so a reused id would bring
  back old Accept/Reject decisions and visits. Belt and braces: `create_views_atomic` refuses with
  `ViewIdUsed` (409 `view_id_used`, nothing written) when any `view_decisions` / `user_visits`
  row already exists for a new id. Internal-columns needs no check: its view-scoped columns bind
  by `(view_id, view_created_at)` (internal-columns plan Task 2, `may_list`), so a new view never
  owns an older column even with a reused id.
- **Setup page section "Views"** (`id="views"`), on the setup page (so visible to
  `manage_members` users), in conditions mode; the starter cards need `edit_settings`, the
  "Edit views" link `edit_rules`:
  - No shared views yet: two starter cards.
    - **"One list: All RFIs"**: one shared view named `All RFIs`, empty filter, no review rules,
      default columns (the same list `create_view` uses when none is given, plus the required
      NYA date columns, as `conditions_cli add-columns` would add).
    - **"Increment views (INC 1 to N)"**: needs a tag set. Inputs: tag set (a picker over the
      project's saved tag sets; with none, a "Word" field default `INC` and "From / To" numbers,
      default 1 to 6, which saves a tag set first through the same code path as the Tags
      section) and nothing else. It creates N shared views named `INC 1`…`INC N` (generated
      ids, see above),
      each with the **current increment rule** (`legacy_base_filter`, moved to
      `conditions/presets.py`) as review rules, so the "a doubt only on a mismatch" behaviour is
      the same as UCSF's, generalised to the chosen tag set (its id in every leaf, its
      from..to range in every loop; see A2). **No RFI may end up in no view** (loud failures; an RFI that names no
      increment, common early in a job, would be in no INC view): the card has a checkbox
      `Also create "All RFIs" (every RFI, increment or not)`, **on** by default; with it the
      request adds `"withAll": true` and the store writes `INC 1..N` + `All RFIs` (last
      position) in the same transaction. Unchecking shows, under the checkbox,
      `RFIs that name no increment won't be in any view.` (warning tone, not blocking). Q11
      asks about a general "N RFIs are in no view" coverage notice. The project's Increment field is found by name
      (`named_fields.find_field`). Missing or ambiguous: the views are built with the type as
      the reference (classify's no-dropdown behaviour), and the response carries a notice shown
      in the section: `The Increment field isn't used to place RFIs: no field named "Increment" in this project` (existing `IncrementField.warning()` wording).
      **Converge r4.1 (binding; overrides the sentence above where they differ):** the field
      lookup is written into the stored review rules for good (stored rules keep the key they
      were written with), and the catalog is built from stored RFIs only
      (`acc/fields.py` `discover_rfi`), so before the first sync `find_field` is always
      `missing`. Therefore:
      (1) **The increments starter needs the first sync.** The route refuses the `increments`
      preset with 409 `not_synced` (nothing written, tag set not saved either: the check runs
      first) while `store.sync_health(pid)` has neither `lastIncrementalSuccessAt` nor
      `lastFullSuccessAt` (the same two fields the checklist's "First sync done" step reads,
      `setupChecklist.js:41-73`). The card is shown **disabled** until that step is `done`,
      with the line `Run the first sync before creating increment views.` The `all` preset
      needs no sync (it has no field leaves).
      (2) **Missing / ambiguous field after the sync needs an explicit confirm.** The route
      answers 409 `increment_field_missing` with `{"message": IncrementField.warning()}`
      (nothing written) unless the body carries `"withoutIncrementField": true`; the card then
      shows the message (warning tone) and a second button `Create without the Increment field`
      that resends with the flag. With the flag: 201 and the notice as before.
      (3) **The problem stays visible.** `GET /views` marks each shared view whose base filter
      is **exactly** `presets.increment_base_filter(n, None, tag_set)` for its tag set and `n`
      (the view name parsed with that tag set, `word n`) while `increment_field(catalog).key`
      now resolves, as `"rulesWithoutIncrementField": true`, and adds one listing notice
      `{k} increment views don't use the Increment field yet.` A hand-edited base filter is
      never matched, so never flagged or rebuilt. The setup Views section and ConfigTab's Edit
      views show the notice with a button `Use the Increment field` (`edit_rules`), which calls
      `POST /api/projects/{pid}/views/increment-rules` `{"views": [{"id", "version"}]}`: under the
      settings lock (`SETTINGS_LOCK_WAIT`, 409 `sync_running`), it re-checks each view is still
      flagged (else 409 `view_changed`, nothing written; converge r4.2: a flagged view's
      `filter` must also be the empty `{"all": []}` the preset writes, so the base filter alone
      decides membership and rebuilding it is complete), rebuilds each base filter with
      `presets.increment_base_filter(n, key, tag_set)` and writes all of them in one
      `store.update_views` call (versioned, each audited `view_updated`, all or nothing; a
      version mismatch -> 409 `view_changed`), plus one audit `increment_rules_rebuilt
      {count, fieldKey}`; shared Accept/Reject decisions stay (as `conditions_cli inc-rule`).
      Declared before `/views/{view}`; does not match `runtime._NO_PREWARM`.
  - Shared views exist: the section lists them (name, "Review rules" badge when a base filter is
    set) with **Edit views**, which opens the RFI list with ConfigTab on "Edit views"
    (`ViewsConfig`). That link does **not exist yet** (App.jsx `PAGES` = setup/highlights only;
    nothing reads an `edit` param); Task A4 builds it: `?edit=views` (no `page`), read once by
    MainPage, honoured only with `edit_rules`, then removed from the URL. No starter cards. The starters never replace or add to
    existing views (Q4: offer "add increment views" later).
- **Setup checklist** gains step 5 **"Create the views"** (required: an active project with no
  views opens to an empty page). Done text: `{n} views: {first}, {second}…`; to-do text:
  `Pick a starting set of views for the RFI list.`; unknown text: `Couldn't check — the views didn't load.`
  `READY_STEPS_HINT` becomes `Finish steps 1–5 first.` (the optional "Name the fields" moves to 6).
- **MainPage, conditions mode with zero views:** an empty state instead of a blank table:
  title `No views yet`, body for `manage_members` users (the ones who can open the setup page)
  `Create the first views in Project setup.` + button `Open project setup`; for everyone else
  (Staff included) `A PM or admin sets up this project's views.` and no button.
  (No ids, no "conditions mode" jargon.)
- API: `POST /api/projects/{pid}/views/starter` body `{"preset": "all"}` or
  `{"preset": "increments", "tagSetId": "<id>"}` or
  `{"preset": "increments", "tagSet": {"word": "INC", "from": 1, "to": 6}}` (id/name derived
  server-side, A3), each increments
  body with `"withAll": true|false` (missing = `true`, so an old or hand-written client never
  leaves RFIs unlisted); access
  `edit_settings` for both presets; increments body optionally `"withoutIncrementField": true`
  (converge r4.1); 409 `not_synced` (increments, before the first sync), 409
  `increment_field_missing` (increments, field missing/ambiguous, no flag); 409 `views_exist` when any shared view
  exists; 409 `view_id_used` (defensive, see generated ids); 409 `conditions_not_enabled` when
  the project is not in conditions mode; the route writes views, so it must **not** match
  `runtime._NO_PREWARM` (the pre-warm should rebuild after it); 422
  `invalid_tag_set` (messages) / `bad_request`; 201 `{"views": [...view_json], "notices": [...]}`;
  audit: one `views_created_from_starter {preset, count, tagSet}` plus the per-view
  `view_created` rows the store already writes.

### Task A1: create projects in conditions mode **[HOT: db, pg_store, fakes, test_store_contract]**

**Before any A1 edit:** tag the current `release/next2` commit (small-batch merged, migration 17)
`retire-before` (local, not pushed; §4 Proof tags, used by the Monday proof §4a step 3).

**Files:** no `backend/db.py` change and no migration (§2 item 1; the migration-list tests stay
at small-batch's `list(range(1, 18))`);
`backend/pg_store.py:687-703` (`create_project` INSERT adds `conditions_mode`),
`backend/pg_store.py:593-635` (`register_existing`: `conditions_mode='conditions'`,
`highlight_source='rules'`), `backend/store.py:1815-1821, 1905-1913` (docstrings),
`tests/fakes.py:544` (and fakes `register_existing`), `tests/test_store_contract.py`,
`tests/test_projects_cli.py` (expectations on `highlight_source` "legacy").

**Interfaces:** unchanged signatures. `Store.create_project(...)['conditions_mode'] == 'conditions'`.

- [ ] **Step 1: failing tests** (contract, both stores):
  `test_new_project_starts_in_conditions_mode`,
  `test_new_project_has_no_views_and_default_rules` (scope `NYA_SCOPE`, no `received:rfi` doc,
  `received_definition` == `DEFAULT_RECEIVED`, `list_views` empty),
  `test_register_existing_uses_conditions_and_rules`,
  `test_new_project_mode_audit_unchanged` (exactly one `project_created` audit row, no
  `conditions_mode_set`),
  `test_create_project_names_conditions_mode_in_sql` (PG: the stored row is `conditions` even
  though `information_schema.columns.column_default` for `projects.conditions_mode` is still
  `'legacy'::text`, which proves the INSERT names the column; the fake's `create_project` sets it
  explicitly too, its column default unchanged). No permanent "no migration" test (it would
  break when internal-columns adds 18); the Phase A PR Step 0 / pre-PR assert covers it. Grep `grep -rn "'legacy'" tests | grep -iE "default|conditions_mode"`
  (or the Grep tool; `rg` is not on PATH in Git Bash) for tests pinning the old default.
- [ ] **Step 2:** `poetry run pytest -n auto tests/test_store_contract.py -q`: the new tests FAIL.
- [ ] **Step 3: implement.** The INSERT names the column (`conditions_mode` = `'conditions'`
  literal in SQL, not a parameter from input).
- [ ] **Step 4:** fix the existing tests that assumed `legacy` for a *new* project. Grep
  `grep -rn "create_project" tests | grep -v fakes` (also
  `grep -rn "create_project" frontend/src --include=*.test.js --include=*.test.jsx`, no `**` globs:
  Git Bash has no `globstar`), then per test either call
  `store.set_conditions_mode(pid, "legacy", "test")` (legacy-path tests, until Phase C deletes
  them) or update the expectation. Do **not** change `conditions_cli` legacy tests
  (`test_conditions_cli.py:75,192,265`), which set up legacy projects on purpose; give them an
  explicit `set_conditions_mode(..., "legacy")` fixture step.
- [ ] **Step 5:** `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local
  poetry run pytest -n auto` green; then (no `-n`, own test DB, §2 item 1b)
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local PG_TEST_DB=cadocmgr_test_retire poetry run pytest -rs tests/test_store_contract.py tests/test_projects_cli.py -q`
  green with no `db` test skipped (§2 item 1b).
- [ ] **Step 6: commit** `feat(projects): new projects start in conditions mode`

**What can go wrong**
- *Sync on a fresh conditions project with no views:* `sync.load_scope`
  (`sync.py:384-403`) compiles the empty scope. Nothing reads views in sync. The prewarmer's
  entry point is "first shared view" (CLAUDE.md, `GroupPrewarmer`), and with none it must skip
  quietly. Test `test_prewarm_skips_project_without_views` (`tests/test_views_prewarm.py`).
- *The old API instance creates a project during the deploy swap* → `legacy` (column default,
  no migration). Caught by the Phase A post-deploy read-only check (fix: `conditions_cli mode
  --project <id> conditions --confirm`), later by gate G-C0 and the C2 loud fallback. The setup
  page also shows conditions settings only in conditions mode (`ProjectSetupPage.jsx`
  `showConditionSettings`), so an admin would notice. Mitigation in
  Task A4: the Views section shows `This project still uses the old increment setup. Ask an admin to switch it.`
  when `GET /views` returns `mode != "conditions"` (the loud path, not hidden).
- *No schema change means no migration lock risk* on `projects` (the dropped migration 20's
  ACCESS EXCLUSIVE lock would have made queued requests hit their 5 s statement timeout).
- *Tests that relied on the default silently change meaning:* Step 4 makes each one explicit.
  The reviewer checks the diff for `set_conditions_mode(…"legacy"…)` additions, and every one
  must sit in a legacy-path test that Phase C deletes.

### Task A2: increment preset module (move the current rule out of `conditions_legacy`)

**Files:** Create `backend/conditions/presets.py`; Modify `backend/conditions_legacy.py` (import
`increment_base_filter`, `column_keys`, `view_columns` (as `legacy_columns`), `DEFAULT_FIELDS`
from presets; keep the old names as aliases until Phase C), `backend/classify.py` (re-export
`parse_view_increment` / `VIEW_RE` from `conditions/tags.py`), `backend/views.py:38-39` (import
`column_keys` from presets and `parse_view_increment` from `conditions.tags`),
`backend/app_conditions.py:56` (import `view_columns` from presets; used by `_view_json` :188 for
every view in the listing), `backend/conditions/tags.py` (gains `VIEW_RE` +
`parse_view_increment`, moved verbatim from `classify.py:81, 245-250`; tags.py imports nothing
from classify, so no cycle); Test `tests/test_conditions_presets.py` (new),
`tests/test_conditions_tags.py` (added cases), `tests/test_conditions_legacy.py` (unchanged, must
stay green). After A2 no conditions-mode code path imports `classify` or `conditions_legacy`
except legacy-only paths C2 deletes (`views.py` `classify` / `collect_evidence` /
`evidence_signature` in the legacy branch; `app_conditions.py:824` `mirror_config`;
`app.py:667-668` `_mirror_into_views`).

**Interfaces:**
```python
# backend/conditions/presets.py (pure, no I/O)
def increment_base_filter(n: int, increment_key: str | None, tag_set: dict) -> dict
    # tag_set = the saved tag-set JSON (TagSet.to_json shape). Every has_tag leaf uses
    # tag_set["id"]; the settled (_review) and _shares loops run over
    # range(values.from, values.to + 1) (never the fixed _INCS = range(1, 7)); leaf labels use
    # tag_set["word"]. ValueError when n is outside from..to.
    # == conditions_legacy.legacy_base_filter(n, key) when tag_set == LEGACY_TAG_SET and key is a str;
    # key None: the same rule with the type as the only reference (no dropdown leaves)
def increment_views(tag_set: dict, increment_key: str | None, columns: list[dict]) -> list[dict]
    # [{"id": new_view_id(f"{word} {n}"), "name": f"{word} {n}", "visibility": "shared",
    #   (generated id: slug + 6 random hex, store.new_view_id; never a fixed `inc-N`)
    #   "filter": {"v": 1, "kind": "rfi", "root": {"all": []}}  (empty, as legacy_view writes it,
    #   conditions_legacy.py:199; converge r4.2), "base_filter": increment_base_filter(n, key,
    #   tag_set), "query": "", "columns": columns, "position": i}]
    # Membership comes only from the base filter (include + review listed, as UCSF): views.py
    # drops a row failing `filter` before placing it (:1893, :2417, :2451), so a narrowing filter
    # naming the Increment field would survive the A3 `increment-rules` rebuild (which rewrites
    # base_filter only) and hide field-only RFIs for good.
    # The A3 route appends all_rfis_view(columns) at position N when withAll (default true).
def all_rfis_view(columns: list[dict]) -> dict
def starter_columns(catalog) -> list[dict]   # default columns + the two NYA date columns
def column_keys(columns) -> list[str]         # moved verbatim from conditions_legacy:188
def view_columns(fields, catalog=None) -> list[dict]
    # == conditions_legacy.legacy_columns, moved verbatim (renamed) with its helpers
    # _field_meta, _is_label, _BUILTINS (conditions_legacy.py:135-185) and DEFAULT_FIELDS
    # (:139; pinned to frontend fieldDefaults.js); starter_columns builds on DEFAULT_FIELDS
# backend/conditions/tags.py (added)
VIEW_RE; def parse_view_increment(view) -> int | None   # moved verbatim from classify.py:81, 245-250
    # used by views.py _alias (:1681-1683, the "INC3" spellings of ?view=) after C2
```
Today `legacy_base_filter` is hard-wired to the `inc` tag-set id (`_tag`,
`conditions_legacy.py:61`, `LEGACY_TAG_SET["id"]`) and values 1..6 (`_INCS`, :30, used by
`_review` :76-77 and `_shares` :94-96). The move is therefore not verbatim for these three
helpers: they take the tag set as a parameter (`conditions_legacy` keeps calling them with
`LEGACY_TAG_SET`, so its output is byte-identical; `legacy_base_filter_v1` stays frozen as is).
`TagSet.from_json` bounds values to the set's from/to (`conditions/tags.py:76-81`) and the engine
looks up `ctx.tag_sets[leaf.tag]` (`engine.py:253`), so a hard-wired `inc` / 1..6 would fail to
compile for a `phase` set (`review_rules_unusable`, group served degraded) and miss INC 7+
mismatches for INC 1..10.

- [ ] **Step 1: failing tests:**
  `test_increment_base_filter_equals_legacy_for_inc_1_to_6` (for n in 1..6, for a real key and
  None: `presets.increment_base_filter(n, k, LEGACY_TAG_SET) == conditions_legacy.legacy_base_filter(n, k)` for
  str keys);
  `test_increment_base_filter_uses_tag_set_id_and_range` (tag set `phase` 1..4: every leaf's
  `tag` is `phase`, every leaf value is within 1..4, and both rules compile in a context holding
  only that tag set);
  `test_increment_base_filter_wide_range_sees_inc_7` (tag set `inc` 1..10: an RFI titled
  "INC 7" whose Increment field says INC 3 is `review` in view 7 and view 3 through the compiled
  rule, as `classify.mismatch` would say);
  `test_increment_base_filter_refuses_n_outside_range` (ValueError);
  `test_increment_base_filter_without_field_matches_classify` (table of RFIs: the
  `classify.classify(ev, n)` bucket with **empty options** == the compiled preset's bucket; reuse
  the cases of `tests/test_classify.py` for title/type/question, including ranges "INC 2-4",
  "INC 3 - 4th floor", misspellings and question-only mentions);
  `test_increment_views_use_tag_set_word_and_range` ("Phase", 1..4 -> 4 views named
  "Phase 1".."Phase 4", ids match `^phase-\d-[0-9a-f]{6}$`);
  `test_increment_views_ids_are_generated_never_fixed` (two calls give disjoint ids; no id
  equals `{tagSet}-{n}`; ids are slug+hex, never UUIDs);
  `test_increment_views_filter_is_empty_like_legacy` (converge r4.2: for n in 1..6, with a real
  key and with None: `presets.increment_views(LEGACY_TAG_SET, k, cols)[n-1]["filter"] ==
  conditions_legacy.legacy_view(n, None, increment_key=k)["filter"]`, i.e. `{"all": []}`);
  `test_starter_columns_include_required_nya_dates`;
  `test_all_rfis_view_has_no_base_filter`;
  `test_view_columns_equals_legacy_columns` (saved fields with raw-id labels, missing types,
  duplicates, with a catalog and without: `presets.view_columns(f, cat) == conditions_legacy.legacy_columns(f, cat)`),
  `test_default_fields_pinned` (presets `DEFAULT_FIELDS` is `conditions_legacy.DEFAULT_FIELDS`);
  in `test_conditions_tags.py`: `test_parse_view_increment_moved` ("INC 3", "inc3", " INC 6 " ->
  n; "INC 7", "Custom Search", None -> None; `classify.parse_view_increment is tags.parse_view_increment`);
  `test_conditions_modules_do_not_import_legacy` (AST scan: `app_conditions.py` has no
  module-level import from `classify` / `conditions_legacy`; `views.py` imports
  `parse_view_increment` and `column_keys` from their new homes).
- [ ] **Step 2:** run, FAIL. **Step 3:** implement by moving code (no rewrite).
  `conditions_legacy` re-exports, so `inc-rule` / `migrate-legacy` stay byte-identical.
  **Step 4:** `poetry run pytest -n auto` green, including `tests/test_conditions_legacy.py`.
- [ ] **Step 5: commit** `refactor(conditions): increment view preset outside the legacy module`

**What can go wrong**
- *The `None`-key rule is not the same as classify without a dropdown*: the test against classify
  is the oracle. Any differing case stops the task and goes to the user (it would also change how
  a second project's RFIs are bucketed).
- *A reused view id resurrects old decisions/visits* (`view_decisions` and `user_visits` outlive
  `delete_view`): starter ids come from `new_view_id` (random suffix), so a delete-then-recreate
  never reuses an id; A3 also refuses an id that already has decision/visit rows. A name clash with
  an existing view hits the store's `DuplicateName`, and the transaction rolls back as a whole.
- *The tag set's misspellings list is project data:* the preset uses only the saved tag set (the
  A3 default "INC" tag set copies `LEGACY_TAG_SET.misspellings`, generic typos of the word, and
  the user can edit them in Tags). Q5 asks whether that default is OK.

### Task A3: `POST /views/starter` **[HOT: store, pg_store, fakes, test_store_contract]**

**Files:** Modify `backend/app_conditions.py` (route declared before `/views/{view}`, like
`/views/order` at :649), `backend/store.py` + `backend/pg_store.py` + `tests/fakes.py`
(`create_views_atomic(pid, kind, views: list[dict], by, *, require_no_shared=True) -> list[dict]`:
one transaction, `SELECT … FROM projects WHERE id = %s FOR UPDATE` (the lock order of
`_lock_project`, `pg_store.py:681`), refuse with `ViewsExist` when a shared view exists, insert
all, audit each `view_created` + one `views_created_from_starter`; refuse with `ViewIdUsed`
when any `view_decisions` / `user_visits` row exists for a new id; no internal-columns check,
its columns bind by `(view_id, view_created_at)`); `backend/errors.py`
(`ViewsExist`, `ViewIdUsed`); Test `tests/test_app_conditions.py`, `tests/test_store_contract.py`,
`tests/test_runtime.py` (or wherever `_NO_PREWARM` is tested).

Tag set path: when the body has `tagSet` (not `tagSetId`), the route first saves the tag set
through the same function the `PUT /settings/tags` route uses (`_add_settings_routes`,
`app_conditions.py:845+`: version check, sync lock wait up to `SETTINGS_LOCK_WAIT` 20 s, audit
`tag_sets_updated`, rescope). Factor the PUT body into `_save_settings(store, ctx, name, value,
version)` and call it from both places. Then it creates the views.
The inline body's tag set gets: `word` = the body's word (trimmed), `values` = from/to,
`id` = slug(word) with the same rule as the UI's `assignTagSetIds` (`lib/conditionsSetup.js:185`:
lowercase, non `[a-z0-9]` runs to `-`, trimmed, 30 chars, `tags` when empty), so "INC" -> `inc`,
"Phase" -> `phase`; `name` = `Increment` when the word folds to `INC` (as `LEGACY_TAG_SET`),
else the word; `misspellings` = `LEGACY_TAG_SET.misspellings` for INC, else `[]` (Q5).
`tag_set_exists` (409, nothing written) fires when a saved tag set already has that id **or**
the same folded name; the UI then re-reads the tag sets and retries with `tagSetId`.

- [ ] **Step 1: failing tests** (`test_app_conditions.py`):
  `test_starter_all_creates_one_shared_view`,
  `test_starter_increments_with_existing_tag_set`,
  `test_starter_increments_creates_tag_set_then_views`,
  `test_increment_starter_leaves_no_rfi_unlisted` (store with RFIs NYA took part in: one naming
  INC 2, one naming no increment anywhere, one naming only "Phase 9"; increments preset with
  the body's `withAll` **omitted**: every in-scope RFI id is in the union of the created views'
  "All" groups, and the views are `INC 1..6` + `All RFIs`),
  `test_increment_starter_without_all_creates_only_increments` (`"withAll": false` -> N views,
  no `All RFIs`),
  `test_starter_refuses_when_shared_views_exist` (409 `views_exist`, nothing written),
  `test_starter_refuses_in_legacy_mode` (409 `conditions_not_enabled`),
  `test_starter_access` (parametrized role rows x preset `all` / `increments`: staff 403,
  unassigned principal 403, pm 201, assigned principal 201, admin 201; matches `access.py`
  `edit_settings`),
  `test_starter_route_triggers_prewarm` (`views/starter` does not match `runtime._NO_PREWARM`;
  any edit to that regex appends an alternative to the then-current text, never restates it),
  `test_starter_missing_increment_field_notice` (converge r4.1: synced project, no Increment
  field: without the flag 409 `increment_field_missing` with the exact `warning()` text,
  nothing written; with `"withoutIncrementField": true` 201 + notice text exact, no ids;
  parametrized missing / ambiguous),
  **converge r4.1 additions:** `test_starter_increments_refused_before_first_sync` (no
  `finish_sync` success row: increments -> 409 `not_synced`, no tag set saved, no views, no
  audit; `all` -> 201; after `store.finish_sync(pid, "incremental", "ok", …)` the increments
  preset proceeds),
  `test_views_listing_flags_increment_views_built_without_field` (starter with the flag
  before the field was named; then seed the catalog with one custom field named "Increment":
  `GET /views` marks every `INC n` view `rulesWithoutIncrementField: true` + the notice; a view
  whose base filter was edited is not marked; without a resolvable field nothing is marked),
  `test_increment_rules_rebuild` (POST `/views/increment-rules`: the base filters now equal
  `increment_base_filter(n, key, tag_set)`, versions bumped, one `view_updated` per view + one
  `increment_rules_rebuilt`, decisions kept, listing no longer marks them, each view's `filter`
  is still the empty `{"all": []}`, and (converge r4.2) an RFI whose title, type and question name
  no increment but whose Increment field says INC 3 is absent from every INC view before the
  rebuild and listed (`include`) in the INC 3 view group after it; a stale version or a
  view no longer flagged -> 409 `view_changed`, nothing written; sync lock held -> 409
  `sync_running`; a role without `edit_rules` in `access.py` (unassigned Principal) -> 403),
  `test_increment_rules_route_triggers_prewarm`.
  The other starter tests that use the increments preset run on a project with a recorded
  sync success and a catalog holding one "Increment" field (shared fixture
  `_synced_project_with_increment_field` in `test_app_conditions.py`).
  `test_starter_views_compile_for_any_tag_set` (parametrized: `{"word": "Phase", "from": 1, "to": 4}`
  and `{"word": "INC", "from": 1, "to": 10}`: 201, the saved tag set id is `phase` / `inc`,
  every created view's group request serves **undegraded** (no `review_rules_unusable`), and
  for INC 1..10 an RFI titled INC 7 with Increment field INC 3 is in review in `INC 7`),
  `test_starter_tag_set_exists` (a saved set with id `inc`, or a set named "inc" with another
  id, then an inline INC body -> 409 `tag_set_exists`, nothing written),
  `test_starter_tag_set_sync_running` (lock held -> 409 `sync_running`, the same code the settings
  route returns (`app_conditions.py:870-873`; `busy` is the 503 download code), nothing written);
  contract: `test_create_views_atomic_all_or_nothing` (second view duplicate name -> nothing
  stored), `test_create_views_atomic_concurrent_second_refused` (PG variant: two threads, one
  wins, the other gets `ViewsExist`),
  `test_starter_after_delete_has_no_old_decisions` (create starter views, decide an RFI in one,
  record a visit, delete every shared view, run the starter again: the new views have new ids and
  no decisions or visits), `test_create_views_atomic_refuses_used_id` (a pre-existing
  `view_decisions` row for the id -> `ViewIdUsed`, nothing stored).
  (Converge r4.1: A3 Files also cover the `GET /views` flag + notice in `_view_json` / the
  listing and the `POST /views/increment-rules` route in `app_conditions.py`; no new store
  method: `sync_health`, `update_views` and the catalog read exist.)
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local poetry run pytest -n auto`
  green; PG run (§2 item 1b) of `tests/test_store_contract.py tests/test_app_conditions.py`
  green with no `db` test skipped.
- [ ] **Step 5: commit** `feat(views): starter views for a new project`

**What can go wrong**
- *Tag set saved, then the view insert fails* (two transactions): the tag set stays, which is
  harmless (Tags shows it) and the retry uses `tagSetId`. The UI handles the 409
  `tag_set_exists` by re-reading the tag sets and retrying with the id, once, quietly.
- *Rescope after the tag-set save runs a sync-locked step:* a sync is running → `sync_running` (409)
  after 20 s (the shared settings-save helper returns the existing code); the UI shows the existing
  `lib/setup.js` copy `A sync is running — try again in a minute.` (`describeSetupError` path).
- *View-generation caches:* the view inserts move `view_generation` (views are a context input)
  → the prewarmer rebuilds on its next pass (write-route debounce 3 s). Nothing extra.
- *Huge N* (`to` = 500): the tag-set validator bounds the range (reuse its existing limit). If it
  has none, add `to - from <= 30` with message `Up to 30 increments.`

### Task A4: setup "Views" section, checklist step, MainPage empty state (frontend; impeccable → taste)

**Files:** Create `frontend/src/components/setup/ViewsSection.jsx`,
`frontend/src/lib/starterViews.js` (+ `__tests__/starterViews.test.js`); Modify
`frontend/src/pages/ProjectSetupPage.jsx` (render between Fields and ConditionSettings when
`conditionSettings` is shown; pass the listing it already loads at :129-158),
`frontend/src/lib/setupChecklist.js` (+ test), `frontend/src/components/setup/SetupChecklist.jsx`
(`views` prop), `frontend/src/pages/MainPage.jsx` (empty state when conditions and
`listing.views.length === 0`; also the `?edit=views` deep link below), `frontend/src/App.jsx`
(the Views section's Edit views calls an `onEditViews` prop: App sets `page` to null and passes
MainPage a one-shot `initialEdit="views"`), `frontend/src/lib/viewGroups.js` or a new
`lib/emptyViews.js` (words), new `frontend/src/lib/editLink.js` (+ test): pure
`initialEditSheet({search, initialEdit, canEditRules})` -> `"views"` | `null` (`edit=views` in
the URL or `initialEdit`, only with `edit_rules` in conditions mode; any other value -> `null`)
and `withoutEditParam(url)`. MainPage inits `showConfig` (:231) from it (ConfigTab opened on
"Edit views") and removes `edit` from the URL once on mount (`history.replaceState`, as App does
for `acc` at :120-122), so a reload does not reopen it; without `edit_rules` no panel opens and
the list shows as usual.

View-model (`starterViews.js`, pure): `starterCards({canEditSettings, tagSets})`
(no cards without `edit_settings`)
→ cards with exact copy; `starterRequest(card, form)` → request body;
`describeStarterError(err)` → copy for `views_exist` (`Views were just created by someone else.` + reload),
`tag_set_exists`, `sync_running` (the existing `lib/setup.js` copy), `view_id_used` (`Couldn't create the views. Try again.`; a retry
generates new ids), `invalid_tag_set` (server messages), `conditions_not_enabled`
(`This project still uses the old increment setup. Ask an admin to switch it.`), and network
errors (generic).

UI/UX pass (decisions to carry into impeccable):
- Two cards side by side ≥ 640 px, stacked below. Each card has a one-line "what you get"
  (`One list of every RFI NYA took part in.` / `One view per increment, with a review pile for RFIs whose increment tags disagree.`)
  and a primary button `Create this`. The increments card has the inline form (Word, From, To)
  only when no tag set exists, otherwise a select of tag sets (names, never ids). Below the
  form, the checkbox `Also create "All RFIs" (every RFI, increment or not)`, checked by default;
  unchecked shows the warning line `RFIs that name no increment won't be in any view.` (linked
  to the checkbox with `aria-describedby`). Success toast counts every created view.
- After success: a toast `Created {n} views.`, the section re-renders as the list, the
  checklist step ticks, and focus moves to the section heading (keyboard users).
- Busy state on the pressed button only; the other card is disabled while a request runs.
  Errors show inline in the card (`Note tone="error"`), never only as a toast.
- Read-only users see the list (or `No views yet.`) without the cards.
- Labels/inputs associated; numbers `inputMode="numeric"`; From ≤ To validated client-side with
  the server as the source of truth.

- [ ] **Step 1: failing vitest tests:** `starterCards shows no cards without edit_settings`,
  `emptyViews shows the setup button only with manage_members` (Staff: text
  `A PM or admin sets up this project's views.`, no button),
  `starterRequest builds tagSet body when none saved`, `starterRequest uses tagSetId when one saved`,
  `starterRequest sends withAll true by default and false only when unchecked`,
  `starterCards shows the no-increment warning only when All RFIs is unchecked`,
  `describeStarterError maps every code`, `checklistSteps adds Create the views (todo/done/unknown/checking)`,
  `readyToActivate needs views`, `progressText counts 5 required`,
  `emptyViewsText for editors and viewers`,
  `initialEditSheet from ?edit=views opens views with edit_rules`,
  `initialEditSheet ignores edit=views without edit_rules`, `initialEditSheet ignores other values`,
  `withoutEditParam removes only edit`;
  converge r4.1: `starterCards disables the increments card until the first sync` (sync step
  not `done` -> increments card `disabled` with `Run the first sync before creating increment views.`,
  the All RFIs card enabled), `starterRequest adds withoutIncrementField only after the confirm`,
  `describeStarterError maps not_synced and increment_field_missing` (the latter returns the
  server message plus the `Create without the Increment field` action),
  `incrementRulesNotice shows the rebuild button only with edit_rules` (from the listing's
  `rulesWithoutIncrementField` marks). `ViewsSection` / `ViewsConfig` render that notice;
  `starterCards` takes `syncDone` (the checklist's sync step state).
- [ ] **Step 2:** FAIL. **Step 3:** implement (impeccable before, taste after).
- [ ] **Step 4:** `npx vitest run && npm run lint && npm run build` green; browser check against
  the local API (`AUTH_MODE=dev`): new project → setup → both starters (on two projects), double
  click, second tab 409, sync-lock busy (start `backend.sync --every` in another shell), keyboard
  only, 375 px width; Edit views from the setup section opens ConfigTab on "Edit views" (PM), a
  Staff user's `?edit=views` shows the plain list, and a reload after either has no `edit` param;
  a "Phase 1-4" starter project's views open undegraded. Converge r4.1: a new local project has
  no ACC sync (Q8 default), so the check first sees the disabled increments card, then marks the
  project synced on `cadocmgr_dev` only (`poetry run python -c` opening the local store and
  calling `store.finish_sync(pid, "incremental", "ok", {}, [], None, None)`), sees the
  `increment_field_missing` confirm and creates with it. The `Use the Increment field` notice
  and rebuild are checked in the browser only if the local project's catalog can be given a
  custom field named "Increment" without ACC (catalog write on `cadocmgr_dev`); otherwise the
  API tests above cover them and the PR description says so.
- [ ] **Step 5: commit** `feat(setup): views section with starter views and checklist step`

**What can go wrong**
- *Checklist step 5 blocks activating an existing setup-status project* that the admin means to
  activate before views exist: intended, because the page would be empty. The step links to the
  section.
- *Increment views created before the field exists* (converge r4.1): refused before the first
  sync, need an explicit confirm after it, and stay flagged in the listing with a one-click
  rebuild once the catalog resolves the field; they never silently stay on the type-only rule.
- *The listing request fails:* the step shows "unknown" (no false "done"). Activation stays
  enabled only when every required step is `done` (existing rule).
- *MainPage empty state flashes during the cached-listing → fresh-listing swap*
  (`MainPage.jsx:216-221`): show the empty state only when the **fresh** listing says zero views.

### Phase A PR

- [ ] Branch `feat/new-projects-conditions` from the integration branch `release/next2`
  **after small-batch has merged into it** (§2 item 1a). Step 0 gate (stops the task when
  false): on the base, `poetry run python -c "from backend import db; assert db.MIGRATIONS[-1][0] == 17"`;
  re-grep every §1 anchor by name (line numbers are hints); tasks A1→A2→A3→A4 in order.
  Before the PR, the same assert still holds on the branch (A adds no migration).
- [ ] Merge `feat/new-projects-conditions` into `release/next2` after the review round;
  Phase B then branches from it (consistency pass: B-D follow A on the same branch).
- [ ] **(you, after Monday)** PRs to `main` in build order (TODO "For Monday" item 1), each
  merge = deploy, each with your OK.
- [ ] **(you, read-only, after deploy)** `SET default_transaction_read_only = on; SELECT id, name,
  conditions_mode FROM projects WHERE conditions_mode <> 'conditions';` on live → expected no
  rows (UCSF is `conditions`). A row created during the swap → `conditions_cli mode --project
  <id> conditions --confirm` from a deployed-`main` worktree while C2 is not deployed yet, else
  `projects_cli set-conditions-mode --project <id>` (C2's escape hatch) (user OK).
- [ ] Full Postgres suite in the background; Codex + Claude review in parallel; one fix round.
- [ ] **Merge gate = the local browser check** (Task A4 Step 4: `AUTH_MODE=dev`, `cadocmgr_dev`)
  plus **user OK to merge**. Merge = deploy, so nothing on the deployed app can gate the merge.
  After deploy: a **read-only** smoke check on UCSF only (open the main page, one view group,
  setup page renders the Views list with its 6 views and no starter cards). No live test project:
  there is no project delete route, and after migration 17 its audit rows are permanent. A live
  test project only with the user's explicit OK and a clear name (`ZZ test - delete me`).
- [ ] After merge: update `CLAUDE.md` (Projects/setup: new projects start in conditions mode;
  `POST /views/starter`) and `docs/TODO.md`; ff-only local `main`.

---

## Phase B — retire the catalog axis (Piece 2 Task 17) — **approved to build (2026-12-05); merge after the Monday re-check**

### Task B0: gates (local copy of live; repeated on Monday, §4a)

- [ ] **G-B0 Azure setting:** `MSYS_NO_PATHCONV=1 az webapp config appsettings list -g
  projectfinder -n nya-cadocmgr-api --query "[?name=='FIELD_CATALOG_SOURCE']"` → empty or
  `catalog`. If `legacy`: stop and ask (it would mean live runs the legacy source today).
- [ ] **G-B1 Increment options identity** (temporary read-only command, deleted in B2):
  `catalog_cli legacy-check --project <id>` prints, for the project's Increment field (found by
  name), the field-list options (`fields.increment_options(key)`) vs the catalog's
  `option_labels()[key]`: equal ids with equal folded labels → `same`; otherwise every
  difference as `option "<label>" only in field list` / `named "<a>" in field list, "<b>" in catalog`
  (labels only, no option ids printed). Exit 1 on any difference. On difference: fix the catalog
  data (Setup → Fields rename) first, never the code (user decision 2, 2026-12-01).
  **Catalog-only options (converge r4.2):** an option id only the catalog has prints
  `note: option "<label>" only in catalog (added in ACC)` and does **not** fail the gate (B2 makes
  the catalog the source; stored conditions-view rules keep option ids, so a new option moves no
  RFI between INC buckets). Only field-list-only options and renamed options fail. Known case: the
  local copy's catalog holds `INC 8` for UCSF's Increment field (`ba7a05f1-...`), the field list
  INC 1-6 only (verified on `cadocmgr_dev` 2026-12-05). Tests
  `test_legacy_check_catalog_only_option_is_note` (catalog = field list + one extra option: exit
  0, one note line naming the label, no id printed), `test_legacy_check_renamed_option_fails`,
  `test_legacy_check_field_list_only_option_fails` (exit 1). Monday Q14 asks the user to confirm;
  default meanwhile: note, not failure.
- [ ] **G-B2 learned labels covered:** the same command checks that every `attribute_labels` row
  (attr and option) has a catalog display name for that key/option. Exit 1 lists the uncovered
  labels by name. Fix: `catalog_cli seed-legacy` (still present, idempotent) or a manual name.
- [ ] G-B0 in this build: the user confirmed `FIELD_CATALOG_SOURCE` is unset (2026-12-05); the
  `az` read is step 1 of the Monday re-check (§4a).
- [ ] Run G-B1 / G-B2 on the local copy (`ENV_FILE=<main checkout>/.env.local`), from the branch.
  Commit `feat(catalog): legacy-check gate` on `release/next2` (tier "small fix": one Codex review)
  and tag that commit `retire-gates` (local tag, not pushed) so the Monday re-check can rerun the
  command after B2 deletes it.

**What can go wrong:** the copy can be days old: the Monday re-check reruns the gates on a fresh
copy (§4a step 3); no branch code ever runs against live. The command must be read-only: test `test_legacy_check_writes_nothing` asserts the
store saw no write calls (fake with write methods raising).

### Task B1: frontend stops using `/rfis/attributes` (impeccable/taste not needed: no visible change)

**Files:** Modify `frontend/src/lib/fieldCatalog.js:11, 166-216, 241-270` (delete
`legacyPickerFields`, `readCachedLegacyFields`, the 404 fallback; on `/fields` failure keep the
existing "saved custom columns are skipped" behaviour; one-time `localStorage.removeItem` of the
legacy key), its tests.

- [ ] Tests: `fieldCatalog: /fields 404 does not call /rfis/attributes`,
  `fieldCatalog: legacy cache key removed on load`, existing
  `first visit with /fields failing and no cached catalog` still passes (Piece 2 review focus 5).
- [ ] `npx vitest run && npm run lint && npm run build`; commit
  `refactor(fields): frontend reads only the field catalog`. Merge B1 into `release/next2`
  before B2 (it reaches `main` in the same or an earlier PR; the old route stays, B3 is next
  release).

### Task B2: backend removes the legacy catalog **[HOT: store, pg_store, fakes, test_store_contract]**

**Runs after C3** (converge r3; §4 Branch bases): Step 0 asserts `backend/classify.py`,
`backend/conditions_legacy.py`, `tests/test_classify.py` and `tests/test_conditions_legacy.py` are
already gone; if not, stop and report (never rewrite a classifier test here).

**Test fixture for the Increment options:** add `fx.INCREMENT_OPTIONS_MAP` to `tests/fixtures.py`
(UCSF's Increment option id -> label map, copied verbatim from `fieldList.json`
`custom_groups[fx.INCREMENT_ATTR]["options"]` before the file is deleted) and a helper
`fx.seed_increment_catalog(store, pid)` that writes those names into the project catalog for
`fx.INCREMENT_ATTR` (as `named_fields.increment_field` now reads the catalog). Every remaining test
that imported `backend.fields.increment_options` or read `fieldList.json` is repointed to these:
after C2 the expected set is `tests/test_views.py` (shared-helper tests left by C2, e.g. the
`:667` detail-order case and `:855`, replaced below), `tests/test_views_conditions.py` (`INC_FIELD`
= `IncrementField(fx.INCREMENT_ATTR, fx.INCREMENT_OPTIONS_MAP)`), `tests/conftest.py`,
`tests/test_catalog.py`, `tests/test_fields.py`, `tests/test_import_acc_export.py`,
`tests/test_lookups.py`, `tests/test_snapshot_cli.py`, `tests/test_views_incremental.py`,
`tests/test_conditions_project.py`, `tests/test_conditions_cli.py` (any import left after C2).
A file outside this list that the Step 1 grep hits: stop and report.

**Files:** Delete `backend/catalog_legacy.py`, `backend/userInput/fieldList.json`,
`tests/test_catalog_legacy.py`; Modify `backend/catalog.py` (rows in §1a), `backend/fields.py`
(delete the functions in §1a; the formatter at :238-245 requires `options`),
`backend/named_fields.py:14, 59-70` (`options = catalog.option_labels().get(key)`; docstring:
the user decision now holds by data, see G-B1), `backend/views.py` (§1a lines; `_detail_order`
keeps only the catalog order), `backend/import_acc_export.py` (known names/options from the
catalog only; no `merge_attribute_labels` call; the id-free summary is unchanged),
`backend/catalog_cli.py` (delete `seed-legacy` and `legacy-check`),
`Store.set_catalog_names` (drop `"seed"`), `backend/snapshot_cli.py` (delete `AXES["catalog"]`,
`NOTES["catalog"]`, `--catalog-source`), `backend/lookups.py`, `backend/flags.py`,
`backend/acc/fields.py:44`, `backend/app.py:1118` (wording), `tests/live/test_live.py` (reads
`BUILTIN_RFI_FIELDS`), tests listed below, `CLAUDE.md` (remove `FIELD_CATALOG_SOURCE`,
`seed-legacy`, the `prove --axis catalog` paragraph, `fieldList.json` in Architecture and Custom
attributes).

`FIELD_CATALOG_SOURCE` still set in an environment: `backend/settings.py` logs one WARNING at
startup `FIELD_CATALOG_SOURCE is retired and ignored` (loud, not a startup failure: a leftover
Azure setting must not take the API down). Test `test_retired_catalog_source_env_warns`.

- [ ] **Step 1:** `grep -rn "fieldList\|load_field_list\|attribute_labels(\|option_labels(\|field_catalog(\|custom_field_order\|increment_options\|FIELD_CATALOG_SOURCE\|default_source\|catalog_source\|catalog_legacy\|LEGACY_VERSION\|seed-legacy\|\"seed\"" backend frontend/src tests`
  must list only the code being removed, the `Catalog.attribute_labels/option_labels` methods and
  the test files named in "Test fixture for the Increment options" above (repointed in Step 2).
  `tests/test_classify.py` must not appear (deleted in C2). Write the list into the PR description.
- [ ] **Step 2: failing/updated tests:** `test_increment_field_options_from_catalog` (replaces
  `test_increment_options_stay_field_list_only`, the pinned user decision; G-B1 proved the data
  equal), `test_import_known_names_from_catalog_only`,
  `test_import_does_not_write_attribute_labels`, `test_load_catalog_has_no_source_param`,
  `test_detail_order_is_catalog_order`, `test_set_catalog_names_rejects_seed`,
  `test_snapshot_axes_without_catalog`. Tests that monkeypatched `FIELD_CATALOG_SOURCE=legacy`
  (Piece 2 Task 16 note) either seed the catalog or are deleted with the legacy assertions.
- [ ] **Step 3:** remove; **Step 4:** `pytest -n auto` green; PG variants of
  `test_store_contract.py`, `test_catalog*.py`, `test_import_acc_export.py`, `test_views*.py`
  touched files.
- [ ] **Step 5: proof (local copy of live):** use the existing `cadocmgr_dev` copy (refreshed
  2026-12-05); **no refresh during the build** (`local_db_refresh.py` dumps live; it runs only in
  §4a step 3, Monday, with the user's OK, where this proof is rerun on the fresh copy);
  from a worktree at the commit just before B2 (C3 merged; not `main`, which lacks small-batch and
  A-C) `snapshot_cli take --project <ucsf> --out backups/retire-B-before.json`;
  from the branch `take --out backups/retire-B-after.json`; `compare` → identical (exit 0). Any
  line: stop and report.
- [ ] **Step 6: commit** `refactor(catalog): remove fieldList.json and the legacy field path`

**What can go wrong**
- *An RFI's Increment cell or the INC 3 export shows a different label:* G-B1 equality makes it
  impossible for UCSF; the B2 proof's `values` section catches any other label change.
- *`IncrementField.options` gains catalog-only options* (converge r4.2): for UCSF, `INC 8` (added
  in ACC, catalog only) becomes an option. After C2 nothing that buckets RFIs in conditions mode
  reads `IncrementField.options` (stored view rules carry option ids; the map names cells and
  exports, and the leaves of increment views built after B2), so no existing RFI moves; an RFI
  tagged INC 8 shows "INC 8" instead of an unnamed option. The B2 proof (`compare`) confirms no
  bucket moved; a `values` line for an INC 8 cell is this intended change: name it in the PR as
  expected (stop if any other line appears), never a silent pass.
- *A new project's import now learns fewer names:* before, the field list (UCSF's ids) leaked into
  every project's known names (`attribute_labels()` without a project). Removing it is a
  correctness fix (nothing project-specific in code). Pinned by
  `test_import_other_project_does_not_see_ucsf_names`.
- *`attribute_labels` reads elsewhere:* `rfi_columns`/`lookups` were moved to the catalog in
  Piece 2. Step 1's grep proves it. The table stays (schema contract later), and its
  platform-change clear (`pg_store.py:759`) and generation entry (`pg_store.py:285`) stay
  harmlessly.
- *Rollback:* revert B2 (the files come back with git). There is no data change. The
  `attribute_labels` rows are unchanged, so the legacy source would work again.

### Task B3 (one release after B1 is deployed; **not built in this round**): remove the `/rfis/attributes` alias

**Files:** `backend/app_fields.py:2, 102-130, 232-250`, `backend/app.py:1096, 1109` comments,
`tests/test_app_fields.py`. Test `test_rfis_attributes_route_gone` (404, and `/rfis/{rfi_id}`
with id `attributes` → the normal 404 for an unknown RFI, not a 500). Commit
`refactor(fields): drop the /rfis/attributes alias`. Built in the release after this one deploys
(together with the removal of the two `/config/increments` stubs C2 leaves).

---

## Phase C — retire `legacy` / `shadow` modes, increments config, classifier — **approved to build (2026-12-05); merge after the Monday re-check**

### Task C0: gate (local copy of live; repeated on Monday, §4a)

- [ ] **G-C0:** read-only `psql` on the local copy (`cadocmgr_dev`; live on Monday, §4a):
  `SELECT id, name, conditions_mode, highlight_source FROM projects;` → every row `conditions`.
  Also `SELECT count(*) FROM views WHERE id ~ '^inc-[1-6]$' AND base_filter IS NOT NULL` per
  project and `conditions_cli inc-rule --project <id>` (dry run, from the branch before C2, on the
  local copy) → every view `current`. A project not in conditions mode: run its migration first (condition-builder
  runbook: `migrate-legacy` → `prove --axis conditions` identical → `mode conditions --confirm`)
  **before** this phase, while the tools still exist.
- [ ] **G-C1 decisions parity** (so stopping the `review_decisions` mirror loses nothing that
  matters): read-only query: count of `view_decisions` rows for `inc-N` with no
  `review_decisions` row (same rfi, increment N) and the reverse. It is informational and
  printed to the user. Under Q3 option (a) nothing is ported.
- [ ] `pg_dump` backup of live by the user before the PR carrying C2 merges (Monday, §4a step 4;
  `backups/cadocmgr-pre-retire-C-<date>.dump`). Not a build gate.

### Task C1: frontend drops the INC (legacy) flow (impeccable → taste for the touched screens)

**Files:** Delete `frontend/src/lib/increments.js` (+ tests); Modify `pages/MainPage.jsx` (§1b
lines: `LEGACY_LISTING`, increments localStorage (remove the key once), the INC load effect
:398-427, legacy save :607-660, legacy names/errors :664-708, `isConditionsMode` checks),
`components/ConfigTab.jsx` (remove "Increment settings"; "More view settings" opens Edit views
only), `components/ColumnsPanel.jsx:50, 74` + `lib/columnsPanel.js:115` (save only via the view
PUT), `hooks/useView.js` (by id only), `lib/viewCache.js`, `pages/ProjectSetupPage.jsx:129-158`
(condition settings shown for `manage_members` without the mode check; a non-`conditions` mode
in the listing shows the loud note from A1), `lib/setup.js` (`setupLaterItems`).

- [ ] Tests (vitest): `columnsPanel saves through the view PUT only`,
  `MainPage view-model: /views 404 is an error, not legacy`,
  `setup: non-conditions listing shows the switch note`, existing conditions tests unchanged.
- [ ] `npx vitest run && npm run lint && npm run build`; browser check (UCSF copy locally): open
  each INC view and group, Accept/Reject/Undo, Table columns save, export, detail panel, a
  stale `?view=INC%203` URL (by name → alias).
- [ ] Commit `refactor(views): frontend uses saved views only`. Merge C1 into `release/next2`
  before C2.

**What can go wrong**
- *Bookmarks with the old by-name view param* (`?view=INC 3`): the server alias `_alias` stays
  (conditions mode), so they still open. Pinned by `test_view_by_name_alias_in_conditions_mode`
  (exists in `test_app_conditions.py:400`; keep the conditions half).
- *A user with the increments localStorage cache* (`MainPage.jsx:101-110`): removed once on load.
  Nothing reads it.

### Task C2: backend removes legacy/shadow modes, increments config, classifier **[HOT: store, pg_store, fakes, test_store_contract]**

**Files:** Delete `backend/classify.py`, `backend/conditions_legacy.py` (after A2 moved what
stays: `increment_base_filter`, `column_keys`, `view_columns` + helpers, `DEFAULT_FIELDS` in
`conditions/presets.py`, `parse_view_increment` in `conditions/tags.py`; a conditions-mode
import of either module still left at C2 is a stop-and-report, never improvised), `tests/test_classify.py` (cases live on, frozen, in `tests/data/legacy_oracle.json`, read by
`test_conditions_presets.py` and `test_conditions_tags.py`; Step 0), `tests/test_conditions_legacy.py`; Modify (lines in §1b)
`backend/views.py`, `backend/app.py` (`/config/increments` both routes, `_mirror_into_views`,
admin health `conditionsShadow`), `backend/app_conditions.py` (`_mirror_increments` and its
callers; `_mode` (:116-121) stops calling `effective_mode` and reads the raw column,
`(project or {}).get("conditions_mode") or "legacy"`, so a non-conditions row is still refused
for settings writes and the starter (409 `conditions_not_enabled`), and the `GET /views`
listing's `mode` (:601) still reports it, which keeps the A4/C1 "old increment setup" note live;
only view serving uses `effective_mode`'s ERROR-logged fallback),
`backend/conditions/project.py:360-366` (`effective_mode` per §1b), `backend/conditions/tags.py:4, 25`
(docstrings), `backend/store.py` + `pg_store.py` + `fakes.py` (delete the shadow methods,
`get_decisions`, `decide_atomic`, and the `mirror` parameter of the view-decision write;
`set_conditions_mode` refuses non-`conditions`), `backend/conditions_cli.py` (delete
`migrate-legacy`, `mode`, `inc-rule`, their helpers), `backend/snapshot_cli.py`
(`AXES["conditions"]`, `--conditions-mode`, `:307` increments read), `backend/fields.py`
(`strip_increment_terms` if now unused), `CLAUDE.md` (Increments, Groups "Legacy-mode projects
are unchanged; shadow…", CLIs; add `projects_cli set-conditions-mode --project <id> [--by <upn>]`,
converge r4.1), tests: `test_views.py` (legacy-path tests deleted; tests of
shared helpers kept), `test_snapshot_cli.py`, `test_conditions_cli.py`, `test_app.py`,
`test_app_conditions.py`, `test_views_conditions.py`, `test_highlights.py` (cases built with
`conditions_mode="legacy"` rebuilt in conditions mode), `test_conditions_project.py:247-249`,
`tests/test_sync.py` (converge r3, below); the other importers of `conditions_legacy`:
`tests/test_views_groups_perf.py` (lines 10, 38-52: the R5 timing baseline `widened=False` uses
`L.legacy_scope` / `legacy_received` / `legacy_view` / `LEGACY_TAG_SET`),
`tests/test_views_incremental.py`, `tests/test_store_contract.py`, `tests/test_snapshot_cli.py`,
`tests/test_views_conditions.py`, `tests/test_app_conditions.py`. The legacy rule *data* those
tests need (narrow scope, v1 received rule, a `legacy_view`-shaped view, the `inc` tag set) moves
verbatim into `tests/fixtures.py` (test-only, no production import), so the timing test keeps
its "within 20 % of the narrow scope" baseline; retiring that relative budget for an absolute one
needs the user's OK (not proposed).
**Converge r4.1 Files (added):** `tests/test_conditions_tags.py` (imports `backend.classify` as
`C` and `tests.test_classify` as `TC` at module level, reads its cases from `test_classify.py`
parametrize marks, `test_classify_suite_*`, `C.normalize is T.normalize`, the `C.text_evidence`
assert at :75), `tests/test_conditions_presets.py` (A2's live oracles `classify.classify`,
`conditions_legacy.legacy_base_filter` / `legacy_columns` / `DEFAULT_FIELDS`), new
`tests/data/legacy_oracle.json` (frozen expected values, Step 0), `backend/projects_cli.py` +
`tests/test_projects_cli.py` (the `set-conditions-mode` escape hatch).
**Interface (converge r4.1):** `projects_cli set-conditions-mode --project <id> [--by <upn>]`
sets `conditions` through `store.set_conditions_mode(pid, "conditions", by)` (audited
`conditions_mode_set`, the store method that still accepts `conditions`); unknown project ->
exit 2 with a plain message; a row already `conditions` -> no write, no audit, exit 0. `--by`
defaults to the same value the other `projects_cli` commands use.
**Sync behaviour changes in C2, not C3 (converge r3):** `sync.py:395` sets `self.scope_mode =
cproject.effective_mode(project)`, so once `effective_mode` returns `conditions` for a legacy or
shadow row, the sync already runs such a row on the conditions scope (`scoped` at `sync.py:377-378`
is true whenever the scope compiles). `backend/sync.py` is **not** edited in C2; C3 only removes the
now-dead `scope_mode == "legacy"` branches and renames the fallback. C2 edits `tests/test_sync.py`:
`set_scope(..., mode)` (`:921-927`) stops calling `set_conditions_mode` for `legacy` (it now refuses)
and uses `fakes.force_conditions_mode(store, PID, mode)`; `test_legacy_mode_search_bodies_unchanged`
(`:948-964`) is replaced by `test_legacy_row_syncs_on_conditions_scope` (a row forced to `legacy`
with a stored scope `status in closed`: full/incremental search bodies are the conditions-mode ones,
not the `assignedTo` reconcile); `:990` and `:1344` comments/assertions that rely on legacy mode are
rebuilt in conditions mode or deleted as legacy-only (named in the PR description). Any test pinned
to legacy by A1 Step 4 via `set_conditions_mode(..., "legacy")` moves to `force_conditions_mode` in
the same commit. Spec line for C2: "From C2 on, `effective_mode` decides `sync.scope_mode`; a
non-conditions row syncs on its scope."
**Internal-columns artifacts:** none (consistency pass 2026-12-05: internal-columns is built
after this phase and never adds `legacy_mode` branches, a `mirror_config` filter or a `mode legacy`
warning). **`/config/increments`:** C2 reduces both routes to stubs (GET returns the stored
`config:increments` document unchanged, POST always answers 410 `{"error": "retired"}`), with no
import of `classify` / `conditions_legacy`; test `test_config_increments_stubs`. They are removed
with B3 in the next release (stale browser tabs, review focus 5).

- [ ] **Step 0 (converge r4.1; before any deletion, same commit as C2): freeze the oracles.**
  While `classify` / `conditions_legacy` / `tests/test_classify.py` still exist, write
  `tests/data/legacy_oracle.json` with a one-off `poetry run python -` heredoc (not committed as
  a script) holding: (a) `typos` = `TC.TYPOS`; (b) `text_evidence`: for every text of
  `test_conditions_tags.py`'s `CLASSIFY_TEXTS` (the `TC` parametrize texts plus its literal
  extras), `[(ev.raw, sorted(ev.incs), _KIND[ev.kind])]` of `C.text_evidence(text, "title")`, plus the
  `"INC2/1NC3"` case; (c) `buckets_without_field`: each RFI case of
  `test_increment_base_filter_without_field_matches_classify` with its `classify.classify(ev, n)`
  bucket for n 1..6; (d) `legacy_base_filter`: `{n: legacy_base_filter(n, KEY)}` for n 1..6 and
  the test key; (e) `view_columns`: each input of `test_view_columns_equals_legacy_columns`
  with its `legacy_columns` output; (f) `default_fields` = `conditions_legacy.DEFAULT_FIELDS`.
  Run the A2/tags tests once against the live oracles **and** the JSON (both must agree), then
  rewrite: `test_conditions_tags.py` drops `from backend import classify as C` and
  `from tests import test_classify as TC`, builds its suite from the JSON,
  `test_classify_suite_through_generic_parser` compares `T` against the frozen triples (renamed
  `test_tag_parser_matches_frozen_suite`), `test_classify_suite_is_not_empty` checks the JSON
  list, the `C.text_evidence` assert at :75 uses the frozen value, and
  `test_classify_shares_normalize` (`C.normalize is T.normalize`) is deleted (nothing to share);
  `test_conditions_presets.py` compares `presets.increment_base_filter(n, KEY, LEGACY_TAG_SET)`,
  the no-field buckets, `view_columns` and `DEFAULT_FIELDS` with the JSON (`LEGACY_TAG_SET`
  comes from `tests/fixtures.py`, moved there in this task); `test_parse_view_increment_moved`
  keeps its value asserts and drops `classify.parse_view_increment is tags.parse_view_increment`.
  Only then delete the modules and `test_classify.py`. (A2 may write the presets tests against
  the JSON from the start; either way no test imports a deleted module after C2.)
- [ ] **Step 1:** `grep -rn "classify\|conditions_legacy\|legacy_base_filter\|is_candidate\|config/increments\|\"increments\"\|shadow\|SHADOW\|set_conditions_mode\|conditions_mode=\|decide_atomic\|get_decisions\|migrate-legacy\|inc-rule" backend frontend/src tests`
  → only code being removed, the highlight shadow (Phase D), the C3 sync fallback and the two
  `/config/increments` stubs. `/rfis/attributes` stays (B3, next release). `presets.view_columns`
  and `tags.parse_view_increment` (moved in A2) are kept, not removed.
- [ ] **Step 2: tests:** `test_effective_mode_legacy_row_serves_conditions_and_logs_error`
  (caplog ERROR once per project per process),
  `test_settings_put_on_legacy_row_after_c2` (legacy row: settings PUT and `POST /views/starter`
  -> 409 `conditions_not_enabled`, nothing written; `GET /views` -> `mode: "legacy"`; a view
  group still serves through the conditions path). A legacy row is made without
  `set_conditions_mode` (it now refuses): in the fake through a test-only helper
  `fakes.force_conditions_mode(store, pid, mode)` (sets `store._projects[pid]["conditions_mode"]`);
  in the PG contract variant by direct SQL `UPDATE projects SET conditions_mode = 'legacy'
  WHERE id = %s` through the test pool (the CHECK allows it until Phase E), `test_set_conditions_mode_refuses_legacy`,
  `test_admin_health_flags_non_conditions_project` (`conditionsMode: "legacy"` still shown for
  that row, so ops sees it), `test_config_increments_stubs` (GET unchanged document, POST 410),
  `test_view_decision_writes_only_view_decisions`,
  `test_view_cache_key_without_mode_override` (no `nya:` clause: internal-columns is built after
  this plan, so `nya:` keys and `split_fields` don't exist yet; that assertion belongs to the
  internal-columns plan Task 4),
  `test_prewarm_records_from_previous_version_still_parse` (a stored record with
  `"shadow": true` keys loads),
  `test_snapshot_axes_only_none_left` (`prove` rejects `--axis conditions` with exit 2 and a
  plain message),
  converge r4.1: `test_projects_cli_sets_conditions_mode` (row forced to `legacy` via
  `fakes.force_conditions_mode`; run `set-conditions-mode`: row is `conditions`, exactly one
  `conditions_mode_set` audit row; a second run writes nothing and exits 0; unknown project
  exit 2), PG variant via the direct-SQL legacy row.
- [ ] **Step 3:** remove; **Step 4:** `ENV_FILE=<main checkout>/.env.local poetry run pytest -n auto`;
  PG run (§2 item 1b, `-rs`) of every touched test file, no `db` test skipped; must stay green
  (converge r4.1): `tests/test_conditions_tags.py` and `tests/test_conditions_presets.py` on the
  frozen JSON, with no `import` of `backend.classify`, `backend.conditions_legacy` or
  `tests.test_classify` left in `tests/` (`grep -rn "classify\|conditions_legacy" tests` -> only
  `fixtures.py` comments / data names);
  `ENV_FILE=C:/Users/abindal/Documents/00_Python/CA_document_manager/.env.local poetry run pytest -rs -m timing tests/test_views_groups_perf.py`
  (no `-n`, on its own: timing tests skip under `-n`; the file uses `InMemoryStore`, so no
  `PG_TEST_DB`) green against the moved fixtures, **with zero skipped and the p95 lines
  printed**; a skip is a failed step.
- [ ] **Step 5: proof:** on the existing `cadocmgr_dev` copy (refreshed 2026-12-05; no refresh
  during the build, §4a step 3 reruns it on a fresh copy on Monday); `take` from a worktree at the
  commit just before C2 (C1 merged), then from the branch → `compare` identical
  (views, values, fields, scope, received, groups). Also `snapshot_cli moves` before → after:
  no move. Any line → stop.
- [ ] **Step 6:** commit `refactor(conditions): remove the legacy increment mode`. B3 is **not**
  built in this round (next release, with the `/config/increments` stubs; Q12): `/rfis/attributes`
  (`app_fields.py`) and the two `/config/increments` stubs must still exist after C2.

**What can go wrong**
- *A `legacy` row exists after all* (gate missed it, or an old instance created it): it is served
  by conditions code with zero views, so the main page shows the A4 empty state, admin health
  shows `conditionsMode: "legacy"`, and the server logs ERROR. Data is unchanged. Fix:
  `UPDATE` is not possible through the CLI anymore, so C2 keeps one escape hatch:
  `projects_cli set-conditions-mode --project <id>` (sets `conditions`, audited), tested by
  `test_projects_cli_sets_conditions_mode` (built in C2: Files, Interface and Step 2 above,
  converge r4.1).
- *Decision freshness on `inc-N` views changes:* view decisions already use the v2 signature
  (`_decide_view`), so `legacy_signature_fresh` is only a converter helper. The B/C proof's
  `decisionStale` check in `views` catches a change.
- *`review_decisions` stops getting writes, and its rows stay counted in `_GEN_CONTEXT`*
  (`pg_store.py:279`): the generation only reads, which is harmless. It is removed with the
  table in Phase E.
- *Rollback:* revert C2 (and C1). The code supports legacy again, but `config:increments` and
  `review_decisions` miss everything decided/saved after C2 (Q2). Conditions mode keeps working
  either way.
- *Test churn hides a behaviour change:* the review focuses on the deleted test list. Each deleted
  test must be legacy-only (named in the PR description with why), and conditions-path
  equivalents must exist.

### Task C3: sync — legacy scope mode branches **[HOT: sync.py, store, pg_store, fakes]** (separate PR, last in C)

**Files:** `backend/sync.py:38-49 (docstring), 360-403 (scope_mode), 875-882, 1018-1026,
1546-1556, 1592-1595`, `backend/rfi_rules.py:33, 81-83` (rename `legacy_in_scope` →
`fallback_in_scope`; `is_candidate` stays as its implementation), `backend/store.py:1573-1574`
(`candidate_ids` / `open_candidates`: keep, documented as the unusable-scope fallback),
`tests/test_sync.py`.

Spec: `scope_mode` is always `conditions`. When the scope does not compile (an edited scope
referencing a removed field), the sync keeps today's fallback: assigned to the connected account
plus the existing warning (run status `warning`). The fallback is a degradation path, not a mode,
and dropping it would make a broken scope silently stop syncing RFIs (against "never stop
functioning").

- [ ] Tests: `test_sync_unusable_scope_falls_back_and_warns` (exists in spirit; rename),
  `test_sync_scope_mode_always_conditions`, `test_sync_reconcile_uses_scope_not_candidates`.
- [ ] `ENV_FILE=<main checkout>/.env.local poetry run pytest -n auto`; PG run (§2 item 1b, `-rs`)
  of `tests/test_sync.py`, no `db` test skipped.
- [ ] **Real-sync check before merge to `main` (Monday; needs the user's OK, Q8: it uses NYA's ACC
  account, read-only; not a build gate, the build commits C3 on green tests):** the local refresh deletes the copied tokens, so connect ACC on the local app
  instead (APS creds in `.env.local`, `APS_REDIRECT_URI=http://localhost:8000/callback`,
  `TOKEN_ENC_ALLOW_PLAINTEXT=1`, Setup → Connect on `cadocmgr_dev`). Then (converge r4.2: proof
  tags as in §4a step 3; never `main`, which lacks migration 17 and small-batch, and never
  `release/next2` HEAD, which by Monday holds stages 3-6): from a worktree at the commit just
  before C3 (`retire-c3^`): `backend.sync --project <ucsf> --mode incremental`, `--mode full`,
  `snapshot_cli take --out backups/retire-C3-before.json`; refresh the DB, reconnect, repeat from
  a worktree at tag `retire-c3` (`retire-C3-after.json`); `snapshot_cli compare` identical and
  the two `sync done` count lines equal (changed close to 0 on the second run). A `main` vs HEAD
  compare may be run afterwards as informational only (§4a). If the user declines the local
  connection: say so in the PR and rely on the post-merge check only.
- [ ] **Merge window:** C2 and C3 merge only on a weekday between 06:00 and 18:00 PT (the
  scheduler runs incrementals 06-20 PT, full syncs 01-05 PT). **Done** = one incremental
  `sync done` without ERROR within 10 minutes of deploy (press Sync now if none fires) **and** the
  next nightly full sync with changed close to 0 and no ERROR. Either failing → revert C3 at once.
- [ ] Commit `refactor(sync): one scope path; the assigned-to-NYA rule is only the fallback`;
  tag that commit `retire-c3` (local, not pushed, as B0's `retire-gates`; converge r4.2).

**What can go wrong:** sync is the riskiest file in the repo. It is kept separate so a revert is
small, and it merges only after C2 has been live for a day with clean sync logs.

---

## Phase D — retire legacy highlights (highlight-rules Task 12)

### Task D0: gate (local copy; repeated on Monday, §4a)
- [ ] **G-D0:** read-only `SELECT id, highlight_source FROM projects` on the local copy → all
  `rules` (live on Monday); local `take` shows the `highlights` section for every view.

### Task D1: remove the legacy flag path **[views.py, store, pg_store, fakes]**

**Files:** Delete `backend/flags.py`, `backend/userInput/flags.json` (then the empty
`backend/userInput/`), `backend/highlights_legacy.py`, `tests/test_flags.py`,
`tests/test_highlights_legacy.py`, `tests/test_highlights_equivalence.py`; Modify
`backend/highlights.py` (§1c), `backend/views.py` (§1c; `NotCacheable` stays only if another
cause remains, otherwise it is deleted with the prewarm "uncacheable groups" sentence in CLAUDE.md),
`backend/app.py:1067, 1073-1075`, `backend/highlights_cli.py` (delete `import-legacy`;
`set-source` refuses `legacy`), `store.set_highlight_source` refuses `legacy`,
`backend/snapshot_cli.py` (`AXES` now empty → delete `prove`'s axis machinery, or keep the
command with no axes and a clear message; prefer deleting `prove` (Q6)), `CLAUDE.md`,
frontend: any `legacyInactive` / flags warning copy (`grep -rn "flags inactive\|WARN_FLAGS" frontend/src`).

- [ ] Grep gate: `grep -rn "flags.json\|backend.flags\|from backend import flags\|WARN_FLAGS_INACTIVE\|highlights_legacy\|highlight_shadow\|SHADOW\|legacy_inactive\|highlight_source=" backend frontend/src tests` → only removed code.
- [ ] Tests: `test_highlights_rules_only`, `test_legacy_highlight_row_served_as_rules_and_logs_error`,
  `test_group_cache_never_not_cacheable_for_highlights`, `test_set_highlight_source_refuses_legacy`.
- [ ] Proof: local `take` from a worktree at the commit just before D1 (B2 merged), then from the
  branch → `compare` identical.
- [ ] Commit `refactor(highlights): remove flags.json and the legacy flag path`; then tag the D1
  commit `retire-after` (local, not pushed; §4 Proof tags) before internal-columns branches.

**What can go wrong:** groups that were uncacheable (legacy + rules shadow) become cacheable, so
prewarm now builds them. That is intended. The prewarm budget (12 a pass) is unchanged. Rollback:
revert.

---

## Phase E — later, separate plan (listed so nothing is forgotten)

One release after D and with the user's OK; needs `GRANDFATHERED_THROUGH` raised for one
reviewed migration:
- Drop `projects.conditions_mode`, `projects.highlight_source` (and their CHECKs), `app_config`
  rows `increments`, `shadow:conditions`; `attribute_labels` (+ `DATA_TABLES`,
  `PROJECT_DATA_TABLES`, `_GEN_CONTEXT`, platform clear, `local_db` copy list); decisions per
  Q3; `rfi_derived.received_at` after copying v2 where empty; `activity.received_at`.
- `register-existing` / `unregister-existing` + `LEGACY_CONNECTION_ID` (pre-projects, done).
- **Audit-log trigger (TODO #3, migration 17) interaction:** only `db.truncate_all` (tests;
  bypass via `SET LOCAL cadocmgr.allow_audit_truncate`, small-batch plan) touches `audit_log`.
  `unregister_existing` deletes rows of several tables but **not** `audit_log`
  (`pg_store.py:658-662`: catalog tables, `views`, `highlight_rules`, `projects`), and neither
  does the platform-project change (`pg_store.py:756-759`). The local refresh drops and recreates
  the database and restores with `pg_restore` (triggers load in post-data) and scrubs only
  `SCRUB_TABLES = (acc_credentials, oauth_states)` (`local_db.py:56`); `local_db.delete_sql`
  (`:194`) is only that helper, so the refresh needs no trigger bypass. Nothing in Phases A-D
  deletes or updates audit rows. Phase A adds INSERT-only audit actions
  (`views_created_from_starter`).

---

## Open questions for the user (Monday)

Consistency pass 2026-12-05: Q2, Q7, Q9 and Q10 are answered by the user's decisions / build order
(marked below); Q12, Q13 and Q14 (converge r4.2) are new. All are collected in `docs/TODO.md` "For Monday".

1. **New project views (Phase A):** no view at creation, with the setup page offering "All RFIs"
   or "Increment views", and the checklist requires one (proposed). Or create "All RFIs"
   automatically?
2. **(Answered 2026-12-05: legacy is retired, cleanup approved; kept for the record.)**
   **Point of no return (Phase C):** after C2, switching a project back to *legacy* would show
   stale increment configs and miss newer decisions (conditions mode keeps working, and a code
   revert is still possible). OK?
3. **Decisions table end state:** the 2026-12-01 decision 1 was "port `view_decisions` into
   `review_decisions`". Proposed now: (a) stop writing `review_decisions` in C2, keep
   `view_decisions` as the only table, and drop `review_decisions` in Phase E. This is simpler,
   and nothing reads it after C. Or (b) the original port?
4. **Starters on a project that already has views:** offer "Add increment views" later, or
   never (edit views by hand)?
5. **Default tag set** created by the increments starter: word `INC`, 1-6, and UCSF's
   misspellings list (`Increment`, `I NC`, `LNC`, `1NC`, `|NC`, `INK`, `IMC`, `ICN`, `NC`) as
   editable defaults. OK, or start with no misspellings?
6. **`snapshot_cli prove`** has no axes left after D. Delete the command, or keep it for future
   axes?
7. **(Answered 2026-12-05: B-D are built right after A, stage 2.)** **Timing:** Phase B right
   after A, or wait for the second project to be set up on A first?
8. **Local ACC connection for the C3 sync check:** connect NYA's ACC account to the local app
   (read-only sync on `cadocmgr_dev`, plaintext tokens in a private local DB) so the sync change
   is proven before merge? Recommended: yes, once, for C3 only; disconnect afterwards.
9. **(Answered 2026-12-05 by the build order: retire A-D right after small-batch.)** **Order:**
   retire A (now code only, no migration) stacks right after release/next2 and
   small-batch, **before** internal-columns and people-directory, on `release/next2` (§2 item
   1a), so the second project starts in conditions mode with starter views. Recommended: yes.
   The alternative (A last, after people-directory) leaves any project created meanwhile in
   legacy mode with only the CLI to fix it.
10. **(Answered by the build order: the import follows people-directory.)** **Excel-log import
   ordering:** the import plan (not yet written; orchestrator) goes after
   people-directory. Should it also go before retire A (both touch the store hot files)?
   Recommended default (updated round 3): no; A now goes right after small-batch and does not
   wait for it; the import follows people-directory (it maps Engr initials to people).
11. **RFIs in no view (any project, any views):** the increments starter now adds "All RFIs" by
   default, but a PM can uncheck it, or later delete "All RFIs" / narrow filters by hand, and
   then an RFI NYA took part in can sit in no view, with no count anywhere. Add a PM/Admin
   coverage notice `N RFIs NYA took part in aren't in any view` (listed by number, like the
   other coverage notices)? Recommended: yes, as a small follow-up item after Phase A (it needs
   a scope-minus-union-of-view-filters count per view generation; not built in A).

12. **Route removals next release:** B3 (`/rfis/attributes` alias) and the two `/config/increments`
   stubs stay until the release after this one deploys, so a days-old browser tab keeps working.
   Default: as stated. Alternative: remove them now (one deploy; an old tab gets a 404 that the
   error copy handles).
13. **Monday live re-check (§4a):** OK to run it before the first PR of this plan (az settings read,
   read-only `psql`, `local_db_refresh.py --yes` from live, the gates and proofs rerun on the fresh
   copy, `pg_dump` before C2's PR)? Default meanwhile: nothing touches live; nothing merges.
14. **Increment options only in the catalog (G-B1, converge r4.2):** UCSF's Increment field has
   `INC 8` in ACC (catalog) but not in `fieldList.json`. After B2 it is a named option (cells and
   exports show "INC 8"; no existing RFI changes bucket). OK, or should a catalog-only option fail
   the gate until you review it? Default meanwhile: a `note:` line, the gate passes.

## Sources (coding-practice research)

- [Stale feature flags: cleanup with expiry dates](https://safeguard.sh/resources/blog/stale-feature-flags-cleanup-expiry-dates) — delete the code path first, ship and verify, then the stored flag.
- [Feature Flag Cleanup playbook (Featureflip)](https://featureflip.io/blog/feature-flag-cleanup/) — the check first, then the dead branch, in separate PRs.
- [Feature flag technical debt (GrowthBook)](https://www.growthbook.io/blog/engineering-guide-feature-flag-technical-debt) — confirm production state equals the value being hard-coded; remove tests, fixtures and docs too.
- [Feature flag code cleanup (Statsig)](https://www.statsig.com/blog/feature-flag-code-cleanup) — a dead branch is untested risk (Knight Capital).
- [Parallel Change / expand–contract (Martin Fowler)](https://martinfowler.com/bliki/ParallelChange.html) — expand, migrate callers, contract.

## Hardening log

Round 0 (2026-12-05):
- [major] Starter views reuse fixed `inc-N` ids and inherit old decisions/visits -> **applied**: generated ids (`new_view_id`), `ViewIdUsed` guard, `test_starter_after_delete_has_no_old_decisions` (Spec, A2, A3).
- [minor] New write routes vs `_NO_PREWARM` -> **applied** (this plan's part): `views/starter` must trigger the pre-warm, `test_starter_route_triggers_prewarm`, regex edits append only; small-batch / internal-columns / people own their own entries.
- [minor] Close the deploy-swap legacy window in the DB -> **applied**: expand-only migration (expected 20) `conditions_mode SET DEFAULT 'conditions'` in A1 (highlight_source already defaults to `rules`); §2 item 1 rewritten.
- [minor] Phase E audit-trigger note wrong about the local refresh -> **applied**: reworded (only `truncate_all` touches audit_log; refresh drops/restores).
- [minor] Cache-key edits collide with internal-columns -> **applied**: internal-columns merges first; C2 keeps `split_fields` first in `_group_result`, deletes the `nya:` filter with `mirror_config`, cache-key test asserts `nya:` keys don't move the key.
- [major] Starter permissions contradict `access.py` -> **applied**: `edit_settings` for both presets; role-row x preset `test_starter_access`; section on the setup page (`manage_members`).
- [major] Shared `cadocmgr_test` across parallel plans -> **applied**: §2 item 1b, own `PG_TEST_DB=cadocmgr_test_retire` per worktree, else the orchestrator's global PG lock.
- [major] No master order with internal-columns/people -> **applied**: §2 item 1a sequence + Step 0 line re-verification; C2 inventory and grep gate list the internal-columns artifacts. Writing the sequence into `docs/TODO.md` is left to the orchestrator (TODO.md is shared).
- [major] C3 has no real-sync check before merge -> **applied**: local ACC connection + incremental/full sync main vs branch + `compare` (user OK, Q8); weekday 06-18 PT merge window; done criteria incl. the next nightly full sync.
- [minor] Phase A merge gate on the deployed app impossible; throwaway project permanent -> **applied**: gate = local browser check; post-deploy read-only UCSF smoke; live test project only with explicit OK.
- [minor] C2 file list misses `conditions_legacy` importers; timing baseline silently lost -> **applied**: importers listed, legacy rule data moved to `tests/fixtures.py`, `pytest -m timing` step.
- [major] MainPage empty-state setup button shown to Staff who can't open setup -> **applied**: button only for `manage_members`; others read `A PM or admin sets up this project's views.`; vitest case.

Round 1 (2026-12-05):
- [major] Migration 20 has no `lock_timeout` (ACCESS EXCLUSIVE on `projects`, `statement_timeout = 0` in migrate, every route reads `projects`) -> **applied** (verified db.py:664, api_deps.py:33/105, runtime.py:31-33): `SET LOCAL lock_timeout = '5s'` first; shape test, objects-exist test, `test_migration_20_waits_at_most_lock_timeout`; bounded-503 note in §2 item 1 and A1 "What can go wrong". (People-directory's 19 is that plan's owner's fix.)
- [major] No plan schedules the Excel-log import -> **applied in part**: slotted into the §2 item 1a master order after people-directory, dependency on retire A stated, Q10; writing the import plan and the PM "new RFIs only" note belong to the orchestrator / internal-columns plan, not this one.
- [minor] Migration-number rule inconsistent ("next free number, expected 20") -> **applied**: fixed 20, no fallback (reason: `migrate()` skips recorded versions without comparing DDL), Step 0 gate `db.MIGRATIONS[-1][0] == 19`, `test_migration_20_objects_exist`; Q9 rewritten (swap numbers only before either is built).
- [major] Plans ignore unmerged `release/next2` (pg_store/store/fakes/contract/MainPage/ProjectSetupPage already changed) -> **applied** (verified: 11 commits, diff stat): release/next2 heads the master order; Step 0 re-greps anchors by name, §1 line numbers are hints; migration-list tests found by `grep -n 'list(range(1, '`; Phase A toasts via `hooks/useToast.js`.
- [major] Cross-plan gates need user deploys, unattended build stalls -> **applied**: stacked integration branch `release/next3`; A's Step 0 gate checks the base branch, not `main`; explicit **(you)** PR-to-main steps in stack order; B/C/D stated as non-stackable (live gates) with the build stopping after A.
- [major] Per-plan PG test DB not creatable unattended; worktrees lack `.env.local`; exported env vars don't persist / break `-n`; A1 Step 5 used shared `cadocmgr_test` -> **applied** (verified local_db.py:167 CREATEDB, pg_guard refuses env PG_TEST_DB with -n, no `.env.local` in plan worktrees): `createdb` as `cadocmgr_app` with `PGPASSWORD`; every PG command passes `ENV_FILE=<main checkout>/.env.local PG_TEST_DB=cadocmgr_test_retire` inline; A1 Step 5 fixed.

Round 2 (2026-12-05):
- [major] Excel log has one row per round (re-received RFIs); plans assume one row per RFI -> **applied (this plan's part)** (verified `inc3_log.py` returned_at = first response, response_text = latest; `history.py` `first_true_in_history`): §2 item 1a states retire leaves round semantics unchanged and the import may precede A only with a duplicate-number rule (latest round per field, others listed in the dry-run, never silent). The spec decision, export rounds flag and header note belong to internal-columns 8b / the spec / the import plan.
- [major] INC 3 log "Engr" has no owner -> **rejected for this plan** (not touched here; retire does not change `inc3_log.py` Engr), owner named in §2 item 1a as people-directory Task 9; the fix belongs to the people-directory / internal-columns plans and the spec.
- [minor] `rg` not on PATH in Git Bash, `\|` literal in ripgrep, `**` without globstar -> **applied**: A1 Steps 1 and 4 use `grep -rn ... | grep -iE "default|conditions_mode"` / `grep -v fakes`, frontend tests via `--include=*.test.js --include=*.test.jsx`; Grep tool allowed.

Round 3 (2026-12-05):
- [minor] Migration 20 `lock_timeout = 5s` equals the request `statement_timeout` (5 s, `app.py:158`), so queued requests fail instead of waiting -> **applied (superseded)**: verified; migration 20 is dropped entirely (next item), so no ALTER on `projects`, no lock window; §2 item 1 states why queued requests would have failed.
- [major] Phase A held behind internal-columns + people-directory only by its migration number; a second project created meanwhile starts in legacy -> **applied** (verified `create_project` INSERT omits `conditions_mode`, default `'legacy'` `db.py:401-402`, `migrate()` has no contiguity need, TODO Goal 2 "2nd project coming soon"): A1 code-only (`create_project` / `register_existing` write `conditions`), migration 20 + its shape/objects/lock tests removed, post-deploy read-only check added to the Phase A PR, master order now release/next2 -> small-batch -> retire A -> internal-columns -> people-directory; Step 0 asserts 17; Q9/Q10 updated; cross-plan edits (people-directory number list, internal-columns base, TODO, spec Constraints) listed in §2 item 1a for the orchestrator.
- [major] Increments starter can leave RFIs with no increment in no view -> **applied**: increments card adds `All RFIs` by default (`withAll`, missing = true), unchecking shows a warning; tests `test_increment_starter_leaves_no_rfi_unlisted`, `test_increment_starter_without_all_creates_only_increments`, two vitest cases; the general "in no view" coverage notice is Q11 (recommended follow-up).
- [minor] A3 `ViewIdUsed` conditional on internal-columns; §1b pg_guard sentence stale -> **applied** (verified internal-columns plan `view_created_at` binding, small-batch `TEST_DB_PATTERN`): no internal-columns check needed; §1b states the name must match `db.TEST_DB_PATTERN`.
- [minor] PG/timing commands without the inline prefix skip quietly -> **applied (this plan's part)**: §2 item 1b defines "PG run" with the full prefix and `-rs`, any skipped `db`/`timing` test = failed step; A1 Step 5, A3 Step 4, C2 Step 4 (timing run, in-memory, zero skips), C3 updated. The internal-columns and people-directory commands named in the finding belong to those owners.

Consistency pass (2026-12-05):
- consistency pass: user decisions applied (legacy retired, Phases A-D approved to build now, no live
  access / deploy / merge without the user); one integration branch `release/next2` (no next3/next4);
  build order small-batch -> retire A-D -> internal-columns -> instrumentation -> admin portal ->
  dashboard -> people-directory; migration numbers 17/18/19/20/21 in that order, each still checked as
  next free at build time; this plan owns none. Live gates G-B0..G-D0 rewritten to run on the local
  copy of live with a Monday live re-check (§4a, new); B/C/D stacked on `release/next2` instead of
  branching from deployed `main`; B0's command tagged `retire-gates` for the re-check; B3 and the
  `/config/increments` route removal deferred one release (C2 leaves stubs, `test_config_increments_stubs`);
  C2's internal-columns artifact list and grep terms dropped (internal-columns is built after); C3
  real-sync check and the `pg_dump` moved to Monday; Q2/Q7/Q9/Q10 marked answered, Q12/Q13 added.
- converge r1: B2/C2 Step 5 ran `local_db_refresh.py --yes` (dumps live) during the unattended build -> applied (both proofs use the existing cadocmgr_dev copy; the refresh stays only in §4a step 3, Monday).
- converge r1: C2 deletes classify/conditions_legacy while conditions code imports `legacy_columns` (app_conditions.py:56/188) and `parse_view_increment` (views.py:38, _alias :1681-1683) -> applied (A2 moves `legacy_columns` as `presets.view_columns` with `_field_meta`/`_is_label`/`_BUILTINS`/`DEFAULT_FIELDS`, `parse_view_increment`+`VIEW_RE` to `conditions/tags.py`, repoints both importers, pin tests; §1b and C2 Files updated).
- converge r1: C2 Step 6 "B3 rides along" contradicted the B3 deferral -> applied (sentence replaced: B3 not built this round; Step 1 grep note says `/rfis/attributes` and the stubs stay).
- converge r1: duplicate of the B3 finding -> applied (same edit).
- converge r1: A3/A4 starter sync-lock code `busy` (that is the 503 download code; settings route returns 409 `sync_running`, app_conditions.py:870-873) -> applied (test renamed `test_starter_tag_set_sync_running`, What can go wrong and `describeStarterError` use `sync_running` and the existing setup.js copy).
- converge r1: C2 `effective_mode` fallback made `_mode` stop refusing legacy rows and killed the listing note -> applied (option 1: `_mode`/listing read the raw column, only view serving uses the ERROR-logged fallback; `test_settings_put_on_legacy_row_after_c2`; legacy rows made via `fakes.force_conditions_mode` / direct SQL in PG). No new user-only questions.
- converge r2: increment preset hard-wired to tag set `inc` / 1..6 (verified `conditions_legacy.py:30,61,76-77,94-96`, `tags.py:76-81`, `engine.py:253`) -> applied (A2 interface `increment_base_filter(n, increment_key, tag_set)`: leaves use `tag_set["id"]`, loops over from..to; legacy pin kept with `LEGACY_TAG_SET`; tests `..._uses_tag_set_id_and_range` (phase 1..4 compiles), `..._wide_range_sees_inc_7`, `..._refuses_n_outside_range`).
- converge r2: inline `tagSet` body never said the saved id/name, so `tag_set_exists` had nothing to compare -> applied (A3: id = slug(word) as UI `assignTagSetIds`, "INC" -> `inc`; name `Increment` for INC else word; misspellings legacy list for INC else []; 409 on same id or folded name; tests `test_starter_views_compile_for_any_tag_set` (Phase 1..4, INC 1..10, undegraded) and `test_starter_tag_set_exists`).
- converge r2: duplicate of the tag-set finding (blocker variant) -> applied (same edits).
- converge r2: "existing" deep link `?page=main&edit=views` does not exist (verified App.jsx:32-34 `PAGES`, no `edit` param read in frontend/src) -> applied (spec says it is new; A4 builds `?edit=views` + in-app `onEditViews`/`initialEdit`: pure `lib/editLink.js` `initialEditSheet` / `withoutEditParam`, honoured only with `edit_rules`, cleared once; App.jsx/MainPage in Files; 4 vitest cases; browser check extended).
- converge r2: duplicate of the deep-link finding -> applied (same edits).
- converge r2: C2 `test_view_cache_key_without_mode_override` asserted `nya:` keys that don't exist until internal-columns (stage 3; verified no `nya:`/`split_fields` in release/next2 backend) -> applied (clause dropped; orchestrator: add that assertion to the internal-columns plan Task 4, not owned here). No new user-only questions.
- converge r3: B2 deletes `fieldList.json` / `fields.increment_options` while `tests/test_classify.py:10-19` reads the file at import and `test_views.py:11,59,994`, `test_views_conditions.py:20,28,100`, `test_conditions_cli.py:16,55` import it (verified on release/next2) -> applied (both fixes: order now A -> B0/B1 -> C1/C2 -> C3 -> B2 -> D1, B2 Step 0 asserts the classifier and its tests are gone; B2 adds `fx.INCREMENT_OPTIONS_MAP` + `fx.seed_increment_catalog` and names the remaining test files in the Step 1 grep expectations; orchestrator: the other plans' "views.py order" line still says A2 -> B2 -> C2 -> D1, stage-internal only, align when convenient).
- converge r3: Monday proof `main` vs `release/next2` HEAD would mix in stages 3-6 (internal-columns' "Back with NYA since" field in the `fields` section) -> applied (local tags `retire-before` (before A1, migration 17) and `retire-after` (D1 commit); §4a step 3 takes before first, then after, `compare` + `moves`; main vs HEAD only informational; in-build B2/C2/D1 proofs compare against the commit just before the task, not `main`).
- converge r3: C2 changes `sync.scope_mode` through `effective_mode` (`sync.py:395`) and breaks `tests/test_sync.py:921-927, 948-964` but did not list test_sync.py -> applied (test_sync.py in C2 Files; `set_scope` uses `fakes.force_conditions_mode`; `test_legacy_mode_search_bodies_unchanged` replaced by `test_legacy_row_syncs_on_conditions_scope`; C2 spec says sync behaviour changes from C2, `sync.py` untouched until C3, which only removes dead branches). No new user-only questions.
- converge r4.1: increments starter fixes the Increment-field lookup into stored rules before the first sync, so views stay type-only for good (verified `named_fields.py:38-45`, catalog from stored RFIs only, `setupChecklist.js:41-102` sync/fields steps untied to views) -> applied (spec: 409 `not_synced` + disabled card `Run the first sync before creating increment views.`; 409 `increment_field_missing` unless `"withoutIncrementField": true` behind a `Create without the Increment field` confirm; `GET /views` marks exact type-only preset views `rulesWithoutIncrementField` once the field resolves + `POST /views/increment-rules` rebuild under the settings lock via `update_views`, audited `increment_rules_rebuilt`; tests `test_starter_increments_refused_before_first_sync`, `test_views_listing_flags_increment_views_built_without_field`, `test_increment_rules_rebuild`, vitest disabled-card case; browser check marks the local project synced on `cadocmgr_dev`).
- converge r4.1: C2 deletes classify/test_classify while `test_conditions_tags.py` (:4, :6, :30-75, :214) and A2's `test_conditions_presets.py` use them as live oracles -> applied (C2 Step 0 freezes every oracle into `tests/data/legacy_oracle.json` before deletion; both files in C2 Files and rewritten on the frozen values; identity tests `C.normalize is T.normalize` and `classify.parse_view_increment is ...` deleted; Step 4 names both as must-stay-green with a no-import grep).
- converge r4.1: `projects_cli set-conditions-mode` escape hatch referenced (Phase A post-deploy, review focus 1, C2 What can go wrong) but built nowhere (verified absent in `backend/projects_cli.py`) -> applied (C2 Files + Interface + `test_projects_cli_sets_conditions_mode` in Step 2 + CLAUDE.md CLI line). No new user-only questions (the confirm/rebuild flow is the default; no Monday item).
- converge r4.2: A2 `increment_views` gave starter views a narrowing `filter` naming the Increment field that the `increment-rules` rebuild (base_filter only) never rewrites, so field-only RFIs stay hidden after the rebuild (verified `views.py:1893` drops rows failing `filter`; `conditions_legacy.py:199` writes `{"all": []}`) -> applied (filter empty like `legacy_view`; rebuild re-checks the empty filter; `test_increment_views_filter_is_empty_like_legacy`; `test_increment_rules_rebuild` extended with a field-only RFI listed in INC 3 after the rebuild).
- converge r4.2: G-B1 had no rule for a catalog-only Increment option and the local copy has one (`INC 8`; `fieldList.json` INC 1-6 only, verified) -> applied (catalog-only = `note:` line, gate passes; only field-list-only / renamed options fail; tests `test_legacy_check_catalog_only_option_is_note` + two failing cases; B2 What can go wrong names the options gaining INC 8; §4a step 3 says a note is not a difference; Monday Q14 + TODO For Monday 21a, default note).
- converge r4.2: C3 real-sync check compared a `main` worktree with the branch (main lacks migration 17 / small-batch; HEAD holds stages 3-6 by Monday) -> applied (before side at `retire-c3^`, after side at new local tag `retire-c3` set on the C3 commit; `main` vs HEAD informational only, as §4a).
