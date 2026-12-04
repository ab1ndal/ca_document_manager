# Piece 3 — Condition builder (scope, base filters, received date, saved views) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Tasks in the same **wave** (see "Parallel build map") touch disjoint files and may be built by parallel subagents in separate worktrees off `v2`; merge a wave before starting the next. Every push to `v2` deploys (API + frontend): obey the **Deploy** column.

**Goal:** One condition model and one pure engine turn UCSF's hard-coded scope, INC 1–6 classifier and "Received by NYA" rule into per-project data (scope, tag sets, received definition, shared views with base filters), add saved views (private/shared) and the editors with **Try it**, and switch UCSF only after `prove --axis conditions` is identical once, `received-check` reports 0 differences and shadow mode shows 0 differences for 3 days.

**Architecture:** `backend/conditions/` is pure (model, tag parser, field accessors, engine, received-from-history). `backend/conditions/project.py` glues it to a project (context, scope hash, materialised `rfis.in_scope`, received definition). A per-project **mode switch** `projects.conditions_mode` (`legacy` default for existing projects | `shadow` | `conditions`) decides which path serves views; the legacy path (`classify.py`, `is_candidate`, `activity.received_at`) stays untouched and keeps serving until the switch. Everything new is additive (migration 9); the frontend switches to the View picker only when `GET /views` reports `mode: "conditions"`, so no UI change reaches UCSF before its data is seeded and proven (piece-2 lesson). Proof reuses piece 2's `snapshot_cli` (`MemoStore`, `SECTIONS`, `AXES`, `NOTES`, `build_for_axis`): new axis `conditions`, new sections `scope` and `received`.

**Tech Stack:** Python 3.11, FastAPI, psycopg 3 / Postgres, pytest; React 19, Vite, Tailwind 4, shadcn/ui, vitest.

**Spec:** `docs/superpowers/specs/2026-12-01-condition-builder-design.md` (header update: "Custom Search" retired, views are INC 1–6 only). Also `2026-12-01-highlight-rules-design.md` (piece 4 builds on this engine — seams below), `2026-12-01-field-catalog-design.md` (catalog contract), `2026-11-30-multi-project-platform-overview.md`. House style and reused patterns: `docs/superpowers/plans/2026-12-01-field-catalog.md`.

