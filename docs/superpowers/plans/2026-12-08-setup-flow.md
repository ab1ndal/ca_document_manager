# Setup flow (wave 2 of the 2026-12-08 setup review)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Frontend tasks also use the `impeccable` skill (memory: frontend skills).

Date: 2026-12-08. Status: **plan only, nothing built.** Open questions at the end need the user's answers before Tasks 2, 5 and 8 start (the other tasks do not depend on them).
Code read on: `main` at `f425ba4` (`backend/VERSION` 2.1.2). Line numbers are from that tree; re-check them at build time.
Source of the comments: `docs/feedback/2026-12-08-setup-review.md` (branch `docs/setup-review`): #3 (source picker), #4 (side rail), #5 / #6 (RFIs and Submittals equal, each can be off), plus three additions given while this plan was written: #11 (ACC submittal export import), #12 (NYA review time for RFIs and Submittals), #13 (Sync history on setup is not useful).

**Goal:** A new project starts from its **source** (only ACC for now) and shows only that source's setup steps. The steps sit in a **sticky side rail** with progress, visible while the page scrolls. **RFIs and Submittals are equal document types:** both on for a new project, each can be turned off per project (at least one stays on). Setup asks for each type's **NYA review time** and offers each type's **ACC export import**. "Sync history" leaves the setup page for one useful status line.

**Prerequisites (CLAUDE.md working rule 3):** wave 1 (`fix/setup-wording`: the one "App to allow in ACC" note, "Add project views", help texts) and wave 3 (`feat/delete-project`, being built now: a "Delete project" section in `ProjectSetupPage.jsx`) are **merged to `main` first**. This wave branches from that `main` (`feat/setup-flow`), because both touch `ProjectSetupPage.jsx`, `ProjectSwitcher.jsx`, `lib/setup.js` and `NewProjectDialog.jsx`.

---

## User decisions (binding)