**Deviations from the spec (forced by the code as of `v2` ba2d1a5):**
- **Migration 9** (highest applied is 8, `_MIGRATION_FIELD_CATALOG`). Self-contained like 7/8. Piece 4 takes 10+ (a `plan/highlight-rules` branch exists — coordinate numbers at merge).
- **No `custom-search` view, no Custom Search proof** (spec header). UCSF gets `inc-1`…`inc-6` only. New projects get one shared view "All RFIs" (Open question 4).
- **Decisions for views live in a new table `view_decisions`** instead of `review_decisions` + `view_id`/`signature_v2` + nullable `increment`. Making `increment` nullable means rebuilding the primary key of a live table while the old container still inserts without `view_id` during a deploy swap; a separate table is purely additive. Both tables are written in one transaction whenever a project has migrated views (`mirror`), so rollback to `legacy` loses nothing. Phase F drops `review_decisions` (Open question 1).
- **`user_visits` rows are copied** ("INC 3" → `inc-3`) by the migrate CLI, not moved, so a rollback keeps the old keys.
- **Received v2 is a second column** (`rfi_derived.received_at_v2` + `received_def_hash`), so legacy and conditions can be compared side by side and rolled back. Because the activity crawl already stores trimmed entries whose snapshot keeps the condition-builder leaves (`history.ACTIVITY_SNAPSHOT_KEYS`), a definition change is re-derived **from stored entries** (DB only, no ACC re-read); RFIs whose entries are not stored yet keep showing the old value until the crawl reaches them (spec: "never a blank column").
- **CLI is `conditions_cli migrate-legacy`** (not `migrate-ucsf`): it converts whatever the legacy code encodes (`classify.INCREMENT_ATTR`, `OPEN_STATUSES`, `config:increments`) into data for the given project; nothing UCSF-named is added to code. It and `backend/conditions_legacy.py` are deleted in phase F with `classify.py`.
- **Sync search hint** is always a superset: top-level `all` leaves `status in` / `assignedTo in` become ACC filters; otherwise reconcile lists all RFIs (the spec's "open RFIs only" middle case is not a superset when a status leaf sits under `any`).
- **Scope is re-materialised only under the sync lock** (sync end, or a sync started by a scope/tag-set save). A view request that finds the stored scope hash stale evaluates the scope in-process over all live rows (≤ 300 ms budget) instead of writing, so no request races a sync.
- **Extra route** `POST /conditions/tags/parse` for the Tags setup's live parse box (spec UI, not in the API table).
- **`POST /conditions/try` target `highlight`** is implemented here (same as `filter`, `require_leaf=True`, access `edit_rules`), so piece 4 only registers rules.
- **No React render-test infrastructure** (as piece 2): every string a component renders comes from a pure `src/lib/*.js` view-model with vitest tests.
- `discipline` / `category` built-ins have `value_kind` `complex` in the catalog (spec lists them as options): not filterable until the catalog types them (Open question 10).


## User decisions (2026-12-01)
1. **Decisions table:** build the separate additive `view_decisions` table now (written together with
   `review_decisions` via `mirror`). **End state differs from this plan's Phase F:** once UCSF has
   switched and the result is accepted, port `view_decisions` INTO the existing `review_decisions`
   table (add `view_id` / v2 `signature`, re-key it when no legacy writer remains) and drop
   `view_decisions`, instead of dropping `review_decisions`. Task 25 must be rewritten to do that.
2. **Increment options:** fix data first. Any RFI moving between INC buckets in `prove` blocks the
   switch; correct the catalog's Increment options (or keep field-list-only for Increment) until
   identical. UCSF never changes silently.
3. **Search box:** starts empty and narrows the view's saved search (as planned).
4. **Saved views:** build personal (private) views too, not only shared ones (as planned:
   `visibility='private'`, `owner_key`).
5. **Shadow gate (Q5):** the app's job is pulling RFIs and sorting them into buckets, so the gate
   is bucket equality: `prove --axis conditions` identical on scope + INC buckets, then **1 day**
   of shadow with 0 bucket mismatches (not 3). Sampling 1-in-5 is fine.
6. **Mode switch (Q8):** CLI only (`conditions_cli mode`), audited. No UI.
7. **Cleanup (Q11):** after v1 retirement (user accepts v2, Render/Vercel retired), not one
   release after the switch. Includes porting `view_decisions` into `review_decisions`.
8. **Tag parser quirk:** keep the fix ("INC2/1NC3" -> INC 2, 3); show any affected UCSF RFIs to
   the user before the switch.
9. **Rollback of "Mark all seen" (Q7):** acceptable to lose post-switch seen marks on rollback.
10. **Discipline / Category (Q10):** make them filterable NOW (as option lists of their values),
    in Task 3 (accessors) + the schema (Task 13); catalog currently marks them `complex`.
11. Only UCSF exists today; a second project is coming soon (Task 22: new projects start in
    conditions mode — keep it on the critical path).
12. **Risk is low (user, 2026-12-01):** v2 is not yet the team's main log, so NO shadow wait:
    switch UCSF as soon as `prove --axis conditions` is identical on scope + buckets (Task 23
    shrinks to a single prove; Task 24 follows directly). Keep: prove, Postgres suite, backups,
    deploy-hold on frontend auto-switch.
Defaults taken (not asked): Q6 `received-check` runs DB-only and `--live`; Q9 `/config/increments`
returns 410 in conditions mode and INC-view edits are written back for rollback (as planned).

## Integration notes from wave A (2026-12-01)
- Task 3 imports `PSEUDO_FIELDS` (Days open / Any text) from `backend/conditions/model.py`; don't redefine.
- Depth limit counts groups only, root = 1 (backend Task 1 and frontend Task 15 agree).
- Task 13: each `/conditions/schema` field must carry `options: [{id, name}]` (catalog shape), or
  `leafText` shows dropdown values as "N values are no longer known".
- Location values have no name source yet (catalog has no location options); the engine/UI task
  that handles locations must supply names.
- `normalize` has one copy (`backend/conditions/tags.py`); `classify.py` imports it.
- Task 4 engine: read date-only fields (catalog type `date`, e.g. `dueDate`, stored as midnight
  UTC) with `conditions.fields.date_values` — the stored calendar day, never shifted to PT.
- Tasks 9/13: the conditions context catalog is `with_value_lists(load_catalog(...), store.list_rfis(pid))`
  (Discipline/Category as option lists, conditions only; the project catalog stays unchanged);
  cache it per data version; `/conditions/schema` options come from it.
- "Any text" and the search box share `fields.search_text(row)`.
- Tag parser deliberately differs from the classifier on repeated misspelled prefixes
  ("INC2/1NC3" -> {2, 3}, classifier {1, 2, 3}); `prove` will show it if UCSF has such text.

## Global Constraints

- **UCSF never stops working.** `main` untouched; never push. Every commit keeps the suites green: `env -u PG_TEST_DB poetry run pytest -q -p no:cacheprovider`, with `PG_TEST_DB=cadocmgr_test` where a task touches the store, and `cd frontend && npx vitest run && npm run lint && npm run build`.
- **Mode is data, read from `projects.conditions_mode` only** (never inferred from "views exist"). Existing projects `legacy`; new projects `conditions` only after Task 22. `legacy` code paths are byte-for-byte today's behaviour until phase F.
- **Proof gates (live UCSF, read-only):** Task 0 baseline `take`; Task 21 `prove --axis conditions` exit 0 and `received-check` 0 differences (DB and `--live`); Task 23 shadow `mismatches == 0` for 3 consecutive days with ≥ 1 check per day; then Task 24 switch. On any difference: stop, fix data or parser, never relax the comparison.
- **No project data in code.** The only legacy constants read are in `backend/conditions_legacy.py` + `conditions_cli migrate-legacy` (deleted in phase F).
- **No ids in the UI.** Fields, options, people, types by name only; ids may travel in JSON but are never rendered. Exact copy: unnamed field `Unnamed field`; unnamed option `Unnamed option`; unknown ids `1 value is no longer known` / `{n} values are no longer known`; connection person `The connected ACC account`; empty filter `All RFIs in scope`; diff/prove output names RFIs by number.
- **Limits (exact):** depth ≤ 4, ≤ 50 leaves, ≤ 200 values per leaf, ≤ 20 tag sets per project, ≤ 50 private views per user per project, ≤ 10 Try-it examples, view name 1–120 chars (same rule as `store.check_catalog_name`), names unique by `fold_name` among shared views and per owner among private views.
- **Dates in PT** (`ZoneInfo("America/Los_Angeles")`), "today" = PT date of `ctx.now_pt`. `before`/`after` exclusive on PT calendar days.
- **Access** (spec §Permissions): see shared + own private, Try-it on `filter`/`scope`/`base`/`received` → `view`; private view CRUD → `view` (owner only); create shared → `edit_rules`; edit/delete own shared → `edit_rules`; edit/delete any shared, base filter, reorder → `edit_settings`; scope/received/tags → `edit_settings`; Try-it `highlight` → `edit_rules`; decide → `decide`. Others' private view → 404 (Admins included). Audit (same transaction, before/after): `view_created`, `view_updated`, `view_deleted`, `views_reordered` (shared only), `scope_updated`, `received_updated`, `tag_sets_updated`, `conditions_mode_set`.
- **Optimistic concurrency:** `version` on each view and each settings document; stale → 409 with the current copy.
- Frontend work uses the `impeccable` skill before and `taste` after (user rule, incl. subagents).
- Conventional-commit subjects; commit after every task. New dataclass/constructor params go last with defaults.

## Review Focus

1. **First sync after migration 9 marks every in-scope UCSF RFI "new".** `became_candidate_at` now follows `in_scope`; if `in_scope` started all-false, every row would "join" on its next upsert. Expected: migration 9 backfills `in_scope` with today's SQL rule; an upsert of an already-in-scope row leaves `became_candidate_at` unchanged. Pinned in Task 7 (`test_upsert_after_migration_keeps_became_candidate_at`).
2. **ACC returns the Increment dropdown value as label text, or a catalog name exists for an Increment option the field list lacks.** Legacy ignores both (field-list ids only); the engine resolves via `matches_option` and catalog names (piece 2 rule). Expected: `prove` shows any such RFI; if it does, stop and ask the user (Open question 2) — never special-case the engine. Pinned as explicit engine behaviour in Task 4 and surfaced by Task 21.
3. **Saved search terms that are only an INC tag** ("INC 3" saved for INC 3). Legacy strips them (`strip_increment_terms`). Expected: the migrated `query` is the stripped term list; the by-name alias strips `q` for INC-named views; `prove` passes `q=""` on the conditions side so a wrong migrated query cannot be masked. Pinned in Tasks 6, 11, 12.
4. **A stored filter stops compiling** (unknown `v`, deleted tag set). Expected: never a 500, never a blank view: the filter (or base filter) is skipped with the exact warning; scope keeps its last materialised rows plus an admin warning. Pinned in Task 11.
5. **Two people edit the same view / settings, or a scope save lands mid-sync.** Expected: stale `version` → 409 with current copy, nothing written; a scope saved during a sync is re-materialised at that sync's end (hash compared under the lock), and views meanwhile evaluate the new scope in-process. Pinned in Tasks 8, 10, 13.

---

## File Structure

| File | Responsibility |
|---|---|
| `backend/conditions/__init__.py` (create) | Package marker; re-exports `compile`, `validate`, `describe`, `ConditionContext`, `CompileError` |
| `backend/conditions/model.py` (create) | JSON model, parse, limits, operator table, `validate`, `describe`, `ConditionContext`, `CompileError` |
| `backend/conditions/tags.py` (create) | `TagSet`, `Finding`, `find(text, tagset)` (generalised `classify.TAG_RE`), `normalize` |
| `backend/conditions/fields.py` (create) | Value accessors per field key (catalog, pseudo-fields `daysOpen`/`anyText`, `receivedByNyaAt`), PT dates, person ids, status groups |
| `backend/conditions/engine.py` (create) | `compile`, `Compiled` (`matches`, `explain`, `reads`, `time_dependent`, `signature`), `compile_base` (bucketing), `search_hint` |
| `backend/conditions/history.py` (create) | `received_at(activities, compiled)` |
| `backend/conditions/project.py` (create) | Project glue: context, scope condition/hash/predicate, `ensure_scope`, received definition + hash, `rederive_received`, tag sets in use, `effective_mode` |
| `backend/conditions_legacy.py` (create; deleted in phase F) | Legacy → data: tag set `inc`, scope, received, INC N base filters, query conversion, legacy mirror |
| `backend/conditions_cli.py` (create) | `migrate-legacy`, `received-check`, `mode` |
| `backend/db.py` (modify) | Migration 9; `DATA_TABLES` |
| `backend/store.py`, `backend/errors.py`, `backend/pg_store.py`, `tests/fakes.py` (modify) | Store protocol + both implementations: `in_scope`, rescope, settings docs, mode, received v2, views, view decisions, visits copy, shadow counters |
| `backend/sync.py` (modify) | Scope predicate on upserts, mode-aware reconcile/details/crawl order, received v2, end-of-run `ensure_scope` + `rederive_received` |
| `backend/views.py` (modify) | Mode-aware `ViewService`: conditions path, by-name alias, shadow compare, view decisions/visits, received v2 |
| `backend/snapshot_cli.py` (modify) | Axis `conditions`, `--conditions-mode`, sections `scope`, `received` |
| `backend/app.py` (modify) | Views, conditions, settings routes; `/config/increments` mirror/410; admin health shadow; new-project defaults (Task 22) |
| `frontend/src/lib/conditions.js`, `lib/views.js`, `lib/conditionsSetup.js` (create) | Pure view-models: operators, wording, tree edits, client limits, views listing/mode/save-as rules, Try-it runner, setup sections |
| `frontend/src/components/conditions/ConditionEditor.jsx`, `TryItPanel.jsx`, `ValuePicker.jsx` (create) | The shared editor (reused by piece 4) |
| `frontend/src/pages/MainPage.jsx`, `components/filters/FiltersPanel.jsx`, `hooks/useView.js`, `components/SaveViewDialog.jsx` (create) | View picker, filters summary, Save / Save as |
| `frontend/src/components/ConfigTab.jsx` (modify) | Views tab in conditions mode |
| `frontend/src/components/setup/ScopeSection.jsx`, `ReceivedSection.jsx`, `TagsSection.jsx` (create), `pages/ProjectSetupPage.jsx` (modify) | Setup sections |

## Parallel build map

| Wave | Tasks (parallel within a wave) | Needs merged | Deploy |
|---|---|---|---|
| 0 | **0** live baseline (main session, user present) | — | n/a |
| A | **1** model · **2** tag parser · **7** migration 9 + scope/settings store · **15** frontend pure libs | — | safe (dark code; migration additive + backfilled) |
| B | **3** field accessors · **8** views/decisions store · **16** editor components | 3: 1 · 8: 7 · 16: 15 | safe |
| C | **4** engine | 1, 2, 3 | safe (unused) |
| D | **5** received from history · **6** legacy converter + equivalence · **9** project glue | 5: 4 · 6: 4 · 9: 4, 7, 8 | safe (unused) |
| E | **10** sync · **11** ViewService · **14** conditions CLI | 10: 9 · 11: 6, 9 · 14: 5, 6, 9 | safe: legacy paths unchanged, `in_scope`/received v2 only maintained |
| F | **12** snapshot axis · **13** API routes · **17** main page · **18** ConfigTab views tab · **19** setup sections | 12: 11 · 13: 11 · 17: 16 · 18: 16 · 19: 16 | safe **only with** the mode gate: frontend switches on `mode === "conditions"`, setup sections read-only unless `conditions` |
| G | **20** frontend live check against Task 13 (user) → **21** UCSF seed + prove + received-check (live; user present) | everything above | data write (seed), no mode change |
| H | **22** new-project defaults (**HOLD until 17–20 merged and checked**) · **23** shadow 3 days (`mode shadow`) | 21 | 22: hold point; 23: data |
| I | **24** switch UCSF to `conditions` (user OK) → **25** phase F cleanup (deferred: one release + user OK) | 23 | data / deferred |

File-disjointness: A (conditions/model.py · conditions/tags.py · db/store/errors/pg_store/fakes · frontend lib/conditions.js+views.js+conditionsSetup.js); B (conditions/fields.py · store/pg_store/fakes/errors again — Task 8 is the only store task in B · components/conditions/*); D (conditions/history.py · conditions_legacy.py · conditions/project.py); E (sync.py · views.py · conditions_cli.py); F (snapshot_cli.py · app.py · MainPage/FiltersPanel/useView/SaveViewDialog · ConfigTab · setup/*+ProjectSetupPage). Frontend Tasks 17–19 build against the API JSON in Task 13's Interfaces with a mocked `api`; their live check is Task 20.

**Deploy-hold points (summary):**
1. **Task 22** (new projects start in `conditions` + default view) must not merge before Tasks 17–19 are merged and Task 20 checked: an old frontend on a `conditions` project would call by-name views that do not exist.
2. **Task 13's `GET /views` must report `mode` from the column only.** If it were derived from "views exist", Task 21's seed would flip UCSF's UI before the proof (exactly piece 2's incident). Pinned by `test_views_list_mode_follows_column_not_views`.
3. **Task 21 (seed)** runs only after waves A–F are deployed (migration 9 applied, sync maintaining `in_scope` and received v2 for ≥ 1 full sync).
4. **Task 24 (switch)** only after the Task 23 gate; **Task 25** only after one release and the user's OK.

---

### Task 0: Baseline snapshot of UCSF (gate, no code)

- [ ] **Step 1:** `poetry run python -m backend.snapshot_cli take --project <ucsf id> --out backups/snapshot-pre-conditions.json`; report per-view counts to the user.

### Task 1: Condition model, limits, validation, description

**Files:** Create `backend/conditions/__init__.py`, `backend/conditions/model.py`; Test `tests/test_conditions_model.py`

**Interfaces — Produces:**
- `CONDITION_VERSION = 1`; `MAX_DEPTH = 4`, `MAX_LEAVES = 50`, `MAX_VALUES = 200`, `MAX_TAG_SETS = 20`.
- `@dataclass(frozen=True) class ConditionContext: catalog: Catalog; tag_sets: Mapping[str, TagSet]; connection_user_id: str | None; people_names: Mapping[str, str]; now_pt: datetime` (tz-aware PT). `TagSet` is imported only under `TYPE_CHECKING` (Task 2); model code uses `ctx.tag_sets[id].name` duck-typed.
- `@dataclass(frozen=True) class CompileError: messages: tuple[str, ...]` (a value, never raised to callers).
- Nodes: `Group(op: Literal["all","any","none"], children: tuple[Node, ...], label: str | None)`; `Leaf(field: str, op: str, values: tuple, value: int | str | None, tag: str | None, match: Literal["clean","any","other","none"] | None, label: str | None)`. JSON: group `{"all"|"any"|"none": [...], "label"?}`; leaf `{field, op, values?, value?, tag?, match?, label?}` (`value` = N days for `within_next_days`/`within_last_days`/`more_than_days_ago`/`more_than`/`at_most`, `"YYYY-MM-DD"` for `before`/`after`).
- `OPERATORS: dict[str, tuple[str, ...]]` by kind: `status` → `in`; `options`/`location` → `in, has_value, is_empty, has_tag` (`has_tag` options only); `people` → `in, is_empty`; `date` → `overdue` (key `dueDate` only), `within_next_days, within_last_days, more_than_days_ago, before, after, is_empty`; `number` → `more_than, at_most` (`daysOpen` only; catalog `number` fields too); `text` → `contains, has_tag`. `complex`/`unknown` → none.
- `parse(cond: dict) -> tuple[str, Node] | CompileError` — `(kind, root)`; checks `v == 1`, `kind == "rfi"`, shapes, limits. People values `{"person": str}` / `{"ref": "connection"}`.
- `kind_of(field_key: str, catalog) -> str | None` — `status` for key `status`; pseudo keys from Task 3's names are hard-wired here as `{"daysOpen": "number", "anyText": "text"}`; else `catalog.field(key).value_kind`; unknown key → None (evaluates false; **not** a validation error, per catalog contract; `validate` reports it as a warning-free pass).
- `validate(cond, ctx, *, require_leaf: bool = False) -> list[str]` — plain-language messages naming fields by catalog name (unnamed → `Unnamed field`): operator not allowed for the field's kind, missing/extra value (`"Due date: 'within next days' needs a number of days"`), unknown tag set, tag value outside the set, limits (`"A condition can have at most 50 rules"`, `"Groups can be nested at most 4 deep"`, `"{Field}: at most 200 values"`), unknown `v` (`"This filter was saved by a newer version of the app"`), and with `require_leaf` an empty tree (`"Add at least one condition"`).
- `leaves(node) -> Iterator[Leaf]`; `referenced_tag_sets(cond) -> set[str]`; `referenced_fields(cond) -> set[str]`.
- `describe(cond, ctx) -> str` — e.g. `Status is any of Open, Open (Rev. 1) and Assigned to is any of The connected ACC account`; group words `All of` / `Any of` / `None of`; a leaf with `label` uses the label; empty tree → `All RFIs in scope`; unnamed/unknown per Global Constraints.

- [ ] **Step 1: Write failing tests:** `test_parse_valid_examples` (the spec's JSON example); `test_unknown_version_is_compile_error_not_raised`; `test_limits_depth_leaves_values` (depth 5, 51 leaves, 201 values → messages); `test_empty_groups_semantics_shape` (`all: []`, `any: []`, `none: []` parse); `test_require_leaf_refuses_empty`; `test_operator_not_allowed_for_kind` (`contains` on `status`); `test_overdue_only_on_due_date`; `test_missing_value_message_exact` (the spec's "Due date" sentence); `test_unknown_field_is_not_an_error`; `test_unknown_tag_set_and_out_of_range_value`; `test_describe_names_only` (UUID regex never matches the output; unnamed option → `Unnamed option`; unknown → `1 value is no longer known`; connection → `The connected ACC account`); `test_describe_empty_is_all_rfis_in_scope`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_conditions_model.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(conditions): condition model, limits, validation and plain-language description`

### Task 2: Generic tag parser

**Files:** Create `backend/conditions/tags.py`; Test `tests/test_conditions_tags.py`

**Interfaces — Produces:**
- `normalize(text) -> str` — identical to `classify.normalize` (moved copy; `classify` keeps its own until phase F).
- `@dataclass(frozen=True) class TagSet: id: str; name: str; word: str; values_from: int; values_to: int; misspellings: tuple[str, ...]` with `from_json(d) -> TagSet` (keys `id, name, word, values: {from, to}, misspellings`; ValueError on bad shape, `1 <= from <= to <= 999`, word 1–20 chars), `to_json()`, `digest() -> str` (sha1 of canonical JSON).
- `@dataclass(frozen=True) class Finding: raw: str; values: frozenset[int]; kind: Literal["clean", "misspelled"]`.
- `find(text, tagset) -> list[Finding]` — the spec's rules 1–6. Regex built once per `digest()` (`functools.lru_cache(maxsize=64)`): `_LEFT` as in classify; clean prefix = `word` not followed by `.`/`_`; misspelled prefixes = `misspellings` (escaped, longest first) + `word_` + `word(?=\.\d)`; value alternation = the set's values as strings sorted longest first, each `(?!\d)` (generalises `[1-6](?!\d)`); joiners, inclusive dash ranges, atomic list, tail `(?!/\d{2,4})(?!\.\d)` exactly as classify. Process-wide memo `lru_cache(maxsize=50_000)` keyed by `(digest, text)`.
- `find_labels(labels: Iterable[str], tagset) -> list[Finding]` — dropdown rule: clean findings only.
- `findings_key(findings) -> list` — sorted `[raw, sorted(values), kind]` (for signatures).

- [ ] **Step 1: Write failing tests:** `test_classify_suite_through_generic_parser` — parametrize over every `text_evidence` case in `tests/test_classify.py` (import its case tables; where it has none, copy the literal cases) and assert `{values}`/`kind` equal `classify.text_evidence(...)` incs/kind with `exact→clean`, `typo→misspelled`, for tag set `inc` (word `INC`, 1–6, misspellings `Increment, I NC, LNC, 1NC, |NC, INK, IMC, ICN, NC`); `test_spec_examples` (every example line in spec §"Has tag", incl. `"INC 3, 4th floor"` → {3,4}, `"INC2-5"` → {2,3,4,5}, `"INC 3/4/2026 minutes"` → none, `"Refer to sheet S-NC3.1"` → none, `"INC 7"` → none, `"Acme Inc. 3-inch"` → none, `"vendor_INC3_revA.pdf"` → none); `test_other_word_and_range` (word `WP`, 1–20: `"WP 12"` → {12}, `"WP 120"` → none); `test_dropdown_labels_clean_only`; `test_tagset_from_json_rejects_bad_shapes`; `test_digest_changes_with_misspellings`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_conditions_tags.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(conditions): generic tag parser proven against the classifier suite`

### Task 3: Field accessors

**Files:** Create `backend/conditions/fields.py`; Test `tests/test_conditions_fields.py`

**Interfaces — Consumes:** Task 1 (`ConditionContext`), `catalog.Catalog`, `fields.attr_values`, `rfi_columns.parse_ts`. **Produces:**
- `PT = ZoneInfo("America/Los_Angeles")`; `PSEUDO_FIELDS = {"daysOpen": ("Days open", "number"), "anyText": ("Any text (title, question, RFI #)", "text")}`; `RECEIVED_KEY = "receivedByNyaAt"`.
- `STATUS_GROUPS: tuple[tuple[str, tuple[str, ...]], ...]` — `("Open", ("open","openRev1","openRev2"))`, `("Answered", ("answered","answeredManager","answeredRev1","answeredRev2"))`, `("Closed", ("closed",))`, `("Void", ("void",))`, `("Draft", ("draft",))`, `("Submitted", ("submitted",))`, `("Rejected", ("rejected",))`; `CLOSED_STATUSES = ("closed", "void")`.
- `raw_values(data: dict, key: str) -> list` — built-in: `data.get(key)` as list (None/"" dropped; list values flattened one level); custom key: `attr_values` of the `customAttributes` entry with that id; `anyText`: `[" \n".join(str(data.get(k) or "") for k in ("title","question","customIdentifier"))]`; `receivedByNyaAt`: `data.get("receivedByNyaAt")` (callers inject it).
- `person_ids(value) -> set[str]` — `id`/`oxygenId`/`autodeskId` of dicts (nested lists), plain strings as ids.
- `pt_date(value) -> date | None` — `parse_ts` → PT calendar date; a bare `YYYY-MM-DD` is that date.
- `today(ctx) -> date`; `days_open(data, ctx) -> int | None` — whole days from `createdAt` to `closedAt` if status in `CLOSED_STATUSES` and `closedAt` set, else to today (PT dates).
- `option_labels_for(data, key, catalog) -> list[str]` — for each stored value of an options field: the option resolved by `CatalogField.matches_option` over the field's options (id exact first, then folded name), its catalog name; unresolved / unnamed values contribute nothing (rfiTypeId uses the catalog's `rfiTypeId` options).
- `text_values(data, key) -> list[str]` — `normalize()`-d strings.

- [ ] **Step 1: Write failing tests:** `test_raw_values_builtin_custom_pseudo`; `test_any_text_haystack_equals_matches_query_haystack` (same string as `fields.matches_query` builds, before lowercasing); `test_person_ids_nested`; `test_pt_date_boundaries` (`2026-03-08T07:59:59Z` and `08:00:00Z` around DST; `2026-12-01T07:59Z` → Nov 30 PT); `test_days_open_closed_vs_open`; `test_option_labels_for_id_and_folded_text` (`"  inc   3 "` resolves to option "INC 3"; unnamed option contributes nothing; unknown id nothing); `test_status_groups_cover_status_options` (every `acc.fields.STATUS_OPTIONS` id in exactly one group).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(conditions): field value accessors, PT dates, status groups`

### Task 4: Engine

**Files:** Create `backend/conditions/engine.py`; Modify `backend/conditions/__init__.py` (exports); Test `tests/test_conditions_engine.py`

**Interfaces — Consumes:** Tasks 1–3. **Produces:**
- `SIGNATURE_VERSION = 1`.
- `compile(cond: dict, ctx) -> Compiled | CompileError` — parse + `validate` (non-empty message list → `CompileError`), then nested closures built once.
- `class Compiled`: `matches(data: dict) -> bool`; `explain(data) -> dict` = `{"matchedBy": str, "reason": str}` — `matchedBy` keeps today's format: comma-joined catalog field **names** of matched `has_tag` leaves, `name~raw` when only misspelled findings matched (`labels.matchedByLabel` keeps working); `reason` = matched leaf labels/descriptions joined by `"; "`; `reads: frozenset[str]` (field keys); `time_dependent: bool` (any date/`daysOpen`/`overdue` leaf or `receivedByNyaAt`); `signature(data) -> str` = sha1 hex[:16] of JSON `[SIGNATURE_VERSION, sorted [field, tag, findings_key] per has_tag leaf (deduped by (field, tag)), sorted [key, sorted repr of raw_values] for every other read field]`.
- Semantics exactly spec §Operators, plus: empty `all` true, empty `any` false, empty `none` true; `has_tag` on a text field = `find` over each `text_values`; on an options field = `find_labels(option_labels_for(...))` (clean only); `in` on options = any stored value `matches_option` any listed id; `has_value`/`is_empty`; people `in` = `person_ids(value) ∩ resolved ids` non-empty, where `{"ref": "connection"}` → `ctx.connection_user_id` (None → matches nothing); `overdue` = due date < today and status not in `CLOSED_STATUSES`; `contains` = any phrase, `normalize().casefold()`, is a substring of any `normalize().casefold()` value; missing value → false except `is_empty`. Unknown field key → leaf false. Tag findings memoised per `Compiled` instance per (field, text).
- `@dataclass class CompiledBase: include: Compiled; review: Compiled | None` with `bucket(data) -> Literal["include", "review"] | None` (include first, then review) and `signature(data)` over include ∪ review reads/leaves; `compile_base(base: dict, ctx) -> CompiledBase | CompileError` (`base = {"include": cond, "review": cond | None}`; both `require_leaf`).
- `search_hint(cond, ctx) -> dict` — top-level `all` (or a lone leaf) children only: `status in` → `{"status": [...]}`; `assignedTo in` → `{"assignedTo": [ids]}` (connection resolved; skipped if unresolvable); anything else ignored; `{}` = list everything.

- [ ] **Step 1: Write failing tests** (table-driven): `test_status_in`; `test_options_in_by_id_and_label_text` (Review Focus 2: a value equal to the option's folded **name** matches; an unnamed option matches by id only); `test_has_value_is_empty`; `test_people_in_ref_connection_and_person` (oxygenId match; no connection → false); `test_date_ops_pt_boundaries` (each date op at today−N−1/−N/today/+N/+N+1, `before`/`after` exclusive, missing date false except `is_empty`); `test_overdue_excludes_closed_void`; `test_days_open`; `test_contains_normalized_casefold`; `test_any_text`; `test_has_tag_modes_clean_any_other_none` (text and dropdown; dropdown ignores misspellings); `test_empty_groups`; `test_none_group`; `test_unknown_field_false`; `test_compile_errors_returned_not_raised`; `test_explain_matched_by_format` (`"Title"` vs `"Title~NC3"` with catalog names); `test_signature_ignores_words_outside_tags` and `test_signature_changes_with_tag_or_type`; `test_compiled_base_bucket_order`; `test_search_hint_superset_rules` (status leaf under `any` → `{}`); `test_time_dependent_flags`; `test_bench_engine` — skipped unless `CONDITIONS_BENCH=1`: 7 000 synthetic rows, scope-like condition ≤ 300 ms; 600 rows × UCSF INC base filter ≤ 60 ms.
- [ ] **Step 2: Run** `poetry run pytest tests/test_conditions_engine.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS (and once with `CONDITIONS_BENCH=1`, report timings).
- [ ] **Step 5: Commit** `feat(conditions): evaluation engine, base-filter bucketing, signatures, search hint`

### Task 5: Received date from history

**Files:** Create `backend/conditions/history.py`; Test `tests/test_conditions_history.py`

**Interfaces — Consumes:** Task 4. **Produces:**
- `RECEIVED_LEAF_KINDS = ("status", "options", "people")`; `check_received_definition(defn: dict, ctx) -> list[str]` — `{"v": 1, "kind": "rfi", "when": "first_true_in_history", "condition": cond, "fallback": [built-in date keys]}`; only those kinds, not time-dependent, `require_leaf`.
- `received_at(activities, compiled) -> datetime | None` — earliest `published` of an entry where `compiled.matches(entry["rfi"])` **or** `compiled.matches(partial)`; `partial` = `{propertyName or customAttributeId → newValue}` from `differences` (custom attribute diffs become a `customAttributes` list). People leaves on these records use `activity._mentions` semantics (nested ids; substring on plain text) — implemented by passing `people_match="mentions"` into a dedicated compile of the definition: `compile_received(defn, ctx) -> Compiled | CompileError`.
- `received_value(data, derived_at, defn) -> datetime | None` — `derived_at`, else first non-empty `fallback` key (`openedAt`, `createdAt`).

- [ ] **Step 1: Write failing tests:** `test_equals_activity_received_at_on_fixtures` — for recorded activity fixtures (reuse `tests/test_activity.py` fixtures; add a trimmed copy via `history.trim_activity`), `received_at(entries, compile_received(DEFAULT, ctx))` == `activity.received_at(entries, user_id)` for full **and** trimmed entries; `test_snapshot_or_changed_values`; `test_plain_text_mention_matches`; `test_definition_rejects_dates_and_time_dependent`; `test_received_value_fallback_order`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(conditions): received-by date from activity history`

### Task 6: Legacy converter and equivalence

**Files:** Create `backend/conditions_legacy.py`; Test `tests/test_conditions_legacy.py`

**Interfaces — Consumes:** Tasks 2, 4; `classify`, `fields.strip_increment_terms`, `fields.parse_query`, `store.OPEN_STATUSES`. **Produces:**
- `LEGACY_TAG_SET: dict` — `{"id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6}, "misspellings": ["Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"]}`.
- `legacy_scope() -> dict` — `status in OPEN_STATUSES` AND `assignedTo in [{"ref": "connection"}]`.
- `legacy_received() -> dict` — the spec §3 JSON.
- `legacy_base_filter(n: int) -> dict` — spec §UCSF migration with T=`rfiTypeId`, D=`classify.INCREMENT_ATTR`, Ti=`title`, Q=`question`; `nd(S)`, the 12 `settled` groups; leaves labelled (`"Type names INC {n}"`, `"Increment field says INC {n}"`, `"Title tag INC {n}"`, `"Question mentions INC {n}"`); 28 leaves, depth 4.
- `legacy_view_query(search_term: str, n: int) -> str` — `strip_increment_terms(parse_query(search_term), n)` re-joined with `" OR "`, a term containing whitespace-delimited `OR` or a `"` re-quoted; `parse_query(result) == stripped terms`.
- `legacy_view(n, saved_cfg: dict | None) -> dict` — `{id: f"inc-{n}", name: f"INC {n}", visibility: "shared", owner_key: None, filter: {"v":1,"kind":"rfi","root":{"all":[]}}, base_filter: legacy_base_filter(n), query, columns: saved fields or [], position: n}`.
- `legacy_signature_fresh(data, decision_signature, types) -> bool` — `classify.evidence_signature(classify.collect_evidence(data, types, fields.increment_options())) == decision_signature`.
- `mirror_config(view: dict) -> tuple[str, dict] | None` — for `inc-N` views: `("INC N", {"searchTerm": view.query, "fields": view.columns})` (conditions-mode edits written back for rollback; Task 13).

- [ ] **Step 1: Write failing tests:** `test_equivalence_legacy_classify_vs_engine` — over `fx.real_rfis()` + a generated grid (type ∈ {none, INC m, "INC 3/4"-free names}, dropdown ∈ {none, INC m}, title ∈ {none, clean m, misspelled m, two increments}, question ∈ {none, mentions m}) with the field-list Increment options named in the catalog: for N = 1…6, legacy `classify(ev, N)` tier (`high`→`include`, `review`→`review`, None→None) == `compile_base(legacy_base_filter(N), ctx).bucket(data)`; includes the title + Increment cases (agreement via dropdown, via type, question naming another increment, title/Increment naming several); `test_freshness_equivalence` — legacy fresh ⇔ v2 fresh after a simulated migration and after edits (title words outside tags: both fresh; tag/type/dropdown change: both stale); `test_base_filter_limits` (28 leaves, depth 4, `validate(..., require_leaf=True) == []`); `test_view_query_roundtrip` (`"INC 3"` → `""`; `"INC3 OR \"fire OR smoke\""` → `"\"fire OR smoke\""`); `test_mirror_config_only_inc_views`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(conditions): legacy rules as data, proven equivalent to the classifier`

### Task 7: Migration 9, scope materialisation, settings documents, mode

**Files:** Modify `backend/db.py`, `backend/store.py`, `backend/errors.py`, `backend/pg_store.py`, `tests/fakes.py`; Test `tests/test_store_contract.py`

**Interfaces — Produces:**
- `db._MIGRATION_CONDITIONS` (version 9), self-contained:
  - `rfis.in_scope boolean NOT NULL DEFAULT false`, then **backfill** `UPDATE rfis r SET in_scope = true WHERE r.status = ANY(ARRAY['open','openRev1','openRev2']) AND EXISTS (SELECT 1 FROM acc_identity i WHERE i.id = r.project_id AND i.user_id = ANY(r.assigned_ids))`; index `rfis_in_scope ON rfis (project_id) WHERE in_scope AND deleted_at IS NULL`.
  - `projects`: `scope_version int NOT NULL DEFAULT 0`, `scope_hash text`, `conditions_mode text NOT NULL DEFAULT 'legacy' CHECK (conditions_mode IN ('legacy','shadow','conditions'))`.
  - `rfi_derived`: `received_at_v2 timestamptz`, `received_def_hash text`.
  - `views` and `view_decisions` (DDL here; methods in Task 8): `views(project_id REFERENCES projects, id text CHECK (id ~ '^[a-z0-9][a-z0-9-]{0,62}$'), item_kind text NOT NULL DEFAULT 'rfi' CHECK (item_kind IN ('rfi')), name text NOT NULL, visibility text NOT NULL CHECK (IN ('private','shared')), owner_key text, filter jsonb NOT NULL, base_filter jsonb, query text NOT NULL DEFAULT '', columns jsonb NOT NULL DEFAULT '[]', position int NOT NULL DEFAULT 0, version int NOT NULL DEFAULT 1, created_at/created_by/updated_at/updated_by NOT NULL, PRIMARY KEY (project_id, id), CHECK (visibility = 'shared' OR (owner_key IS NOT NULL AND base_filter IS NULL)))`; unique indexes `(project_id, item_kind, lower(name)) WHERE visibility = 'shared'` and `(project_id, item_kind, owner_key, lower(name)) WHERE visibility = 'private'`; `view_decisions(project_id, view_id, rfi_id, decision CHECK IN ('accepted','rejected') NULL, signature text, version int NOT NULL, decided_at, decided_by, PRIMARY KEY (project_id, view_id, rfi_id))` (no FK to `views`: decisions outlive a deleted view).
  - `DATA_TABLES` and `store.PROJECT_DATA_TABLES` gain `views`, `view_decisions`.
- In `backend/store.py`: `CONDITIONS_MODES = ("legacy", "shadow", "conditions")`; `SETTINGS_KEYS = ("scope", "received:rfi", "tag_sets:rfi")`; `ScopeFn = Callable[[dict], bool]`; `legacy_in_scope(data, user_id) -> bool` (= `is_candidate(extract_columns(data), False, user_id)`).
- In `backend/errors.py`: `class StaleSettings(Exception)` (attrs `version: int`, `value`).
- Protocol (both stores):
  - `upsert_search_rows(pid, rows, *, scope: ScopeFn | None = None)` / `upsert_detail_rows(..., scope=None)` — `in_scope` = `scope(merged data)`, `None` → `legacy_in_scope` with the project's identity user (today's rule). `became_candidate_at`: insert → now if in scope; update → now iff newly in scope (`excluded in_scope AND NOT (stored row live AND stored in_scope)`), else unchanged. Replaces the SQL status/assignee expression.
  - `scope_ids(pid) -> set[str]`, `scope_rows(pid) -> list[StoredRfi]` (in scope, live, ordered `id COLLATE "C"`), `scope_without_detail(pid) -> list[str]`.
  - `rescope(pid, scope: ScopeFn, scope_hash: str) -> int` — one transaction, project row `FOR UPDATE`; recompute `in_scope` for every row; rows newly in scope get `became_candidate_at = first_seen_at`; sets `projects.scope_hash`; returns rows changed.
  - `get_project` dicts gain `scope_version`, `scope_hash`, `conditions_mode`.
  - `set_conditions_mode(pid, mode, by) -> dict` — ValueError on unknown mode; audit `conditions_mode_set {before, after}`.
  - `get_settings_doc(pid, key) -> {"version": int, "value": Any | None}` — `scope` reads `projects.scope`/`scope_version`; others `app_config` value `{"version", "value"}` (absent → version 0, value None).
  - `put_settings_doc(pid, key, value, expected_version, by) -> int` — one transaction, row lock; version ≠ expected → `StaleSettings(current version, current value)`; audit `scope_updated` / `received_updated` / `tag_sets_updated` `{before, after}`; returns new version.
  - `set_received_v2(pid, values: dict[str, tuple[datetime | None, str]])` (upserts `rfi_derived` rows); `received_backlog(pid, def_hash, limit) -> dict[str, list[dict]]` — rows with stored `activity_entries` and `received_def_hash IS DISTINCT FROM def_hash`, in-scope first then newest `acc_updated_at`; `get_rfi_derived` adds `receivedAtV2`, `receivedDefHash`.

- [ ] **Step 1: Write failing contract tests** (InMemoryStore and, with `PG_TEST_DB`, Postgres): `test_upsert_in_scope_legacy_rule_default`; `test_upsert_in_scope_custom_predicate`; `test_became_candidate_matches_legacy_rule` (table: new in-scope row, out→in, in→in, in→out→in, deleted→revived — same timestamps as the old SQL); `test_upsert_after_migration_keeps_became_candidate_at` (Review Focus 1: rows forced to `in_scope = false`, then the migration's backfill `UPDATE` (Postgres; the fake exposes `_backfill_in_scope()` doing the same), then an unchanged upsert → `became_candidate_at` unchanged); `test_scope_rows_ids_without_detail`; `test_rescope_newly_in_gets_first_seen_and_sets_hash`; `test_settings_doc_versioning_and_409` (`StaleSettings` carries current; nothing written); `test_settings_doc_audit_rows`; `test_scope_doc_reads_legacy_projects_scope`; `test_conditions_mode_default_legacy_set_and_audit`; `test_received_v2_and_backlog_order`; `test_rfi_derived_new_keys`; update `test_register_existing_changes_no_data_rows` table set.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -q` — FAIL.
- [ ] **Step 3: Implement** migration, helpers, both stores (Postgres: per-row `sc boolean[]` param in `_upsert`'s `unnest`).
- [ ] **Step 4: Run** `poetry run pytest -q` and `PG_TEST_DB=cadocmgr_test poetry run pytest tests/test_store_contract.py -q` — PASS.
- [ ] **Step 5: Commit** `feat(conditions): migration 9, materialised scope, settings documents, mode`

### Task 8: Views and view decisions store

**Files:** Modify `backend/store.py`, `backend/errors.py`, `backend/pg_store.py`, `tests/fakes.py`; Test `tests/test_store_contract.py`

**Interfaces — Consumes:** Task 7 DDL. **Produces:**
- `@dataclass(frozen=True) class ViewDecision: rfi_id: str; view_id: str; decision: str | None; signature: str | None; version: int; decided_at: datetime; decided_by: str`.
- `errors.StaleView(Exception)` (attr `view: dict`); `DuplicateName` reused with `what="view"`.
- `MAX_PRIVATE_VIEWS = 50`; `new_view_id(name) -> str` = slug of name (`[a-z0-9-]`, ≤ 40) + `-` + 6 hex random (ids are never reused).
- View dict (store shape, camelCase-free): `{id, item_kind, name, visibility, owner_key, filter, base_filter, query, columns, position, version, created_at, created_by, updated_at, updated_by}`.
- Protocol: `list_views(pid, kind, owner_key) -> list[dict]` (shared by `position, name`; then the owner's private by name); `get_view_def(pid, view_id) -> dict | None`; `create_view(pid, kind, view: dict, by) -> dict` (name `check_catalog_name`; `DuplicateName`; private count > 50 → ValueError `too_many_private_views`; given `id` used verbatim, else `new_view_id`; audit `view_created` if shared); `update_view(pid, view_id, changes: dict, expected_version: int, by) -> dict` (keys `name, visibility, filter, base_filter, query, columns`; `StaleView`; `KeyError`; audit `view_updated {before, after}` if shared before or after); `delete_view(pid, view_id, expected_version, by)` (audit `view_deleted` if shared; decisions kept); `reorder_views(pid, kind, ids, by)` (exactly the shared ids, else ValueError; audit `views_reordered`).
  - `get_view_decisions(pid, view_id) -> dict[str, ViewDecision]`.
  - `decide_view_atomic(pid, view_id, rfi_id, decision, expected_version, expected_signature, evaluate, decided_by, *, mirror=None) -> ViewDecision` — as `decide_atomic` on `view_decisions`; `mirror: Callable[[StoredRfi | None], tuple[int, str] | None]` → also upsert `review_decisions (increment, legacy signature)` with its own version + 1, same transaction.
  - `decide_atomic(..., *, mirror=None)` (existing; new kw last) — `mirror: Callable[[StoredRfi | None], tuple[str, str] | None]` → also upsert `view_decisions (view_id, signature_v2)`, same transaction.
  - `replace_view_decisions(pid, view_id, rows: list[ViewDecision]) -> int`; `copy_visits(pid, mapping: dict[str, str]) -> int` (insert or keep the later `last_seen_at`).
  - `record_shadow(pid, checks: int, mismatches: int, last: dict | None)` / `get_shadow(pid) -> {"checks", "mismatches", "since", "last"}` (app_config `shadow:conditions`, atomic update).

- [ ] **Step 1: Write failing contract tests:** `test_views_crud_versions_and_409`; `test_view_names_unique_folded_shared_and_per_owner` (`" inc  1"` vs shared "INC 1" → DuplicateName; two owners may both have private "Mine"); `test_private_views_listed_only_for_owner`; `test_private_view_limit`; `test_reorder_requires_exact_shared_set`; `test_view_audit_shared_only`; `test_view_decision_cas_and_conflict`; `test_decide_mirrors_both_ways_same_tx` (a refused evaluate writes neither table); `test_deleted_view_keeps_decisions`; `test_replace_view_decisions_idempotent`; `test_copy_visits_keeps_later`; `test_shadow_counters_accumulate`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` + Postgres contract — PASS.
- [ ] **Step 5: Commit** `feat(conditions): views, view decisions, visits copy, shadow counters in the store`

### Task 9: Project glue

**Files:** Create `backend/conditions/project.py`; Test `tests/test_conditions_project.py`

**Interfaces — Consumes:** Tasks 4, 5, 7, 8, `catalog.load_catalog`. **Produces:**
- `scope_condition(project: dict) -> dict` — `projects.scope` `{"rfi": cond}` → cond; legacy `{"kind": "assigned_to_connection", "statuses": [...]}` → `status in statuses AND assignedTo in [connection]`; anything else → that legacy default.
- `load_tag_sets(store, pid) -> dict[str, TagSet]`; `received_definition(store, pid) -> dict` (absent → `DEFAULT_RECEIVED` = the spec §3 JSON).
- `context(store, pid, *, catalog=None, now=None) -> ConditionContext` (one store read each; `people_names` = `get_people`).
- `scope_hash(cond, tag_sets, catalog_version, user_id) -> str`; `received_hash(defn, tag_sets, catalog_version, user_id) -> str`.
- `scope_predicate(store, pid, ctx=None) -> tuple[ScopeFn, str] | CompileError` — compiled scope (refuses time-dependent or `receivedByNyaAt` leaves: `CompileError`), and its hash.
- `ensure_scope(store, pid) -> int | None` — **caller holds the sync lock**; hash ≠ `projects.scope_hash` → `rescope`; returns rows changed or None when current; scope `CompileError` → None + `logger.warning` (stored rows kept).
- `live_scope_rows(store, pid, ctx) -> tuple[list[StoredRfi], bool]` — stored hash current → `(scope_rows, False)`; else evaluate the predicate over all live rows in-process → `(rows, True)` ("stale" flag for a warning).
- `rederive_received(store, pid, limit=2000) -> int` — `received_backlog` → `received_at` (Task 5) → `set_received_v2`.
- `effective_mode(project, override: str | None = None) -> str`.
- `tag_sets_in_use(store, pid) -> set[str]` — scope, received, every view filter/base filter.

- [ ] **Step 1: Write failing tests:** `test_legacy_scope_shape_reads_as_condition` and `test_scope_condition_equals_is_candidate_on_fixtures` (all `fx.real_rfis()` × {connected user, other user}); `test_scope_refuses_time_dependent_and_received`; `test_hash_changes_with_scope_tagsets_catalog_user`; `test_ensure_scope_noop_when_current_rescope_when_changed`; `test_live_scope_rows_stale_fallback_no_writes` (with `MemoStore` — no write is attempted); `test_rederive_received_db_only`; `test_tag_sets_in_use`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(conditions): project context, scope hash and materialisation, received re-derivation`

### Task 10: Sync uses the project scope

**Files:** Modify `backend/sync.py`; Test `tests/test_sync.py`

**Interfaces — Consumes:** Task 9. **Produces** (`legacy` mode = today's searches, candidate sets and crawl order; only the materialisation runs in every mode):
- `_Run.scope_fn`, `_Run.scope_mode` — built at run start from `scope_predicate` and `effective_mode`; a `CompileError`/exception → `scope_fn=None` (legacy rule) + warning `scope could not be evaluated`.
- Every `upsert_*` passes `scope=self.scope_fn`.
- Non-legacy: `_reconcile` filter = `search_hint(...)` (`{}` = list everything), stored set = `scope_ids`; pre-state from `scope_rows`; details also for `scope_without_detail`; crawl order "in scope first" by `scope_fn`.
- Activity crawl (all modes): also `received_at` v2 with `compile_received(received_definition)` → `set_received_v2(..., (value, received_hash))` after `_save_history` succeeds.
- `_run_locked`, after `record_fields` and before the final `guard()`: `ensure_scope` then `rederive_received`; each wrapped `except Fenced: raise` / `except Exception` → warnings `scope not refreshed` / `received dates not refreshed`; counts `rescoped`, `received_rederived`.

- [ ] **Step 1: Write failing tests:** `test_legacy_mode_search_bodies_unchanged` (FakeAcc records the exact reconcile body `{"status": OPEN, "assignedTo": [user]}`); `test_conditions_mode_reconcile_uses_hint` and `test_hint_empty_lists_all`; `test_in_scope_written_on_upsert`; `test_rescope_at_sync_end_after_scope_change`; `test_scope_change_mid_run_rescoped_at_end`; `test_received_v2_stored_with_hash`; `test_rescope_failure_is_warning` (status `warning`, watermark set); `test_fenced_run_does_not_rescope`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_sync.py -q` — FAIL. **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(sync): materialise project scope, scope-driven reconcile, received v2`

### Task 11: ViewService — conditions path, alias, shadow

**Files:** Modify `backend/views.py`; Test `tests/test_views.py`, create `tests/test_views_conditions.py`

**Interfaces — Consumes:** Tasks 6, 8, 9. **Produces:**
- `ViewService(store, project_id, now=None, *, catalog_source=None, conditions_mode=None, shadow_sample=None)`; `effective_mode() -> str` (override, else the project column, read per request); `shadow_sample: Callable[[], bool]` default `random.random() < 0.2`.
- Warnings (exact): `WARN_FILTER_SKIPPED = "This view's filter could not be applied — showing all RFIs in scope"`; `WARN_BASE_SKIPPED = "This view's review rules could not be applied — showing all RFIs in scope"`; `WARN_SCOPE_UPDATING = "RFI list is being updated for a new scope"` (stale hash); admin-only `WARN_SCOPE_BROKEN = "The project scope could not be applied — showing the last saved list"`.
- `get_view_rows(view_id, user, q="", fields=None) -> dict` (any mode; private views of others → `NotFound`): rows = `live_scope_rows`; base filter (`compile_base`) with decision-first bucketing on `get_view_decisions` + `Compiled.signature`; view `filter`; saved `query` (`matches_query(parse_query(query))`); `q` (no stripping); fields, derived, sort as today. Payload = today's keys + `viewId`, `hasReview` (base filter has a review condition), `increment` (N for a view named "INC N", else None), `view` = name; `rows[...]["matchedBy"/"reason"]` from `explain`.
- `get_view(view, user, q, fields)`: mode `conditions` → alias: a shared view whose id equals `view` or whose name equals it; INC-named views strip `q` with `strip_increment_terms` (Review Focus 3); unknown → `NotFound`. Mode `legacy`/`shadow` → today's code; in `shadow` and `shadow_sample()`: `_shadow(name, n, result, user, q)` compares bucket id sets and per-row `decisionStale` with the same-named view's conditions result, `record_shadow(pid, 1, mismatch, last)` (`last = {"view", "at", "lines"}` naming RFIs by number), logs a warning on mismatch, never raises.
- `decide_view(view_id, rfi_id, decision, expected_version, signature, user)` (mode `conditions` only, else `ValueError("conditions_not_enabled")`, which the API maps to 409); mirror to `review_decisions` for `inc-N` views. Legacy `decide`: when the project has view `inc-N` with a base filter, pass `mirror` computing its v2 signature. `mark_seen_view(view_id, user, cutoff)` keys visits by view id; by-name in conditions mode aliases.
- Received in conditions mode: `received_at_v2` when `received_def_hash` equals the current hash, else `received_at`; via `received_value` (rows, `inc3Log`, `rfi_detail`).

- [ ] **Step 1: Write failing tests** (`test_views_conditions.py`, migrated fixture via Task 6 + Task 8 store calls): `test_conditions_buckets_equal_legacy_for_inc_views` (all 6 views, ids and counts); `test_view_without_base_lists_scope_matching_filter`; `test_saved_query_and_q_combine`; `test_alias_by_name_strips_inc_terms` (Review Focus 3); `test_others_private_view_not_found`; `test_broken_filter_skipped_with_warning` and `test_broken_base_skipped_with_warning` (Review Focus 4: unknown `v` stored directly); `test_stale_scope_hash_uses_in_process_rows_with_warning`; `test_decision_fresh_and_stale_v2`; `test_decide_view_mirrors_legacy_row`; `test_legacy_decide_mirrors_when_views_exist`; `test_shadow_records_zero_mismatch_when_equal` and `test_shadow_records_mismatch_with_rfi_numbers` (no ids in `last`); `test_shadow_never_raises` (engine error injected); `test_received_v2_only_when_hash_current`. Existing `tests/test_views.py` stays green unchanged (legacy default).
- [ ] **Step 2: Run** `poetry run pytest tests/test_views.py tests/test_views_conditions.py -q` — FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(views): conditions path, by-name alias and shadow comparison`

### Task 12: Snapshot axis `conditions`, sections `scope` and `received`

**Files:** Modify `backend/snapshot_cli.py`; Test `tests/test_snapshot_cli.py`

**Interfaces — Consumes:** piece 2's snapshot format 2 / `MemoStore` / `AXES`, Task 11. **Produces:**
- `AXES["conditions"] = ("legacy", "conditions")`; `build_for_axis(..., "conditions", value)` → `ViewService(store, pid, now=..., conditions_mode=value)` (catalog source unchanged).
- `snapshot()`: views by name (`VIEWS` = INC 1–6 unchanged); `q` = saved `searchTerm` when `effective_mode() != "conditions"`, else `""` (the view's own `query` applies). New sections: `scope` = `{"ids": sorted ids}` — legacy: `candidate_ids(pid, user)`; conditions: `scope_ids(pid)`, or the single entry `{"stale": true}` when the stored hash is not current (a difference: "scope: stored scope is out of date (run a sync)"); `received` = `{rfi id: iso | None}` over the section's scope ids, per mode's received rule.
- `SECTIONS` gains `scope` (`diff_scope`: `+`/`−` RFI numbers) and `received` (`diff_received`: `RFI n: a -> b`); `take ... [--conditions-mode legacy|conditions]` (in-process only).

- [ ] **Step 1: Write failing tests:** `test_prove_conditions_identical_after_migrate_legacy` (Task 6/8 fixture: seed like Task 14, rescope → `prove(..., "conditions")` → no lines); `test_prove_detects_wrong_saved_query` (migrated `query` emptied → `views` lines); `test_prove_detects_scope_difference_and_stale_hash`; `test_prove_received_section`; `test_take_conditions_mode_override_not_persisted`; `test_format1_and_catalog_axis_still_work`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(snapshot): conditions axis with scope and received sections`

### Task 13: API — views, conditions, settings

**Files:** Modify `backend/app.py`; Test `tests/test_app.py`, create `tests/test_app_conditions.py`

**Interfaces — Consumes:** Tasks 6, 8, 9, 11. **Produces** (all under `/api/projects/{pid}`, `project_access`, new routes added to `PROTECTED`; `/views/order` and `/views/refresh` declared before `/views/{id}`):
- `GET /views?kind=rfi` (view) → `{mode, canCreateShared, views: [{id, name, visibility, mine, hasReview, position, version, canEdit, canEditBase, filter, baseFilter, filterSummary, query, columns}]}`; **`mode` = the project column** (deploy-hold 2); `filterSummary` = `describe`.
- `POST /views` (view; shared needs `edit_rules`; `baseFilter` needs `edit_settings`) `{name, visibility, filter, query, columns, baseFilter?, fromViewId?}` → 201 view; `validate` messages → 422 `{"error": "invalid_condition", "messages": [...]}`; duplicate → 409 `{"error": "duplicate_name"}`; private limit → 422 `{"error": "too_many_private_views"}`.
- `PUT /views/{id}` `{version, ...changes}` → view; stale → 409 `{"error": "stale_view", "view": current}`; access per Global Constraints; `inc-N` edits of `query`/`columns` also write `config:increments` via `mirror_config`.
- `DELETE /views/{id}?version=` → 204. `PUT /views/order {ids}` (edit_settings) → `{views}`.
- `GET /views/{id}/rows?q=&fields=` (view) → Task 11 payload with `Server-Timing`. `POST /views/{id}/decisions` (decide) and `/views/{id}/seen` (view): id first; decisions by id while the mode is not `conditions` → 409 `{"error": "conditions_not_enabled"}`; a legacy name still routes to today's handlers (`GET /views/{view}` unchanged signature; it aliases in conditions mode inside `ViewService`).
- `POST /conditions/try` (view; `highlight` needs `edit_rules`) `{kind, target: scope|base|filter|received|highlight, condition | baseFilter | definition, viewId?}` → `{count, counts?: {items, review}, delta?: {added, removed}, examples: [≤10 {id, customIdentifier, title, why}], pending?, errors, durationMs}`; never writes, never calls ACC; `scope` over all live rows, delta vs stored scope; `base` over scope rows, counts without decisions; `filter`/`highlight` over the view's rows (or scope); `received`: count of in-scope RFIs whose date would change (from stored entries) + `pending` (no stored entries). Dispatch via `TRY_TARGETS: dict[str, Callable]` (piece 4 seam).
- `GET /conditions/schema?kind=rfi` (view) → `{fields: [{key, name, valueKind, operators}], statusGroups: [{name, statuses: [{id, name}]}], tagSets: [{id, name, from, to}], people: [{id, name}], connection: {ref: "connection", name: "The connected ACC account"}}` — visible catalog fields with filterable kinds + pseudo-fields + `receivedByNyaAt`; ids travel, names render.
- `POST /conditions/tags/parse` (view) `{tagSet, text}` → `{findings: [{raw, values, kind}]}`; bad tag set → 422.
- `GET/PUT /settings/scope`, `/settings/received`, `/settings/tags` (GET view; PUT edit_settings) `{version, value}`; PUT refused with 409 `{"error": "conditions_not_enabled"}` unless mode is `conditions`; stale → 409 `{"error": "stale_settings", "version", "value"}`; tags: a set in use cannot be removed → 409 `{"error": "tag_set_in_use", "name"}`; > 20 sets → 422; scope PUT starts an incremental sync (`runtime.sync.start`) so it re-materialises under the lock.
- `POST /config/increments`: mode `conditions` → 410 `{"error": "moved_to_views"}`; else today's write plus, when views `inc-N` exist, the same `query`/`columns` into them (no version bump race: `update_view` with the current version, retried once).
- `GET /api/admin/health` projects gain `conditionsMode` and `conditionsShadow` (`get_shadow`).

- [ ] **Step 1: Write failing tests:** access matrix (`test_others_private_view_404_even_for_admin`; `test_staff_creates_shared_cannot_edit_others_or_base`; `test_pm_edits_any_shared_and_base`; `test_unassigned_principal_read_only`); `test_views_list_mode_follows_column_not_views` (seeded views, mode legacy → `mode: "legacy"`); `test_create_view_422_messages`; `test_put_view_409_stale_with_current`; `test_duplicate_view_name_409`; `test_delete_keeps_decisions`; `test_reorder_shared_only`; `test_rows_payload_shape_and_server_timing`; `test_try_targets_no_writes_no_acc` (MemoStore-wrapped store + FakeAcc call log empty); `test_try_examples_max_10_and_why_has_no_ids`; `test_try_highlight_needs_edit_rules`; `test_schema_names_and_ids`; `test_tags_parse`; `test_settings_put_requires_conditions_mode_and_versions`; `test_tag_set_in_use_409`; `test_config_increments_410_in_conditions_and_mirrors_in_legacy`; `test_admin_health_shadow`; extend `PROTECTED`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_app.py tests/test_app_conditions.py -q` — FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(api): views, conditions try/schema and project condition settings`

### Task 14: `conditions_cli`

**Files:** Create `backend/conditions_cli.py`; Test `tests/test_conditions_cli.py`

**Interfaces — Consumes:** Tasks 5, 6, 8, 9. **Produces:**
- `migrate_legacy(store, pid, *, dry_run=False, replace=False, by="migrate-legacy") -> dict` — refuses (`ValueError("views_exist")`) if any view exists unless `replace` (then deletes `inc-1`…`inc-6` and their view decisions first); writes tag sets `[LEGACY_TAG_SET]`, scope (`legacy_scope()` as `{"rfi": cond}`), received (`legacy_received()`), views `legacy_view(n, config:increments["INC n"])`, view decisions per `review_decisions` row of increment n (tombstones too; `signature` = v2 signature iff `legacy_signature_fresh`, else None; same version/decided_at/by), visits `"INC n" → "inc-n"`. **Never changes the mode.** Returns counts `{tagSets, views, decisions, freshDecisions, staleDecisions, visits}`; `dry_run` writes nothing and returns the JSON it would write under `"plan"`.
- `received_check(store, pid, *, live_client=None, sample=300, seed=0) -> list[str]` — DB mode: every row with stored entries, `rfi_derived.received_at` vs `received_at(trimmed entries, compile_received(definition))`; with `live_client`: fetch activities (read-only) for all in-scope + `sample` random others and compare `activity.received_at(full)` with `received_at(full, ...)`; lines name RFIs by number.
- CLI: `python -m backend.conditions_cli migrate-legacy --project <id> [--dry-run] [--replace] [--out backups/conditions-<id>.json]`; `received-check --project <id> [--live] [--sample 300]` (exit 0 = 0 differences, 1 otherwise); `mode --project <id> legacy|shadow|conditions --confirm` (prints `get_shadow` first; without `--confirm` prints only). Unknown project → exit 2.

- [ ] **Step 1: Write failing tests:** `test_migrate_legacy_writes_everything_and_keeps_mode`; `test_migrate_refuses_when_views_exist_and_replace_works`; `test_migrate_dry_run_writes_nothing`; `test_migrate_fresh_vs_stale_decisions`; `test_migrate_copies_visits`; `test_received_check_db_zero_on_fixtures` and `test_received_check_reports_difference_by_number`; `test_mode_requires_confirm`; `test_cli_unknown_project_exit_2`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(conditions): migrate-legacy, received-check and mode CLI`

### Task 15: Frontend pure libraries

**Files:** Create `frontend/src/lib/conditions.js`, `lib/views.js`, `lib/conditionsSetup.js` and their `src/lib/__tests__/*.test.js`

**Interfaces — Produces** (input = Task 13 JSON):
- `conditions.js`: `GROUP_WORDS = {all: "All of", any: "Any of", none: "None of"}`; `OP_WORDS` (`in` "is any of", `has_value` "has any value", `is_empty` "is empty", `overdue` "is overdue", `within_next_days` "is within the next … days", `within_last_days` "was within the last … days", `more_than_days_ago` "is more than … days ago", `before` "is before", `after` "is after", `more_than` "more than … days", `at_most` "at most … days", `contains` "contains any of", `has_tag` per mode: `clean` "has tag {Tag} {values}", `any` "has tag {Tag} {values}, incl. misspellings", `other` "has a different {Tag} tag", `none` "has no {Tag} tag"); `emptyCondition()`; immutable edits `addLeaf(cond, path)`, `addGroup(cond, path, op)`, `removeNode(cond, path)`, `updateLeaf(cond, path, patch)`, `setGroupOp(cond, path, op)`; `operatorsFor(field, schema)`; `clientErrors(cond, schema, {requireLeaf}) -> [{path, message}]` (limits as Global Constraints); `leafText(leaf, schema) -> string` (names only; unknown/unnamed copy exact); `isOpaque` re-used from `fieldCatalog.js`.
- `views.js`: `normalizeViews(raw) -> {mode, canCreateShared, views} | null`; `isConditionsMode(listing)` (`null` → false); `groupViews(views) -> {shared, mine}` (`Shared` by position, `My views` by name); `saveAsOptions(project, listing) -> {canShared, sharedReason}` with `sharedReason = "You can save views for yourself. Sharing needs permission to edit rules."`; `readCachedViews/saveCachedViews(projectId)` (`projectKey(projectId, "views")`); `viewRowsUrl(id, q, fields)`; `createTryIt(api, {delayMs = 400}) -> {run(body, onResult), cancel()}` (debounced, aborts the previous request, ignores late replies); `tryItText(result, target) -> {headline, split?, delta?, examples}` (`"{n} RFIs match"`, `"{items} included · {review} to review"`, `"+{a} / −{r} vs saved"`).
- `conditionsSetup.js`: `tagSetErrors(draft)`, `findingsText(findings)`, `settingsErrorText(err)` (`stale_settings` → `"Someone else changed this — reload to see their version."`, `tag_set_in_use` → `"{name} is used by a view or setting and can't be removed."`, `conditions_not_enabled` → `"These settings become editable when this project switches to the new filters."`).

- [ ] **Step 1: Write failing tests:** tree edits immutable; client limits; operators per kind; `leafText` never matches the UUID regex (fixture with UUID keys, unnamed/unknown options); `groupViews`; `isConditionsMode(null) === false`; save-as reason; `createTryIt` debounce/abort with fake timers; `tryItText` strings; setup error texts.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib/__tests__/conditions.test.js src/lib/__tests__/views.test.js src/lib/__tests__/conditionsSetup.test.js` — FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** — PASS; `npm run lint`.
- [ ] **Step 5: Commit** `feat(frontend): condition, views and setup view-models`

### Task 16: Condition editor and Try-it panel

**Files:** Create `frontend/src/components/conditions/ConditionEditor.jsx`, `TryItPanel.jsx`, `ValuePicker.jsx`

**Interfaces — Consumes:** Task 15. **Produces:**
- `<ConditionEditor value schema onChange requireLeaf readOnly />` — rows "field · operator · value", group selector (All of / Any of / None of), "Add condition" / "Add group", remove; searchable pickers by name (`ValuePicker`: named options, status groups, people + "The connected ACC account", tag values); inline `clientErrors`; keyboard operable (every control labelled, Tab order follows rows, Enter adds, Delete button has `aria-label="Remove condition"`).
- `<TryItPanel api target body />` — uses `createTryIt` + `tryItText`; shows count / split / delta / ≤ 10 examples (RFI # · title · why); errors inline; never blocks typing.
- Piece 4 seam: both components take everything via props (no view/scope assumptions).

- [ ] **Step 1:** Run the `impeccable` skill on the editor + panel design. **Step 2:** Implement. **Step 3:** `npx vitest run && npm run lint && npm run build` — PASS. **Step 4:** `taste` review; fix. **Step 5: Commit** `feat(frontend): shared condition editor with Try it`

### Task 17: Main page — View picker, filters summary, Save / Save as

**Files:** Modify `frontend/src/pages/MainPage.jsx`, `components/filters/FiltersPanel.jsx`, `hooks/useView.js`; Create `components/SaveViewDialog.jsx`; Test `src/lib/__tests__/views.test.js` (any new pure helper lands in `views.js`)

**Interfaces — Consumes:** Tasks 15, 16, Task 13 JSON. **Produces:**
- MainPage reads `GET /views` (cached copy first); **only when `isConditionsMode(listing)`**: picker of views (`Shared` / `My views`), loads `viewRowsUrl(id, q, fields)` via `useView(api, {projectId, onToast, byId: true})`, search box starts empty (saved search shown in the summary), review panel when `data.hasReview`, decisions/seen by id, columns from the view's `columns` through `sourceColumns`. Otherwise (legacy/shadow, `/views` 404 or error) today's INC flow, untouched.
- FiltersPanel: prop `views` switches the Increment select to the View picker; plain-words **Filters** summary (`filterSummary`) with **Edit** (opens `ConditionEditor` + `TryItPanel` in a sheet); **Save** (view `canEdit`) and **Save as view…** (`SaveViewDialog`: name, `Only me` / `Everyone on the project` with `sharedReason` when disabled).

- [ ] **Step 1: Write failing tests** for any helper added to `views.js` (e.g. `selectedViewFromUrl`). **Step 2:** `impeccable`. **Step 3: Implement.** **Step 4:** `npx vitest run && npm run lint && npm run build` — PASS; `taste`. **Step 5: Commit** `feat(frontend): view picker, filters summary and saved views on the main page`

### Task 18: ConfigTab — Views tab

**Files:** Modify `frontend/src/components/ConfigTab.jsx`; Test pure helpers in `src/lib/__tests__/views.test.js`

**Interfaces — Consumes:** Tasks 15, 16. **Produces:** in conditions mode, ConfigTab lists the views the user may edit: name, visibility, columns (existing drag-and-drop), filter (`ConditionEditor`), saved search text, and for `canEditBase`: **Base filter** with "Include" and "Send to review" editors and a "Use a review pile" toggle; saves with `PUT /views/{id}` + `version`, on 409 adopts the returned view and shows `"Someone else changed this view — your edit was not saved."`. Legacy mode: today's per-increment tab unchanged.

- [ ] **Step 1–5** as Task 17 (helpers tested, impeccable/taste, `npx vitest run && npm run lint && npm run build`). **Commit** `feat(frontend): views tab with base filter editor`

### Task 19: Setup — Scope, Received by NYA, Tags

**Files:** Create `frontend/src/components/setup/ScopeSection.jsx`, `ReceivedSection.jsx`, `TagsSection.jsx`; Modify `src/pages/ProjectSetupPage.jsx` (drop "Scope & base filters" from `LATER`); Test `src/lib/__tests__/conditionsSetup.test.js`

**Interfaces — Consumes:** Tasks 15, 16. **Produces:** each section loads `GET /settings/...`; editable iff `can(project, "edit_settings")` **and** mode `conditions`, else read-only with `settingsErrorText({error: "conditions_not_enabled"})`; Scope + Received use `ConditionEditor` (`requireLeaf`) + `TryItPanel`; Tags: word, value range, misspellings list, live parse box (`POST /conditions/tags/parse`, debounced 400 ms) showing findings via `findingsText`; 409 handling via `settingsErrorText`.

- [ ] **Step 1–5** as Task 17. **Commit** `feat(setup): scope, received-by and tag set sections`

### Task 20: Frontend live check (user present)

- [ ] **Step 1:** Local API + frontend against `cadocmgr`, a scratch project set to `conditions` with `conditions_cli mode --confirm` (never UCSF): create/edit/delete private and shared views, base filter, Try it, setup sections, keyboard-only pass; confirm UCSF (legacy) shows today's UI unchanged.
- [ ] **Step 2:** Archive the scratch project; update `docs/TODO.md`; commit `docs(todo): condition builder UI checked`.

### Task 21: UCSF seed and proof (live; user present)

- [ ] **Step 1:** Confirm waves A–F are deployed and ≥ 1 full sync ran since (health `lastFullSuccessAt`); user takes a DB backup (`pg_dump` of `cadocmgr` → `backups/cadocmgr-pre-conditions-<date>.dump`).
- [ ] **Step 2:** `poetry run python -m backend.conditions_cli migrate-legacy --project <ucsf id> --dry-run`; show counts; then without `--dry-run`.
- [ ] **Step 3:** Run one incremental sync (rescope at its end), then `poetry run python -m backend.snapshot_cli prove --project <ucsf id> --axis conditions` → `identical`, exit 0. Otherwise stop and report (Review Focus 2/3; Open question 2).
- [ ] **Step 4:** `conditions_cli received-check --project <ucsf id>` and `--live` → 0 differences each.
- [ ] **Step 5:** `take --out backups/snapshot-post-seed.json` then `compare backups/snapshot-pre-conditions.json backups/snapshot-post-seed.json` → identical in `views` (legacy still serving).
- [ ] **Step 6:** Update `docs/TODO.md`; commit `docs(todo): UCSF conditions seeded and proven`.

### Task 22: New projects start in conditions mode (HOLD: after Tasks 17–20)

**Files:** Modify `backend/pg_store.py`, `tests/fakes.py` (`create_project`: `conditions_mode='conditions'`, one shared view "All RFIs" — empty filter, no base filter, default columns, position 1, created in the same transaction), `backend/app.py` (nothing else); Test `tests/test_store_contract.py`, `tests/test_app.py`

- [ ] **Step 1: Write failing tests:** `test_new_project_conditions_mode_and_default_view`; `test_register_existing_stays_legacy`. **Step 2:** FAIL. **Step 3:** Implement. **Step 4:** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(projects): new projects use views and conditions from the start`

### Task 23: Shadow (live; 3 days)

- [ ] **Step 1:** `conditions_cli mode --project <ucsf id> shadow --confirm`.
- [ ] **Step 2:** Each day for 3 days: read `/api/admin/health` `conditionsShadow` (checks ≥ 1, mismatches 0) and run `prove --axis conditions` once; record in `docs/TODO.md`. Any mismatch: report `last`, set back to `legacy` if needed, fix, restart the 3 days.

### Task 24: Switch UCSF (user OK)

- [ ] **Step 1:** `conditions_cli mode --project <ucsf id> conditions --confirm`; browser check INC 1–6 (picker, Accept/Reject/Undo, export, detail panel received date).
- [ ] **Step 2:** `take` → `compare` with `backups/snapshot-post-seed.json` → identical in `views` (snapshot follows the mode).
- [ ] **Step 3:** Update `CLAUDE.md` (conditions package, `conditions_cli`, modes, views routes) and `docs/TODO.md`; commit `docs: UCSF on conditions` — rollback = `mode ... legacy --confirm`.

### Task 25 (deferred — one release after Task 24 and the user's OK): phase F cleanup

**Files:** Delete `backend/classify.py` (incl. `INCREMENT_ATTR`), `backend/conditions_legacy.py`, `migrate-legacy` from `conditions_cli.py`, `tests/test_classify.py` (cases already live in `test_conditions_tags.py`), legacy branches in `views.py`/`sync.py`, `store.is_candidate`, `candidate_ids`, `open_candidates`, `legacy_in_scope`, `get_decisions`/`decide_atomic` + mirrors, `strip_increment_terms`, `fields.increment_options`, `activity.received_at` (keep `harvest_people`/`received_fallback`), `/config/increments` routes, frontend INC flow (`lib/increments.js`, legacy branches), shadow code, `AXES["conditions"]`; a later migration drops `review_decisions`, `rfi_derived.received_at` (after copying v2 into it) and `config:increments` rows.

- [ ] **Step 1:** `grep -rn "classify\|is_candidate\|increment_options\|config/increments\|INCREMENTS" backend frontend/src tests` lists only code being removed. **Step 2:** Remove; full suites PASS; `take`/`compare` identical to Task 24's snapshot. **Step 3: Commit** `refactor(conditions): remove the legacy classifier, scope and received paths`

---

## Seams left for piece 4 (highlight rules)

- `backend.conditions.compile/validate/describe`, `ConditionContext` via `conditions.project.context(store, pid, catalog=...)` — one context per request, shared with the view.
- `Compiled.matches(data)` with `receivedByNyaAt` injected by the caller (`ViewService` already computes it per row); `time_dependent` and `reads` for caching decisions.
- `POST /conditions/try` `target: "highlight"` exists (`TRY_TARGETS`), access `edit_rules`, `require_leaf=True`.
- `ConditionEditor` / `TryItPanel` are prop-driven; piece 4 adds name + color only.
- `snapshot_cli.AXES` / `NOTES` / `SECTIONS` and `ViewService(..., <new override kw last>)` follow the same pattern for `--highlight-source`.
- Migration numbering: this piece is 9; piece 4 takes 10+.

## Open questions (need the user before the marked task)

1. **(before Task 7)** Decisions for views in a new `view_decisions` table (mirrored with `review_decisions`) instead of adding `view_id`/`signature_v2` and making `increment` nullable on `review_decisions` (a primary-key rebuild on a live table during a deploy swap). OK?
2. **(before Task 21)** The engine reads the Increment dropdown through the **catalog** (field-list names were seeded as manual names, plus any import/hand names) and matches label-text values (piece 2 rule); legacy reads field-list option ids only (your piece-2 decision "field-list-only until piece 3"). If `prove` shows differences from this, accept the new behaviour (after reviewing the RFIs) or fix the catalog data first?
3. **(before Task 17)** In conditions mode the search box starts empty and the view's saved search is shown in the filters summary; a typed search narrows the saved one (AND). Today the box is pre-filled with the saved term and replaces it. OK?
4. **(before Task 22)** With Custom Search retired, a new project starts with one shared view "All RFIs" (all RFIs in scope, no review pile). And are user-created saved views (private/shared) wanted now? The spec header says "saved views stay a future option"; this plan builds them (TODO line: "editable scope, base filters, saved views").
5. **(before Task 23)** Shadow samples 1 in 5 view requests; the plan also runs `prove` once a day during the 3 days and requires ≥ 1 shadow check per day. OK, or require a minimum check count?
6. **(before Task 21)** `received-check` runs DB-only (stored entries, no ACC) **and** `--live` (read-only ACC reads for in-scope + 300 random RFIs, as the spec says). Both must be 0. OK to make DB-only the routine check afterwards?
7. **(Task 14)** `user_visits` are copied to view ids, not moved; after a rollback, "Mark all seen" done in conditions mode is lost (falls back to the older visit). Acceptable?
8. **(Task 14/24)** The mode is switched only by CLI (`conditions_cli mode --confirm`), audited; no UI. OK?
9. **(Task 13)** In conditions mode, `/config/increments` POST returns 410; edits of `inc-N` views' saved search and columns are written back to `config:increments` so a rollback keeps them (filter and base-filter edits cannot roll back). OK?
10. **(any time)** `discipline` / `category` are `complex` in the catalog, so they are not filterable yet (the spec lists them as options). Add them as options to the catalog (piece 2 follow-up) or leave for later?
11. **(Task 25)** Phase F timing: one release after Task 24, or after the v1→v2 cutover is accepted?