- (a) **Source picker** on the New project dialog: a dropdown of sources (ACC, Procore, Email, ...). Only ACC can be picked now; the others are listed but inactive ("coming later"). The chosen source decides which setup steps show (decided 2026-12-08).
- (b) **Setup steps in a sticky side rail** with progress, always visible (#4).
- (c) **RFIs and Submittals both standard**, both on for a new project, each can be turned off per project; "off" hides views, sync, exports; data is kept (#5, #6).
- (d) **Submittal export import** for field mapping, like the RFI "Import ACC export"; a setup step prompts for each enabled type's export (#11).
- (e) **NYA review time is contractual for RFIs and Submittals**; setup asks for both. UCSF's RFI output stays "+7 calendar days" unless someone changes it (#12).
- (f) **Sync history** leaves Project setup; Admins keep Admin -> Server -> Recent syncs; setup gets one status line, and the problem in words only when there is something to do (#13).

## What exists today (facts the plan builds on)

- **Source = `projects.connector`.** Migration 4 made it `text NOT NULL CHECK (connector IN ('acc'))`; `store.check_new_project` checks it against `PROJECT_CONNECTORS`; `POST /api/projects` hard-codes `"acc"` (`app.py` ~992); the project JSON already carries `connector` (`app.py:_project_json`). **No migration is needed for this wave**: the only pickable source is ACC. A future Procore / email source needs its own migration that adds a new CHECK (an expand-only migration may add a constraint; dropping the old one needs the schema-contract release, see Risks).
- **Document kinds = `projects.item_kinds`** (jsonb, default `["rfi"]`). `item_kinds.enabled_kinds` always adds RFI; `store.checked_item_kinds` always keeps `rfi`, so **every stored list contains `"rfi"`** today: a list without it can only mean "RFIs off" after this wave (no data migration). `PUT /api/projects/{pid}/item-kinds` (`manage_project`, `app.py:_set_item_kinds`): turning Submittals on needs a syncable project, runs a read check (account + first list page; 409 `submittals_unavailable` / `submittals_forbidden`), stores the kinds (audited `item_kinds_set`), creates "All submittals" and queues a full submittal sync. Off keeps every stored item.
- **RFI is structurally the first kind:** `ProjectRuntime.views` / `.sync` are RFI's (`projects.py`), the scheduler always syncs RFI (`scheduler._kind_syncs`), the pre-warm always builds the RFI entry point, `/api/health` and the admin overview read `store.sync_health(pid)` (= RFI), `_PLATFORM_PINNING_TABLES = ("rfis", "sync_state")` (submittal rows do not pin the platform project), the dashboard and the firm "RFI numbers" are RFI only, routes called without `?kind=` serve RFIs (`api_deps.check_kind(None)` = RFI; `app._views_of(ctx, None)` skips the check).
- **Frontend:** `lib/kindLocation.js` (`enabledKinds` always includes RFIs; `resolveKind` falls back to `DEFAULT_KIND`), `KindSwitch` / `switchKinds` (a kind shows in the header once its first full read is done), `DocumentTypesSection.jsx` (RFIs "Always on", a Submittals switch for Admins, the NYA parties picker and the NYA review time under it), `SetupChecklist.jsx` + `lib/setupChecklist.js` (an in-page section at the top while the project is "Setting up": Connect ACC, Choose the ACC project, Add a PM, First sync done, Create the views, optional Name the fields; "Make project active"), `SyncHistorySection.jsx` + `lib/syncHistory.js` (setup only; its test `__tests__/syncHistorySection.render.test.jsx`).
- **Review times:** submittals: app_config `review_business_days:submittal` (int 1-90, default 21, business days), `GET|PUT /settings/review-days?kind=submittal` (`app_conditions.py` ~1707, audited `review_business_days_set`), rows' `nyaReviewDue` and `meta.reviewBusinessDays`, the Submittals log header "Due (+N business days)". RFIs: hard-coded `inc3_log.DUE_OFFSET = timedelta(days=7)` and the header "Due (+7 days)" (`backend/inc3_log.py:22/27/237`, `frontend/src/lib/inc3LogExport.js:22/38`). A per-layout `log_review_days` setting exists (`log_layouts.py`, `/log-review-days`) but no layout uses it today (`INC3_LOG.review_days_default` is None): it is not the RFI review time and this wave leaves it alone.
- **ACC export import:** `backend/import_acc_export.py` (RFI only: joins the export to stored RFIs by RFI number, learns custom field / option names into the catalog as `name_import`, people names as source `export`), `POST /fields/import` (`app_fields.py:200`, dry run then apply, audited `fields_imported`), the button in `FieldsSection.jsx` only for RFIs (`isRfi`, ~438). Submittals: custom attributes arrive **with their names** in the payload (`customAttributes: [{id, type, name, value}]`, kept in `raw`, "no catalog yet", `acc/submittals.py` UNMAPPED_KEYS); what is unnamed today is **companies and roles** ("Unnamed company N", `submittal_parties.py`, `submittal_rows.py`, lookups `company_names` / `role_names`) and the person-id keys (`createdBy`, `submittedBy`, ...).
- **Sync status data:** the project detail's `sync` (`store.sync_health`: running, last incremental / full success, `lastError` through `public_error`, `stale`) and `kinds.<kind>` for non-RFI kinds; `GET /api/projects/{pid}/sync-runs` (`manage_members`) answers the runs newest first.

---

## Design

### A. Source (comment #3)

- **Where stored:** `projects.connector` (exists). The API takes `source` in `POST /api/projects` (optional, default `"acc"`; any other value: 400 `source_not_available`, nothing created) and answers it as `connector` (kept) plus `source` (same value; the frontend reads `source`). Never changeable after creation (the dialog says so; no PATCH).
- **The source list lives in the frontend** (`frontend/src/lib/sources.js`, pure): `[{id: "acc", name: "Autodesk Construction Cloud (ACC)", available: true}, {id: "procore", name: "Procore", available: false}, {id: "email", name: "Email / PDF", available: false}, {id: "excel", name: "Excel log", available: false}]` (the last two from memory "RFI sources"; confirm, Q5). Each available source names its **setup steps** (`steps: ["connect", "platform"]` for ACC). The backend list stays `PROJECT_CONNECTORS = ("acc",)`. No endpoint: adding a source is code on both sides anyway.
- **Dialog (impeccable, Operate mode: earned familiarity):** the first field, "Where do this project's RFIs and submittals come from?", a shadcn `Select` (Radix) defaulting to ACC. Inactive sources are `disabled` items, muted (slate-400 text, no hover tint) with a right-aligned "Coming later" label in the item; never a tooltip-only explanation. Help under the field: "Picks the setup steps. It can't be changed later." The description line follows the source ("Next you'll connect ACC, choose the ACC project and add people"). Order: Source, Name, Link name (wave 1's wording). Keyboard: Radix skips disabled items; screen readers hear "Procore, coming later, dimmed".
- **Steps per source:** the setup rail and the page sections read the project's source: ACC shows "Connect ACC" and "Choose the ACC project" (the `#acc` section); another source would bring its own. A project whose `source` is unknown to the frontend shows no source steps and a Note "This project's source isn't supported by this version of the app" (loud, never blank).

### B. Setup side rail (comment #4)

impeccable direction (Operate: the tool disappears into the task; Restrained colour; no new visual vocabulary): the rail reuses the checklist's markers (number / tick / warning), the page's slate + sky palette and the `Section` card language.

- **Layout (lg, >= 1024 px):** the page body becomes two columns: the rail (`w-64`, left) and today's `main` (`max-w-4xl`). **Left**, because it is a sequence read top to bottom before the content (wizard and settings-page convention; Q3 asks once). The rail is `position: sticky; top: 1rem; max-height: calc(100vh - 2rem); overflow-y: auto` inside its column, on a slightly cooler neutral panel (`bg-white/80`, `border-slate-200`, `rounded-2xl`), so it reads as navigation, not content.
- **Content of the rail, top to bottom:**
  1. "Set up this project" + progress: "3 of 7 done" (tabular numbers) and a 4 px bar (`bg-sky-600` on `bg-slate-100`; `role="progressbar"` with `aria-valuenow/max`, label "Setup progress"). Width animates 200 ms, none under `prefers-reduced-motion`.
  2. The **steps** (an `<ol>`, the existing `Step` rows made compact: marker + title + one short status line, `text-sm` / `text-xs`). Each is a link to its section (`goToSection`, focus moves there). The first open step is the **current** one (`aria-current="step"`, a 2 px sky inset bar on its left, title `font-medium`). Done steps read slate-700 with a tick; optional steps say "Optional".
  3. "Make project active" (the button and its hint move here from `SetupChecklist`; enabled when every required step is done).
  4. **"On this page"**: the other sections as plain links (Project details, Document types, People, Fields, NYA columns, Log formats, Views, Scope / Received / Tags, Highlight rules, Project status, Delete project), with scroll-spy: the section in view gets `aria-current="location"` and a slate-900 text (IntersectionObserver, `rootMargin: "0px 0px -60% 0px"`). This makes the rail useful after setup too.
- **After setup** (status active / archived): the progress block and the button go; the rail keeps "On this page" and, when something needs action, one warning row at its top (the problem line of F, e.g. "ACC disconnected"), linking to its section.
- **Narrow screens (< lg):** no side column. A sticky bar under the header (`top-0`, `z-20`, `bg-white/90 backdrop-blur`, 48 px): "Setup: 3 of 7 done" + the thin bar + a "Steps" button that opens the same rail content in the existing `Sheet` (left side, focus trapped, Esc closes, closing returns focus to the button; picking a step closes the sheet, then scrolls). After setup the bar says "On this page". Sections get `scroll-mt-16` below lg (the bar would cover their heading), `scroll-mt-4` at lg.
- **Relation to `SetupChecklist`:** the in-page checklist section is **removed**; its logic stays in `lib/setupChecklist.js` (extended: per source, per enabled kind) and its `Step` / `Marker` move into the new `components/setup/SetupRail.jsx`. Links to `#setup-checklist` (none found outside the page at plan time; re-grep) land on the rail's heading on lg and open the sheet below lg.
- **The steps (ACC source; both kinds on):** 1 Connect ACC; 2 Choose the ACC project; 3 Document types (done when each enabled kind's ACC read check passed, see C); 4 Add a PM; 5 NYA review times (done when each enabled kind has a saved value, see D); 6 First sync done (per enabled kind: "RFIs: synced 10:42 · Submittals: reading 340 of 2,969"); 7 Create the views (each enabled kind has a shared view); 8 Import the ACC exports (optional, one line per enabled kind, see E); 9 Name the fields (optional). A kind turned off drops its parts of 3, 5, 6, 7, 8. "Make project active" needs 1-7.

### C. RFIs and Submittals as equal document types (comments #5, #6)

- **New project:** `item_kinds = ["rfi", "submittal"]`, written by `create_project` (the row default stays `["rfi"]` for old code paths). "All RFIs" (today) **and** "All submittals" (`_ensure_all_submittals`) are created with the project; a failure of either is a `notices` entry, the project stands (as today's `STARTER_VIEW_FAILED`). `log_layouts` stays `[]`.
- **Read check without a connection:** a new project is not syncable when created, so the submittal read check can't run then. It moves to its own route `POST /api/projects/{pid}/item-kinds/check?kind=<k>` (`manage_project`, needs a syncable project, else 409 `not_syncable`): RFI = the account + one search page; submittal = today's check (account + first list page; `companyKnown`). The answer is kept per kind in app_config `item_kind_check:<kind>` (`{ok, code, at}`; `:submittal` suffix = submittal context part; the RFI key `item_kind_check:rfi` must be added to `VIEW_GENERATION_SKIP_CONFIG` so it never moves the RFI generation; verify `kind_config_key` and the skip list at build time). The Document types step is done when every enabled kind's last check is ok. The frontend runs the check once after the ACC project is saved (and offers "Check again"). A refusal is said in words under the kind ("ACC doesn't allow this account to read submittals on this project") with a one-click "Turn off Submittals"; the kind stays on until someone turns it off (Q4 asks whether to turn it off automatically instead).
- **`PUT /item-kinds` changes:** any known kind can be off; **at least one stays on** (empty list: 400 `no_kind_on`). Turning a kind on in a **syncable** project runs the read check first (today's behaviour, now also for RFIs) and queues a full sync of that kind (RFIs included: after a long off period the incremental window could be huge; a full read is the honest catch-up). Turning a kind on in a project that is **not syncable** stores it without a check (`checkPending: true`); the first sync runs when the project becomes syncable.
- **What "off" means (both kinds, same rule):**
  - Sync: no scheduled, on-open, "Sync now" or reconnect sync of that kind; `python -m backend.sync --project <id>` (RFI only; the CLI has no kind flag) prints "RFIs are turned off for this project" and exits 2 when RFIs are off, nothing read (also `--backfill-attachments` / `--backfill-history`). A running sync of the kind finishes (never killed); its result is stored.
  - Pages and API: the kind's table, views, Find, exports (generic, INC 3 log, Submittals log), highlights, fields, NYA columns, column tally, dashboard (RFIs) and the header switch entry are gone; its routes answer 404 `kind_not_enabled`, **including the routes called without `?kind=`** (they mean RFIs). Old links say so (`kindOffText`, today's toast).
  - Health: the kind leaves `/api/health`, the admin overview and the firm "RFI numbers" (row `notAvailable` when RFIs are off); it never goes stale or alerts while off.
  - Pre-warm: no group of the kind is built; the project's entry point is the first enabled kind's.
  - Data: every stored item, history, decision, NYA value, view, setting, review time and catalog row is kept untouched. Turning the kind on again shows them at once (stale until its sync runs; the header switch waits for the sync as today).
  - Setup: the kind's setup parts (fields, NYA columns, log formats, views, scope / received / tags for RFIs, NYA parties / review time for submittals) hide; the Document types row stays.
  - Audit: `item_kinds_set` (exists) with before / after; the check is audited `item_kind_checked` (new label in `admin_portal.py`).
- **Landing kind:** `item_kinds.landing_kind(project)` / frontend `landingKind(project)` = the first enabled kind in `ALL_KINDS` order (RFIs when on). It replaces `DEFAULT_KIND` as the **fallback** in `resolveKind`, the setup page's kind, "Back to ..." and the pre-warm entry point. `DEFAULT_KIND` stays the default **parameter** in the ~35 files that use it (kind-neutral code; not touched).
- **Platform project lock:** a project syncing only submittals must also lock its ACC project once data exists: `_PLATFORM_PINNING_TABLES` gains the submittal tables (`submittals`, the submittal sync state) through `project_row_counts` (hot file, Task 1).
- **Existing projects:** none changes by itself. UCSF (`["rfi", "submittal"]`): same data, same syncs; Document types now shows an RFIs switch too; its review times keep today's values (D). RFI-only projects: Submittals stay off; an Admin turns them on when wanted (the first crawl of a large project is ~9,000 ACC calls; Q2 asks whether to turn them on everywhere instead). Projects being set up today (status `setup`) keep their kinds; the rail shows their steps.
- **Document types section (Operate):** two equal rows, "RFIs" and "Submittals", each: name, one status line ("On · last synced 10:42" / "On · ACC check needed" / "Off: kept data, no sync"), a `Switch` (Admins; others read "Only an Admin can turn document types on or off"). Turning a kind off opens today's confirm dialog with the kind's noun ("Turn off RFIs? The RFIs already read stay stored. The RFIs page, its sync and its exports go away until an Admin turns them on again."). The last enabled kind's switch is disabled with "At least one document type stays on." Under each enabled row: its settings (Submittals: NYA's company or role; both: NYA review time, D).

### D. NYA review time for RFIs and Submittals (comment #12)

- **Setting:** one per kind, `{days, unit}` with `unit` in `calendar | business` (business = Mon-Fri, no holidays, `backend/business_days.py`). New pure module `backend/review_time.py`: `REVIEW_TIME_KEY = "review_time:<kind>"`, `review_time(config, kind) -> ReviewTime(days, unit, saved)`, `due_date(received, rt)`, `header_words(rt)` ("+7 days", "+21 business days"), limits 1-90.
- **Defaults when nothing new is saved (existing projects keep today's output exactly):** RFI: 7 calendar days (today's `DUE_OFFSET`); submittal: the old key `review_business_days:submittal` when present, else 21 business days (today's). `saved: false` until a value is written under the new key; a save of the submittal time also keeps writing the old key while `unit == business` (old servers during a deploy read it; drop the double write in a later release).
- **API:** `GET|PUT /api/projects/{pid}/settings/review-days?kind=rfi|submittal` (today's route, generalised): answers `{days, unit, saved, reviewBusinessDays?}` (the last only for submittals in business days, for the current frontend); PUT `{days, unit}` (`edit_settings`, 422 `bad_review_days`, audited `review_time_set` with kind / before / after; the old `review_business_days_set` label stays for old rows).
- **What uses it:** RFIs: the INC 3 log "Due (+N days)" column and its header (`inc3_log.py`, `inc3LogExport.js` take the header from the rows' `meta.reviewTime`; with 7 calendar days the workbook is byte-identical, pinned by the export snapshot tests), and a new RFI row value **"NYA review due"** (`nyaReviewDue` = Received by NYA + the time; blank without a received date; computed on read like the submittal one, only when the view's columns ask; a change rebuilds RFI groups only (RFI context part)). Submittals: today's `nyaReviewDue`, now with the unit. **Dashboard: unchanged** in this wave (its "overdue" stays ACC's due date; switching it to NYA's review time changes reported numbers and needs its own decision, listed under Q1).
- **Setup step "NYA review times":** one row per enabled kind, "RFIs: [7] [calendar days v] after Received by NYA", "Submittals: [21] [business days v] ...", each saved on its own; a row reads "Not set yet: using 7 calendar days" until saved. Done when every enabled kind is `saved`. The words say it is the contract's review time.

### E. ACC export import per document type (comment #11)

- **RFIs:** unchanged (`import_acc_export.py`).
- **Submittals:** a new module `backend/import_submittal_export.py` reusing the reading helpers of `import_acc_export.py` (`read_rows`, `cell_text`, limits; `find_header` takes the id-header pattern as an argument). Join key: the export's submittal number + revision column to the stored revision rows (`submittal_revisions.row_key` via the number; "Spec section" + "#" may need joining into the number: the sample decides). What it learns (each only where the stored value is unnamed, never over a manual name; nothing deleted):
  - **Company and role names** of ball-in-court / manager / responsible-contractor columns -> the `company_names` / `role_names` lookups (they replace "Unnamed company N"), source `export`.
  - **People names** for the person-id keys (`createdBy`, `submittedBy`, `sentToReviewBy`, `respondedBy`, manager / ball-in-court users) -> `store.merge_people(..., "export")`.
  - **Custom attribute names** only if the stored payloads ever carry an unnamed attribute (they carry `name` today); otherwise reported "already named by ACC". A submittal custom-field catalog is a separate follow-up (not this wave).
  - Preview first (`dryRun`), then apply; the same id-free summary shape as the RFI import ("12 companies named, 30 people named, 410 of 416 numbers matched").
- **Route:** `POST /fields/import?kind=submittal` (same route, `edit_settings`; RFIs when no kind; audited `fields_imported` with `itemKind`). The button shows for both kinds in Fields (`FieldsSection.jsx`).
- **Needs a real sample (Q6):** the ACC submittal log export's column names, the number / revision format and the company columns are not known from the code; a UCSF export (xlsx, as downloaded from ACC Submittals -> Export) is needed before Task 6 starts. The plan pins the mapping in a fixture built from it (anonymised by the probe anonymiser, `scripts/` of the submittals probe).
- **Setup step "Import the ACC exports"** (optional): one line per enabled kind, done when an import was applied for that kind (`fields_imported` audit row with that kind exists; read through the import route's GET of the last import, or a small `GET /fields/import/last?kind=`), linking to the Fields section opened on that kind.

### F. Sync status instead of Sync history (comment #13)

- **Removed from setup:** `SyncHistorySection.jsx`, its test and `lib/syncHistory.js` (only setup uses them; `noHardcodedKind.test.js` lists the file: update). The project `GET /sync-runs` route stays (Admin pages and the status line use it).
- **One status line** in the ACC section, under the connection (and the rail's warning row when actionable), per enabled kind, from data the page already has (`project.sync`, `project.kinds.<kind>`): "Up to date: last checked 6 min ago; nightly full check done 02:14 PT" (relative time from `lastIncrementalSuccessAt`, the full time in Pacific from `lastFullSuccessAt`); "Syncing now..." while running; nothing about a kind that is off.
- **Only when actionable**, a Note in words (`lib/syncStatus.js` / `lib/setup.js` error words, never ACC text): "Sync failing since 08:10 (ACC sign-in expired). Reconnect ACC." The "since" time comes from the first page of `GET /sync-runs?limit=20` (the oldest error run after the newest ok run; "for more than N runs" when the page holds no ok run), fetched only when `lastError` is set: **no backend change**. Admins also get a link "See recent syncs" to Admin -> Server -> Recent syncs (the tab id read at build time). Unnamed fields keep their own step / Fields note.
- **Private RFIs:** CLAUDE.md says `view_health.history_inaccessible` is an ops-only count, never shown; the status line does **not** show it (the coordinator's brief suggested it; kept out unless the user wants it, Q7).

---

## Global constraints

- **No migration.** `connector`, `item_kinds` and app_config hold everything. If a task finds it needs one: stop and report (rule 1: new number + migration-list tests in the same commit).
- **Hot files** (`backend/sync.py`, `backend/pg_store.py`, `backend/store.py`, `backend/db.py`, `tests/fakes.py`, `tests/test_store_contract.py`) are edited only by **Task 1** and **Task 4**, in that order, never in parallel. Task 6 (import) needs `store.set_submittal_lookups` / `merge_people`, which exist; a new store method there means: stop and report, it then runs after Task 4.
- **RFI golden output:** `tests/golden/rfi_routes.json` stays byte-identical for a project with both kinds on (every task); the INC 3 log export snapshot stays identical with the default review time (Task 2).
- **No ids in the UI**, loud failures (memory): a refused check, a failing sync and an unknown source are said in words.
- **Version:** one PR to `main`, minor bump (`backend/VERSION` 2.x.0 after waves 1 and 3), tag after the merge. Feature tier review: one Codex + one Claude review on the complete branch (rule 11). Full Postgres suite once, in the background during the review (rule 6).
- **Deploy safety (memory: never stop functioning):** turning RFIs off is Admin-only and confirmed; no existing project changes its kinds; the new `/item-kinds/check` route is additive; the review-time double write keeps the old submittal key valid during the deploy.

## Tasks

Order: 1 -> 2 -> 3 -> 4 (backend; 1 and 4 own the hot files) with 5 (frontend source + rail) in parallel from the start; then 6 (import; needs the sample), 7 (Document types + review time UI), 8 (kind landing + off everywhere in the UI), 9 (sync status line), 10 (docs). Frontend tasks touching `ProjectSetupPage.jsx` (5, 7, 8, 9) run one after the other.

### Task 1: kinds model (hot files)

Files: `backend/item_kinds.py`, `backend/store.py` (`checked_item_kinds`, `create_project` signature + `project_row_counts` doc), `backend/pg_store.py` (`set_item_kinds`, `create_project(..., item_kinds=None)`, `project_row_counts` counts the submittal tables), `tests/fakes.py`, `tests/test_store_contract.py`, `tests/test_item_kinds.py`.
- [ ] `enabled_kinds`: the stored list in `ALL_KINDS` order without forcing RFI; `None` -> `(rfi,)`; an empty / all-unknown list -> `(rfi,)` with a WARNING (a project never has no kind). `landing_kind(project)`. `NEW_PROJECT_KINDS = (rfi, submittal)`.
- [ ] `checked_item_kinds`: no forced `rfi`; empty -> ValueError `no_kind_on`.
- [ ] `create_project(pid, name, connector, by, item_kinds=None)` stores the list (default today's `["rfi"]` so the CLIs keep their behaviour).
- [ ] Tests: contract `test_set_item_kinds_rfi_off`, `test_set_item_kinds_empty_refused`, `test_create_project_with_kinds`, `test_row_counts_include_submittals`; unit `enabled_kinds` cases (stored without rfi, empty, unknown). Fast suite + PG variants of the touched test files.

### Task 2: review time (needs Q1)

Files: new `backend/review_time.py`, `backend/submittal_revisions.py` (`review_days` reads through it), `backend/app_conditions.py` (route `?kind=rfi|submittal`), `backend/inc3_log.py` (due + header from the time; `meta.reviewTime`), `backend/views.py` (RFI `nyaReviewDue`, context key includes the RFI time), RFI built-in derived field "NYA review due" (`acc/fields.py` derived list or where `receivedByNyaAt` is declared), `backend/admin_portal.py` (label `review_time_set`), `frontend/src/lib/inc3LogExport.js` (header from meta, "Due (+7 days)" when absent: older server), tests `tests/test_review_time.py`, `tests/test_inc3_log.py`, `tests/test_views*.py`, `frontend/src/lib/__tests__/inc3LogExport.test.js`.
- [ ] Defaults keep today's output (RFI 7 calendar, submittal old key / 21 business); test that the INC 3 log rows and headers are unchanged with no setting, and the export snapshot is identical.
- [ ] 1-90 days, unit calendar/business; 422 otherwise; audit; old-key double write for submittal business days.
- [ ] RFI `nyaReviewDue` only computed when asked; a time change moves the RFI context part only (submittal untouched) and vice versa.

### Task 3: project creation, source, kinds routes

Files: `backend/app.py` (`CreateProjectBody.source`, both kinds, "All submittals" at creation, `_set_item_kinds` (RFI switch, not-syncable path, full sync on re-enable for any kind), `POST /item-kinds/check`, `_kinds_json` unchanged: RFI health stays in `sync`, the frontend reads it only while RFIs are on), `backend/admin_portal.py` (label `item_kind_checked`), `tests/test_projects_api.py` (or the file holding the create / item-kinds route tests).
- [ ] `source` other than `acc` -> 400 `source_not_available`, nothing created.
- [ ] New project: kinds both, both "All" views, `notices` on a view failure.
- [ ] Turn RFIs off and on (syncable: check + full sync queued; not syncable: stored, `checkPending`); last kind off -> 400; check route answers / stores / audits; refusal codes as today.

### Task 4: "off" means off in the backend (hot: `backend/sync.py`)

Files: `backend/projects.py` (RFI runtime still built: `views` / `sync` exist for the code that reads them, but marked off), `backend/scheduler.py` (`_kind_syncs` skips off kinds, RFI too), `backend/runtime.py` (on-open refresh / Sync now refuse an off kind: 404 `kind_not_enabled`), `backend/views.py` (pre-warm entry point = landing kind; no RFI groups when off), `backend/app.py` (`_views_of` checks RFI too; `/api/health` worst-of over enabled kinds per syncable project), `backend/app_admin.py` + `backend/admin_portal.py` (overview / health / status per enabled kind), `backend/app_dashboard.py` (404 `kind_not_enabled` when RFIs are off; firm responses `notAvailable`), `backend/sync.py` (CLI: off kind -> message, exit 2), tests: `tests/test_scheduler.py`, `tests/test_health*.py`, `tests/test_app_admin*.py`, `tests/test_dashboard_api*.py`, `tests/test_prewarm*.py`, a new `tests/test_kind_off.py` (one project, RFIs off: every RFI route 404, no RFI sync scheduled, health fine with a stale RFI state, submittal paths work, data still stored; turn on: everything back).
- [ ] Grep every `runtime.views` / `runtime.sync` / `sync_health(pid)` without `item_kind` and decide each (list them in the commit message).
- [ ] RFI golden unchanged.

### Task 5: source picker + side rail (frontend; parallel with 1-4)

Files: new `frontend/src/lib/sources.js`, `components/setup/NewProjectDialog.jsx`, new `components/setup/SetupRail.jsx` (+ `SetupRailSheet` below lg), `components/setup/SetupChecklist.jsx` (removed; `Step` / `Marker` move), `lib/setupChecklist.js` (steps per source and enabled kinds: inputs gain `source`, `kinds`, `checks`, `reviewTimes`, `imports`; unknown inputs = "checking"), `pages/ProjectSetupPage.jsx` (two-column layout, sticky bar below lg, `scroll-mt`), `components/setup/parts.jsx` (`Section` scroll margin), tests `lib/__tests__/setupChecklist.test.js`, `lib/__tests__/sources.test.js`, `components/setup/__tests__/setupRail.render.test.jsx`, `newProjectDialog.render.test.jsx`.
- [ ] Dialog sends `source: "acc"`; inactive items cannot be picked (keyboard and pointer); an older server ignoring `source` still creates the ACC project.
- [ ] Rail: progress text and bar, current step, links move focus, scroll-spy, activate button, after-setup mode; sheet below lg (focus trap, return focus); reduced motion.
- [ ] Until Tasks 2-3 land, the new steps read "checking" from missing data, never "done" (the rail tolerates an older server).
- [ ] Look at it rendered at 1440 and 390 px wide (impeccable verification), before / after screenshots in the PR.

### Task 6: submittal export import (needs the sample, Q6)

Files: new `backend/import_submittal_export.py`, `backend/import_acc_export.py` (`find_header` id pattern argument; RFI behaviour unchanged), `backend/app_fields.py` (`kind` on `/fields/import`, last-import read), `frontend/src/components/setup/FieldsSection.jsx` (button for both kinds; words per kind in `lib/fieldsSetup.js`), fixtures `tests/fixtures/submittals/export_sample.xlsx` (anonymised), tests `tests/test_import_submittal_export.py`, `tests/test_app_fields*.py`, frontend render test.
- [ ] Learns companies / roles / people only where unnamed; never over manual; dry run writes nothing; summary id-free; RFI import tests unchanged.

### Task 7: Document types + review time UI

Files: `components/setup/DocumentTypesSection.jsx` (two equal rows, RFI switch, last-kind rule, check state + "Check again" + "Turn off Submittals" on refusal, review time rows per kind), `lib/setup.js` (words, error codes `no_kind_on`, `source_not_available`, check refusals), `components/setup/PlatformProjectSection.jsx` (after a save: run the checks), tests `components/setup/__tests__/documentTypes*.test.jsx`, `lib/__tests__/setup.test.js`.
- [ ] Review time row: number + unit select; "Not set yet: using ..." until saved; save per kind; errors in words.

### Task 8: kind landing and "off" in the UI

Files: `lib/kindLocation.js` (`enabledKinds` without forced RFIs, `landingKind`, `resolveKind` fallback), `lib/itemKinds.js` (comment only), `App.jsx`, `pages/MainPage.jsx` (landing), `components/ProjectSwitcher.jsx` (Dashboard entry only with RFIs on), `pages/ProjectSetupPage.jsx` (kind fallback, "Back to <landing kind>"; RFI-only sections hide when RFIs are off), `pages/DashboardPage.jsx` (RFIs off: Note + back link), tests `lib/__tests__/kindLocation.test.js`, the switcher / main page render tests.
- [ ] A project with only submittals opens on Submittals, its header has no switch, an old `?rfi=` link shows `kindOffText`.

### Task 9: sync status line (replaces Sync history)

Files: remove `components/setup/SyncHistorySection.jsx`, `components/setup/__tests__/syncHistorySection.render.test.jsx`, `lib/syncHistory.js` (+ its test; re-grep users first), new `components/setup/SyncStatusLine.jsx`, `lib/syncStatus.js` (pure `statusLine(sync, kinds, now)` and `failingSince(runs)`), `components/setup/ConnectionSection.jsx` (place), `SetupRail.jsx` (warning row), `__tests__/noHardcodedKind.test.js`, tests `lib/__tests__/syncStatus.test.js`, a render test.
- [ ] Words for: up to date, running, never synced yet, stale (outside / inside working hours as `store.incremental_stale` says), failing since (with the reason words), disconnected; Admin-only link.

### Task 10: docs

Files: `CLAUDE.md` (Key Concepts: document types, source, review time; Frontend: rail, status line; remove Sync history mention), `docs/runbooks/` (turning a document type off / on), `docs/TODO.md`, `docs/feedback/2026-12-08-setup-review.md` statuses, Gantt (`docs/gantt/build_gantt.py`), `backend/VERSION`.

## Risks

- **RFIs off is the widest change** (RFI is the structural first kind in runtime, scheduler, pre-warm, health, dashboard, unkinded routes). Mitigation: Task 4's grep list and `test_kind_off.py` over every route; golden RFI output unchanged when on. If time is short, Submittals-off is already done today and RFIs-off can ship as its own PR after the rest (Q2-adjacent; the user decides only if it slips).
- **New projects read submittals from day one:** a project whose ACC account can't read submittals would fail every submittal sync. Mitigation: the check step, the refusal Note with "Turn off Submittals", and the scheduler's per-kind back-off.
- **First submittal crawl cost** for a big new project (~9,000 ACC calls, ~25 min at 350/min) runs alongside the first RFI crawl; the per-kind sync slots already cap it.
- **Platform project lock** now counts submittal rows; a setup project that synced only submittals can no longer change its ACC project (intended; the dialog already explains the lock).
- **Review time default drift:** a default changed in code would silently move UCSF's due dates; defaults are pinned by tests and the INC 3 export snapshot.
- **Future sources:** widening `connector`'s CHECK means dropping the migration-4 constraint, which the expand-only rule allows only through the schema-contract release; plan it with the first real non-ACC source.
- **Parallel UI branches:** waves 1 and 3 must merge first; Task 5 starts from that `main`.

## Open questions for the user

1. **Review time units (#12):** for each of RFIs and Submittals, is the contract's review time in **calendar days or business days**, and how many? (UCSF's master sheet uses +7 / +14 calendar days; the app today uses 7 calendar for RFIs and 21 business for submittals.) Plan default: keep today's values; setup asks per project. And should the dashboard's "overdue" later follow NYA's review time instead of ACC's due date (not in this wave)?
2. **Existing RFI-only projects:** leave Submittals off until an Admin turns them on (plan), or turn them on everywhere?
3. **Rail side:** left (plan) or right?
4. **A new project whose ACC account can't read submittals:** keep Submittals on with a "Turn off Submittals" prompt (plan), or turn them off automatically and say so?
5. **Source list:** "ACC" (pickable), then "Procore", "Email / PDF", "Excel log" as "Coming later": right names and order?
6. **Submittal export sample (#11):** please export UCSF's submittal log from ACC (Submittals -> Export, xlsx) and drop it under `backups/` (git-ignored). Which unnamed things matter most: company names, people, or both?
7. **Private RFIs (#13):** the brief mentioned showing the private-RFI count in the setup status line; CLAUDE.md keeps it ops-only. Keep it hidden (plan), or show it to PMs / Admins?

## User answers (2026-12-08)

1. Review time: **business days only**, for both RFIs and Submittals, asked per project in setup (contractual value; ask for both kinds explicitly). UCSF: RFIs +5 business days, Submittals +10 business days (the Admin enters these; code defaults stay as today, pinned by tests). Dashboard "overdue" stays on ACC's due date in this wave.
2. Existing RFI-only projects: **leave Submittals off; an Admin turns them on.**
3. Rail: **left**.
4. New project whose ACC account can't read submittals: **keep Submittals on, with a prompt to turn them off.**
5. Sources: **ACC** (pickable), then **Procore**, **Email / PDF**, **Excel log** as inactive "Coming later" options, in that order.
6. Submittal export sample: downloaded to `backups/acc-submittal-export-20261208/ucsf-submittals.xlsx` (git-ignored; never commit it or its contents). Unnamed things: **both companies and people**; also check custom-field matching issues (as the RFI export import does).
7. Private RFIs: **keep hidden** (ops-only).
