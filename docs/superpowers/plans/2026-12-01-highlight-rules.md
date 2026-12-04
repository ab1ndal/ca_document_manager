# Piece 4 — Highlight Rules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Tasks in the same **wave** (see "Parallel build map") touch disjoint files and may be built by parallel subagents in separate worktrees off `v2`; merge a wave before starting the next. **Every push to `v2` deploys** — respect the HOLD markers.

**Goal:** UCSF's two hard-coded orange flags (`backend/userInput/flags.json` + `backend/flags.py`) become per-project **highlight rules** (name, color, piece-3 condition, enabled, priority) stored in Postgres, evaluated on the server, edited in the app by anyone with `edit_rules`, shown with names (never color alone) in the table and export; UCSF is proven identical before the switch, then the file and module leave the code.

**Architecture:** One additive migration (table `highlight_rules`, column `projects.highlight_source`, existing projects `legacy`, new ones `rules`) behind the `Store` protocol (Postgres + `InMemoryStore`, one contract suite). `backend/highlights.py` compiles a project's enabled rules once per request through **piece 3's condition engine** and produces the same wire shape as today (`row["flags"]`, `flagDefs`). `ViewService` picks the source per project per request (`legacy` = today's `flags.py` path, plus a shadow comparison when the project already has rules). `highlights_cli import-legacy` converts `flags.json` through the project's field catalog; `snapshot_cli prove --axis highlights` proves legacy ≡ rules from one store read before `highlight_source` flips (one column = instant rollback).

**Tech Stack:** Python 3.11, FastAPI, psycopg 3 / Postgres, pytest; React 19, Vite, Tailwind 4, shadcn/ui, AG Grid, ExcelJS, vitest.

**Spec:** `docs/superpowers/specs/2026-12-01-highlight-rules-design.md` (supersedes `2026-11-30-highlight-rules-design.md`). Contracts used: `2026-12-01-field-catalog-design.md` §Contract for later pieces (shipped: `backend/catalog.py`), `2026-12-01-condition-builder-design.md` §Condition model, §Evaluation engine, §Contract for piece 4 (being planned in parallel).

### Differences between the 2026-11-30 draft and the 2026-12-01 spec (this plan follows 2026-12-01)

| Topic | 2026-11-30 draft | 2026-12-01 spec (implemented) |
|---|---|---|
| Storage | one `app_config` document `flag_rules`, whole-list `version` | own table `highlight_rules`, one row per rule, per-rule `version` |
| Scope | single project, `require_user` | per project, `project_access("view"/"edit_rules")` |
| Conditions | own flat AND-list, `attr:<uuid>` keys, own operator table | piece 3's condition tree (`all/any/none`), bare attribute-id keys, piece 3 operators |
| Option matching | ids; converter keeps "unresolved" labels as warnings | piece 2's `matches_option`; converter **refuses** (exit 2) on any unmapped name |
| Seeding | serve `flags.json` as version 0 until first save | explicit `highlights_cli import-legacy`, shadow, `prove --axis highlights`, then switch `highlight_source` |
| Preview | own `POST /api/flags/preview` | piece 3's `POST /conditions/try` with `target: "highlight"` |
| Palette | orange, red, amber, green, blue, purple, **pink**, gray; unknown → orange | red, orange, amber, green, **teal**, blue, purple, gray; unknown → **gray**; contrast-tested |
| Display | row tint + left bar + Excel whole-row fill | **no row tint**: 4 px marker + pinned "Highlights" chip column; export "Highlights" text column, that cell filled only |
| Editor | section of `ConfigTab` | own page (Staff can edit; setup page is admin/PM) |
| Wording | "Flags" / "Flagged only" | "Highlights" / "Highlighted:" (wire names `flags`/`flagDefs` kept) |
| Limits | 30 rules, 15 conditions, 200 values, name ≤ 80 | 30 rules, piece 3's condition limits, name 1–60, unique per project |

### Deviations from the spec (forced by the code as of `v2` ba2d1a5)

- **Migration number is a placeholder (9).** `backend/db.py` ends at 8 (`_MIGRATION_FIELD_CATALOG`); piece 3 will add its own. `_MIGRATION_HIGHLIGHT_RULES` is self-contained (depends only on `projects` from migration 4), so whoever merges second renumbers it to the next free number. Never reuse a number already applied on `cadocmgr`.
- **"Only UCSF is set to `legacy`" is done without naming UCSF in code:** the migration adds the column with default `legacy` (so every *existing* row — UCSF and any test project on Azure — keeps today's behaviour), then sets the column default to `rules` for new projects. `register_existing` also creates its project as `legacy`. Other existing projects are switched with `highlights_cli set-source` (Task 11 step 6).
- **Editor URL is `?page=highlights`**, not `/projects/{id}/highlights`: the app has no router; `App.jsx` uses `?project=` + `?page=setup`. Same mechanism.
- **Palette ids/ARGB live in `backend/highlight_palette.py`** (not inside `highlights.py`), so the store (Wave A) can validate colors without importing piece 3's engine.
- **Shadow counts are per process** (in-memory, reset on restart). The API runs as one B1 instance; `/api/admin/health` also returns `highlightShadowChecked` so "zero mismatches" is never read from zero checks.
- **Snapshot gets a `highlights` section** (per view: `flagDefs` in order + per-row flag order) because the existing `views.flags` sorts keys and so cannot see the spec's "no reordered matches" anti-goal.
- **No React render-test infrastructure** (vitest, no jsdom): UI tests are on pure view-models (`lib/highlightPalette.js`, `lib/flags.js`, `lib/highlightRules.js`, `lib/exportSheets.js`), as in piece 2.


## User decisions (2026-12-01)
- Migration number is 10 (Piece 3 takes 9). Piece 3 builds the `highlight` Try-it target.
- Unmatched `flags.json` labels: list them for the user, who decides (import an ACC export or
  drop the label). Never drop silently.
- New highlight look (table marker + chips, export column) ships TOGETHER with the editor, not
  early: Tasks 2/5 display changes stay unmerged/hidden until Task 10.
- Shadow: none needed - v2 is not the main log yet; switch once `prove --axis highlights` is identical.
- Only UCSF exists; new projects start on `rules`. Cleanup (Task 12) after v1 retirement.

## Prerequisite: piece 3 interfaces this plan assumes (reconcile before Wave B)

Piece 4 owns no condition semantics. Tasks marked **[P3-A]** need piece 3 phase A (engine) merged; **[P3-D]** need piece 3 phase D (editor UI). The names below are what this plan codes against; if piece 3's plan names them differently, update the Interfaces blocks of Tasks 6–10 only (nothing in Wave A uses them).

| # | Assumed (module · name · signature) | Used by |
|---|---|---|
| I1 | `backend/conditions/engine.py`: `compile(cond: dict, ctx: ConditionContext) -> Compiled \| CompileError` (returns, never raises, for bad input) | T6 |
| I2 | `Compiled.matches(data: dict) -> bool` over a **raw stored RFI** (`StoredRfi.data`), using `CatalogField.matches_option` for options | T6, T8 |
| I3 | `CompileError` with a plain-language `str(err)` / `.message` (no ids) | T6, T7 |
| I4 | `validate(cond, ctx, *, require_leaf: bool = False) -> list[str]` (empty = valid; also rejects unknown `v`, limits, `kind` mismatch) | T7 |
| I5 | `describe(cond, ctx) -> str` (names only; "Unnamed field"/"Unnamed option"/"1 value is no longer known") | T7 |
| I6 | `backend/conditions/context.py` (or `ViewService`): `ConditionContext(catalog, tag_sets, connection_user_id, people_names, now_pt)` plus a builder `condition_context(store, project_id, catalog, now) -> ConditionContext` — one per request; the view's own ctx when piece 3 builds one in `_context()` | T6, T7 |
| I7 | `POST /api/projects/{pid}/conditions/try` accepting `target: "highlight"` with access `edit_rules`, `validate(..., require_leaf=True)`, evaluated over the view's rows (or scope), result `{count, examples[≤10], errors, durationMs}`. If piece 3 ships without the `highlight` target, Task 7 adds that branch in piece 3's handler (small, same file — coordinate) | T7, T10 |
| I8 | `GET /api/projects/{pid}/conditions/schema?kind=rfi` (fields/operators/statuses/people by name) | T10 |
| I9 | Frontend `frontend/src/components/conditions/ConditionEditor.jsx` (`{value, onChange, schema, readOnly, errors}`) and `TryItPanel.jsx` (`{api, kind, target, condition, viewId}`) | T10 |
| I10 | Status leaf `{"field": "status", "op": "in", "values": [...]}` over raw ACC codes (no aliases) and option leaf `{"field": <attr id>, "op": "in", "values": [<option id>...]}`; condition envelope `{"v": 1, "kind": "rfi", "root": {"all": [...]}}` | T3 (emits JSON only), T8 |
| I11 | `snapshot_cli.build_for_axis` stays the one dispatcher; piece 3 adds `"conditions"`, this plan adds `"highlights"` (both edit `AXES`/`build_for_axis` — expect a trivial merge) | T9 |

## Global Constraints

- **UCSF never stops working.** v1 (`main`) untouched; never push `main`. Every commit keeps the suites green: `env -u PG_TEST_DB poetry run pytest -q -p no:cacheprovider` (and `PG_TEST_DB=cadocmgr_test` when a task touches the store), `cd frontend && npx vitest run && npm run lint && npm run build`.
- **UCSF highlights identical through the switch:** same rule keys (`impacting_field`, `inc3_field_ccd`), same labels, same color, same per-row membership **and order**, same `active`. Gates: Task 0 baseline; Task 6 live `compare`; Task 11 shadow 0 + `prove --axis highlights` exit 0 before `highlight_source=rules`.
- **No project data in code.** After Task 12 no rules live in a file; nothing names UCSF in code (ids come from CLI arguments).
- **No ids in UI or export:** rule ids, field/option/person ids never shown; unknown names → piece 2/3 neutral text. Migrated-rule author shows `Set up from the previous highlight settings` (stored `by` = `import:flags.json`).
- **Rule model (exact):** `name` trimmed, 1–60 chars, no control characters (`unicodedata.category(c)[0] == "C"`), unique per project and kind by `fold_name` (case/space folded); `color` ∈ `red, orange, amber, green, teal, blue, purple, gray` (write: anything else → 422; read: unknown → render `gray`); max **30** rules per project and kind; condition with no leaves refused; `id` = `hr_` + 6 hex chars (`secrets.token_hex(3)`, retry on collision), migrated rules keep legacy keys; position 0 = highest priority.
- **Wire names stay** `row["flags"]` (rule ids, priority order) and `flagDefs` (`[{key, label, color, active}]`, enabled rules in priority order).
- **Access:** `GET /highlight-rules` → `view`; every write → `edit_rules` (403); unknown project / archived for non-admin / other project's rule id → 404. No new action in `access.py`.
- **Audit actions (exact):** `highlight_rule_created`, `highlight_rule_updated`, `highlight_rule_deleted`, `highlight_rule_reordered`, `highlight_rule_enabled`, `highlight_rule_disabled`, `highlight_rules_migrated`, `highlight_source_set`; detail `{kind, id, name, before, after}` (full rule dicts; `null` for none), written in the same transaction as the change.
- **UI copy (exact):** column/sheet header `Highlights`; filter group label `Highlighted:`; chip title/aria `Highlight: {name}`; link `Manage highlights`; 409 `"{name} changed this rule. Reload it to see their changes."`; editor read-only note `You can see these rules but not change them.`; inactive rule warning `This rule can't be checked right now: {message}`.
- **Contrast (WCAG):** chip text vs chip background ≥ 7:1; marker vs white ≥ 3:1 (1.4.11); color is never the only signal (1.4.1).
- Frontend work uses `impeccable` before and `taste` after (user rule, incl. subagents).
- Conventional-commit subjects; commit after every task. New params go last with defaults.

## Review Focus

1. **A `flags.json` label UCSF's catalog has no option for** (e.g. "Concrete" under Impact To Ongoing Work, never used on an RFI). Legacy still matches it as *label text*; rules can only reference option ids. Expected: `import-legacy` exits 2 listing it, nothing written; the fix is catalog data (import an ACC export that has it), never a relaxed converter. Pinned in Task 3 (`test_convert_unmapped_label_refuses`); see Open question 1.
2. **ACC returns a dropdown value as label text with different case/spacing** (`"  metal  deck"`). Expected: legacy and rules both match (piece 2 folding). Pinned in Task 8 equivalence fixtures.
3. **A rule's condition stops compiling after save** (catalog field gone, tag set deleted, unknown `v`). Expected: view 200, that rule `active: false`, no row gets it, other rules unaffected, editor shows the warning. Pinned in Task 6 (`test_compile_failure_inactive_view_ok`) and Task 7 (`warnings` in GET).
4. **Two people edit/reorder at once.** Expected: stale `version` → 409 with the current rule (and its author's name), nothing written; reorder with a different id set → 409 with the current list. Pinned in Tasks 1 and 6.
5. **Switch flipped while shadow had zero *checks*** (project had no rules yet, or no view opened). Expected: admin health shows `highlightShadowChecked: 0` next to mismatches 0; Task 11 requires checked > 0. Pinned in Task 6 (`test_shadow_skipped_without_rules`) and Task 11 step 4.

---

## File Structure

| File | Responsibility |
|---|---|
| `backend/db.py` (modify) | `_MIGRATION_HIGHLIGHT_RULES` (placeholder 9); `DATA_TABLES` |
| `backend/highlight_palette.py` (create) | `PALETTE` ids, names, Excel ARGB; `color_or_gray()` |
| `backend/store.py` (modify) | Protocol methods; `check_rule_name`, `check_rule_color`, `new_rule_id`, `MAX_RULES`, `HIGHLIGHT_SOURCES`; `PROJECT_DATA_TABLES` |
| `backend/errors.py` (modify) | `StaleRule`, `RulesChanged`, `RuleLimit` (reuse `DuplicateName` with `what="rule"`) |
| `backend/pg_store.py`, `tests/fakes.py` (modify) | Store implementations; `_PROJECT_KEYS` gains `highlight_source` |
| `backend/highlights_legacy.py` (create; deleted in Task 12) | `convert_legacy(rules, catalog) -> ConvertResult` (flags.json → condition JSON) |
| `backend/highlights.py` (create) | Compile + evaluate rules; `HighlightEval`; source choice; shadow counter |
| `backend/views.py` (modify) | `_context()` uses `highlights.for_view`; `highlight_source` override; drop direct `flags` use |
| `backend/app.py` (modify) | `/highlight-rules` routes; admin health shadow counts; `try` highlight target if needed |
| `backend/highlights_cli.py` (create) | `import-legacy`, `set-source` |
| `backend/snapshot_cli.py` (modify) | `highlights` section, `AXES["highlights"]`, `take --highlight-source` |
| `frontend/src/lib/highlightPalette.js` (create) | Palette (chip/marker/Excel/name) + contrast helpers |
| `frontend/src/lib/flags.js`, `lib/exportSheets.js`, `components/ExportButton.jsx` (modify) | Priority helpers; "Highlights" export column + top-rule cell fill |
| `frontend/src/components/RFITable.jsx`, `pages/MainPage.jsx` (modify) | Marker + chip column, no tint; "Highlighted:" chips; "Manage highlights" link |
| `frontend/src/lib/highlightRules.js` (create) | Pure editor view-model (rows, author text, errors, validation) |
| `frontend/src/pages/HighlightsPage.jsx`, `components/highlights/RuleList.jsx`, `RuleEditor.jsx` (create); `App.jsx`, `pages/ProjectSetupPage.jsx` (modify) | Editor page and its entry points |

## Parallel build map

| Wave | Tasks (parallel within a wave) | Needs merged | Deploy |
|---|---|---|---|
| 0 | Task 0 (live baseline; main session, user present) | — | — |
| A | **1** migration + store · **2** frontend palette + export · **3** legacy converter (pure) · **4** highlight-rules view-model (pure JS) | — | safe (1: additive migration, every existing project `legacy`; 2: export header text changes "Flags" → "Highlights" — tell the user) |
| A2 | **5** table/chips display change | 2 | safe, user-visible (no row tint) — user OK first |
| B **[P3-A]** | **6** `highlights.py` + `ViewService` | 1, 3, piece 3 phase A | **live gate** (Task 6 step 6) before push |
| C | **7** API routes · **8** `highlights_cli` + equivalence · **9** snapshot axis | 7: 6 · 8: 3, 6 · 9: 6 | safe (no frontend uses the API yet) |
| D **[P3-D]** | **10** editor page | 4, 5, 7, piece 3 phase D | **HOLD**: build on a branch; merge to `v2` only after Task 11 step 5 |
| E | **11** UCSF import → shadow → prove → switch (live; user present) → merge Task 10 | everything except 12 | DB only |
| F | **12** delete legacy (after v2 acceptance + user OK) | 11 | after acceptance |

File-disjointness: A (db/store/pg_store/fakes/errors/highlight_palette.py · frontend `highlightPalette.js`/`flags.js`/`exportSheets.js`/`ExportButton.jsx` · `highlights_legacy.py` · `highlightRules.js`), A2 (`RFITable.jsx`/`MainPage.jsx`), B (`highlights.py`/`views.py`), C (`app.py` · `highlights_cli.py` + equivalence test · `snapshot_cli.py`), D (`HighlightsPage.jsx`, `components/highlights/*`, `App.jsx`, `ProjectSetupPage.jsx`; the "Manage highlights" link in `MainPage.jsx` lands in Task 10, after Task 5 merged).

---

### Task 0: Baseline snapshot of UCSF (gate, no code)

- [ ] **Step 1:** `poetry run python -m backend.snapshot_cli take --project <ucsf id> --out backups/snapshot-pre-highlights.json` on `v2` HEAD before any Wave B merge; report per-view counts and the per-row `flags` totals to the user.

### Task 1: Migration, palette ids, store methods

**Files:** Modify `backend/db.py`, `backend/store.py`, `backend/errors.py`, `backend/pg_store.py`, `tests/fakes.py`; Create `backend/highlight_palette.py`; Test `tests/test_store_contract.py`, `tests/test_highlight_palette.py`

**Interfaces — Produces:**
- `db._MIGRATION_HIGHLIGHT_RULES`: `ALTER TABLE projects ADD COLUMN highlight_source text NOT NULL DEFAULT 'legacy' CHECK (highlight_source IN ('legacy','rules')); ALTER TABLE projects ALTER COLUMN highlight_source SET DEFAULT 'rules';` then the spec's `CREATE TABLE highlight_rules` (add `REFERENCES projects(id)` on `project_id`, `CHECK (item_kind IN ('rfi'))`) and `CREATE UNIQUE INDEX highlight_rules_name ON highlight_rules (project_id, item_kind, lower(name))`. `MIGRATIONS` gains `(9, _MIGRATION_HIGHLIGHT_RULES)` (renumber at merge); `DATA_TABLES` gains `highlight_rules` (before `projects`).
- `backend/highlight_palette.py`: `PALETTE: tuple[tuple[str, str, str], ...]` = `(id, name, excel_argb)` for the 8 ids in Global Constraints order, `excel_argb` = Tailwind v4 `-100` shade as `FFRRGGBB` (same hex as `highlightPalette.js`); `PALETTE_IDS: frozenset[str]`; `color_or_gray(color) -> str`.
- `store.py`: `HIGHLIGHT_SOURCES = ("legacy", "rules")`; `MAX_RULES = 30`; `check_rule_name(name) -> str` (ValueError `invalid_name`); `check_rule_color(color) -> str` (ValueError `invalid_color`); `new_rule_id() -> str`; `PROJECT_DATA_TABLES` gains `highlight_rules`; `_PROJECT_KEYS` / project dicts gain `highlight_source`.
- `errors.py`: `StaleRule(current: dict | None)` (409; `None` = deleted meanwhile); `RulesChanged(current: list[dict])` (409 reorder); `RuleLimit(limit: int)` (422).
- Rule dict (store ↔ API): `{id, kind, name, color, condition, position, enabled, version, created_at, created_by, updated_at, updated_by}`.
- Protocol (both stores; `kind` must be `"rfi"`, else ValueError via `check_item_kind`; unknown project → KeyError):
  - `list_highlight_rules(pid, kind) -> list[dict]` — by `position`.
  - `create_highlight_rule(pid, kind, *, name, color, condition, enabled=True, by, rule_id=None) -> dict` — appended at the bottom (`position = max+1`), `version 1`; 31st → `RuleLimit`; folded duplicate → `DuplicateName(name, "rule")`; audit `highlight_rule_created` (`before: null`).
  - `update_highlight_rule(pid, kind, rule_id, *, expected_version, by, name=UNSET, color=UNSET, condition=UNSET, enabled=UNSET) -> dict` — row lock; version ≠ expected → `StaleRule(current)`; unknown → KeyError; `version+1`; audit: only `enabled` changed → `highlight_rule_enabled`/`_disabled`, else `highlight_rule_updated`.
  - `delete_highlight_rule(pid, kind, rule_id, *, expected_version, by) -> None` — hard delete, positions compacted; `StaleRule`/KeyError as above; audit `highlight_rule_deleted` (`after: null`).
  - `reorder_highlight_rules(pid, kind, ids: list[str], *, by) -> list[dict]` — set ≠ stored set (or duplicates) → `RulesChanged(current)`; positions = list index; versions unchanged; audit `highlight_rule_reordered` with `{kind, before: [ids], after: [ids]}`.
  - `replace_highlight_rules(pid, kind, rules: list[dict], *, by) -> int` — one transaction: delete all, insert given (each `{id, name, color, condition, enabled}`, positions in list order, names/colors checked, cap applied); audit `highlight_rules_migrated` `{kind, before: [rules], after: [rules]}`. Used only by Task 8.
  - `set_highlight_source(pid, source, *, by) -> dict` — ValueError unless in `HIGHLIGHT_SOURCES`; bumps `projects.updated_at`; audit `highlight_source_set {from, to}` only when changed; returns the project.
  - `create_project` → `highlight_source "rules"`; `register_existing` → `"legacy"`; `unregister_existing` also deletes the project's `highlight_rules`; `set_platform_project` leaves rules untouched (user data; unknown references evaluate as "no RFI has it").

- [ ] **Step 1: Write failing tests** (contract suite, both stores): `test_highlight_rules_empty`; `test_create_appends_and_audits`; `test_create_duplicate_name_folded` (`"  impacting  WORK in field"` vs existing → `DuplicateName`, `what == "rule"`); `test_create_31st_rule_limit`; `test_create_invalid_name_color` (`""`, 61 chars, `"a\x07b"`, color `"pink"`); `test_update_version_conflict_returns_current_writes_nothing`; `test_update_enabled_only_audits_enabled_disabled`; `test_update_unknown_keyerror`; `test_delete_compacts_positions_and_audits_before`; `test_delete_stale_version`; `test_reorder_same_set_ok_versions_unchanged`; `test_reorder_different_set_rules_changed`; `test_replace_rules_one_audit_keeps_ids`; `test_rules_project_isolation`; `test_rules_bad_item_kind`; `test_new_project_source_rules_existing_legacy` (`create_project` → `rules`; `register_existing` → `legacy`); `test_set_highlight_source_audit_once`; `test_unregister_existing_deletes_rules`; update `test_register_existing_changes_no_data_rows` table set. In `tests/test_highlight_palette.py`: ids/order exact, `color_or_gray("pink") == "gray"`, every ARGB matches `^FF[0-9A-F]{6}$`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py tests/test_highlight_palette.py -q` — FAIL.
- [ ] **Step 3: Implement** (Postgres: `SELECT ... FOR UPDATE` on the rule row; cap/position under `SELECT ... FROM projects WHERE id=%s FOR UPDATE`; map `UniqueViolation` on `highlight_rules_name` to `DuplicateName`).
- [ ] **Step 4: Run** `poetry run pytest -q` and `PG_TEST_DB=cadocmgr_test poetry run pytest tests/test_store_contract.py -q` — PASS.
- [ ] **Step 5: Commit** `feat(highlights): migration and highlight rule store methods`

### Task 2: Frontend palette, priority helpers, export column

**Files:** Create `frontend/src/lib/highlightPalette.js`, `src/lib/__tests__/highlightPalette.test.js`; Modify `src/lib/flags.js`, `src/lib/__tests__/flags.test.js`, `src/lib/exportSheets.js`, `src/lib/__tests__/exportSheets.test.js`, `src/components/ExportButton.jsx`

**Interfaces — Produces:**
- `highlightPalette.js`: `PALETTE: [{id, name, chip: {bg, text, border}, marker, excel}]` (hex; Tailwind v4 `-100` bg / `-900` text / `-400` border; `marker` = the lightest shade reaching ≥ 3:1 on white, e.g. amber `-700`; `excel` = `FF` + bg hex); `paletteEntry(id) -> entry` (unknown → gray); `contrastRatio(hexA, hexB) -> number` (WCAG relative luminance).
- `flags.js` adds: `rowFlagDefs(row, defs) -> defs[]` (priority = `defs` order, active only); `topFlagDef(row, defs) -> def | null`. Existing exports unchanged.
- `exportSheets.js`: column `{key: "__flags", header: "Highlights", type: "string", fillKey: "__flagFill"}`; row `__flagFill` = `paletteEntry(top.color).excel` or `null`. `ExportButton.jsx` fills only that cell (`{type: "pattern", pattern: "solid", fgColor: {argb}}`) when the column has `fillKey` and the row value is set.

- [ ] **Step 1: Write failing tests:** `test palette ids and names` (exact 8, names "Red"…"Gray"); `every chip text ≥ 7:1 on its bg`; `every marker ≥ 3:1 on #ffffff`; `unknown color → gray`; `rowFlagDefs keeps def order, skips inactive and unknown keys`; `topFlagDef is the first def the row carries`; export: header `Highlights`, cell text `"A, B"` in def order, `__flagFill` = top rule's excel ARGB, `null` for unhighlighted rows, no rule key appears in any cell (`/hr_|impacting_field/` absent).
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib/__tests__/highlightPalette.test.js src/lib/__tests__/flags.test.js src/lib/__tests__/exportSheets.test.js` — FAIL.
- [ ] **Step 3: Implement** (impeccable before, taste after).
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` — PASS.
- [ ] **Step 5: Commit** `feat(highlights): palette, priority helpers and Highlights export column`

### Task 3: Legacy converter (pure)

**Files:** Create `backend/highlights_legacy.py`; Test `tests/test_highlights_legacy.py`

**Interfaces — Consumes:** `backend.flags.load_rules`, `flags._STATUS_ALIASES`, `flags._find_attr` (attribute-name match incl. "NN - " prefix and the exact-name tie-break), `backend.catalog.Catalog` (`attribute_names()`, `field(key).options`), `store.fold_name`. **Produces** (condition JSON per I10; no engine import):
- `@dataclass(frozen=True) class ConvertResult: rules: list[dict]; missing: list[str]` — each rule `{id: <legacy key>, name: <legacy label>, color: <legacy color>, enabled: True, condition}`; `missing` = `"<attribute name>"` or `"<attribute name>: <label>"` (names only).
- `convert_legacy(rules: list[dict], catalog: Catalog) -> ConvertResult` — per rule: `status` list expanded via `_STATUS_ALIASES` into one leaf `{"field": "status", "op": "in", "values": [...]}` in the expanded order (omitted when the rule has no status); per attribute (file order) one leaf `{"field": <attr id>, "op": "in", "values": [every option id whose display name folds equal to a listed label, catalog option order]}`; envelope `{"v": 1, "kind": "rfi", "root": {"all": leaves}}`. Any unresolved attribute or label goes to `missing`; callers write nothing when `missing` is non-empty.

- [ ] **Step 1: Write failing tests** (fixture catalog via `catalog.build_catalog` with UCSF-shaped rows: Impact To Ongoing Work with all 8 labels, CCD Status, Increment): `test_convert_real_flags_json` (exact expected JSON for both rules: `impacting_field` status `["open","openRev1","openRev2"]` + 8 Impact ids incl. Concrete; `inc3_field_ccd` status `["open","openRev1","openRev2","answered","answeredManager","answeredRev1","answeredRev2"]` + CCD (5) + Increment INC 3 + Impact (7, no Concrete)); `test_convert_attribute_prefix_and_case` ("14 - Impact To Ongoing Work" matches catalog "Impact to ongoing work"); `test_convert_label_folded_and_duplicate_names_all_ids`; `test_convert_unmapped_label_refuses` (catalog lacks "Concrete" → `missing == ["14 - Impact To Ongoing Work: Concrete"]`); `test_convert_unknown_attribute_missing`; `test_convert_output_has_no_labels_in_values` (every `values` entry is an option id from the catalog).
- [ ] **Step 2: Run** `poetry run pytest tests/test_highlights_legacy.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(highlights): convert flags.json rules to conditions via the catalog`

### Task 4: Editor view-model (pure JS)

**Files:** Create `frontend/src/lib/highlightRules.js`, `src/lib/__tests__/highlightRules.test.js`

**Interfaces — Consumes:** only the `GET /highlight-rules` JSON contract (Task 7; mocked here) — no import of Task 2's palette (same wave); color names come from the payload's `palette`, swatch hex is the component's job (Task 10, `paletteEntry`). **Produces:**
- `ruleRows(payload) -> [{id, name, color, colorName, enabled, summary, changedText, warnings: [string], canEdit}]` — `colorName` from `payload.palette` (unknown → `Gray`); `changedText` = `Last changed by {updatedBy}, {Mon D h:mm AM}` (PT via `lib/dates.js`); `warnings` mapped to the exact inactive copy.
- `validateDraft(draft, rules) -> {name?: string, color?: string}` — mirrors the server (1–60 chars, folded duplicate among *other* rules → `Another rule is already called "{name}"`, palette id required).
- `conflictText(body) -> string` — 409 → exact copy with `body.rule.updatedBy`; reorder 409 → `The list changed — reloaded.`
- `errorText(err) -> string` — 422 `invalid_rule` → its `messages` joined; `rule_limit` → `A project can have up to 30 highlight rules.`; others via `lib/setup.js` wording.
- `moveRule(ids, from, to) -> ids` (pure reorder).

- [ ] **Step 1: Write failing tests:** row text and color names; `changedText` for the migration author string; `validateDraft` (empty, 61 chars, duplicate folded, same rule's own name allowed); both conflict texts; `test_no_id_in_any_view_model_string` (fixture with `hr_4f2a9c`, UUID field keys → no string matches `/hr_[0-9a-f]{6}|[0-9a-f]{8}-[0-9a-f]{4}-/`); `moveRule`.
- [ ] **Step 2: Run** `npx vitest run src/lib/__tests__/highlightRules.test.js` — FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** `npx vitest run && npm run lint` — PASS.
- [ ] **Step 5: Commit** `feat(highlights): editor view-model`

### Task 5: Table and filter-chip display (no row tint)

**Files:** Modify `frontend/src/components/RFITable.jsx`, `frontend/src/pages/MainPage.jsx`

**Interfaces — Consumes:** Task 2 (`paletteEntry`, `rowFlagDefs`, `topFlagDef`).
- RFITable: drop `FLAG_TINT` from `getRowStyle` and `FLAG_LEGEND` (status tints/legend stay unless the status-badge critique fix has landed — then remove with it); first pinned column `cellStyle` = `{borderLeft: "4px solid " + paletteEntry(top.color).marker}` when a top def exists; column `colId "__flags"`, `headerName "Highlights"`, pinned left right after the "New?" column, chips = color dot + name per `rowFlagDefs` with `title`/`aria-label` `Highlight: {name}`, wrapping, empty for no highlight.
- MainPage: group label `Highlighted:` (`aria-label` same), one chip per active def in its chip colors with count; on = marker-colored fill, white text, `aria-pressed`; empty message `No highlighted RFIs in this view.`.

- [ ] **Step 1: Write failing test** (pure): add to `flags.test.js` a case that the chip model `rowFlagDefs` + `paletteEntry` gives name + color name for every chip (no render infra; component wiring checked by lint/build and the browser).
- [ ] **Step 2: Implement** (impeccable before, taste after).
- [ ] **Step 3: Run** `npx vitest run && npm run lint && npm run build` — PASS; `npm run dev` and look at INC 3 with UCSF data (orange chips, marker, no tint).
- [ ] **Step 4: Commit** `feat(table): highlight marker and named chips instead of row tint` — **before pushing: user OK on the visual change.**

### Task 6: `backend/highlights.py` and the view source switch **[P3-A]**

**Files:** Create `backend/highlights.py`; Modify `backend/views.py`; Test `tests/test_highlights.py`, `tests/test_views.py`

**Interfaces — Consumes:** Task 1 store methods and `color_or_gray`; I1–I3, I6; `backend.flags` (legacy path). **Produces:**
- `@dataclass(frozen=True) class CompiledRule: key: str; label: str; color: str; active: bool; error: str | None; compiled: Any` with `definition() -> {key, label, color, active}`.
- `compile_rules(rules: list[dict], cond_ctx) -> list[CompiledRule]` — enabled rules only, priority order; `CompileError` or any exception → `active False`, `error` = plain message, one `logger.warning` per rule per request. Never raises.
- `row_highlights(data: dict, compiled: list[CompiledRule]) -> list[str]` — keys of active rules whose `compiled.matches(data)` is true, priority order; an exception in `matches` counts as no match (logged once per rule per request).
- `@dataclass class HighlightEval: defs: list[dict]; row: Callable[[dict], list[str]]; legacy_inactive: bool` (`legacy_inactive` true only on the legacy path when any legacy flag is inactive — drives the admin-only `WARN_FLAGS_INACTIVE`, which the rules path never emits).
- `for_view(store, project_id, catalog, cond_ctx_factory: Callable[[], Any], source: str) -> HighlightEval` — `"rules"`: `compile_rules(store.list_highlight_rules(pid, "rfi"), cond_ctx_factory())`. `"legacy"`: today's `flags.resolve(flags.load_rules(), catalog.attribute_names(), catalog.option_labels())` + `flags.row_flags`; **shadow**: if the project has ≥ 1 enabled rule, `row` also evaluates the rules and calls `SHADOW.record(pid, rfi_number, legacy_keys, rule_keys)` (counts a check, and a mismatch when the two lists differ in content or order; logs `highlight shadow mismatch <pid> RFI <number>: <legacy> -> <rules>`). Returns legacy results only.
- `class ShadowCounter` (thread-safe): `record(...)`, `counts() -> dict[pid, {"checked": int, "mismatches": int}]`; module-level `SHADOW`.
- `ViewService(store, project_id, now=None, *, catalog_source=None, highlight_source: str | None = None)`; `_highlight_source() -> str` = override, else `store.get_project(pid)["highlight_source"]` read per request (switching needs no rebuild); `_context()["highlights"] = highlights.for_view(...)` (drop key `"flags"`); `_row` sets `row["flags"] = ctx["highlights"].row(rfi.data)`; `get_view` returns `flagDefs = ctx["highlights"].defs` and emits `WARN_FLAGS_INACTIVE` only for admins when `legacy_inactive`.

- [ ] **Step 1: Write failing tests** (`tests/test_highlights.py`, `InMemoryStore`, rules with piece 3 JSON): `test_rules_priority_order_in_row_flags`; `test_disabled_rule_skipped_not_in_defs`; `test_compile_failure_inactive_view_ok` (unknown `v` → def `active False`, no row has it, view 200, other rule still matches); `test_matches_exception_is_no_match`; `test_rule_on_unnamed_option_still_matches`; `test_option_label_text_folded_matches`; `test_rfi_in_two_views_same_highlights` (an "INC 2/3" RFI: INC 2 and INC 3 rows carry identical `flags`); `test_unknown_color_defs_gray`; `test_legacy_source_unchanged` (existing `test_flags.py`/`test_views.py` stay green on the legacy path); `test_shadow_counts_mismatch_and_order`; `test_shadow_skipped_without_rules` (no rules → `checked == 0`, no rule evaluation); `test_rules_source_no_inactive_warning`; `test_new_project_without_rules_has_no_flags` (`flagDefs == []`); in `test_views.py`: `test_highlight_source_override_not_persisted`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_highlights.py tests/test_views.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(highlights): evaluate per-project rules with a legacy source switch`
- [ ] **Step 6: Live gate (before pushing to `v2`):** locally on this branch `poetry run python -m backend.snapshot_cli take --project <ucsf id> --out backups/snapshot-after-highlights-eval.json`; `compare backups/snapshot-pre-highlights.json backups/snapshot-after-highlights-eval.json` → `identical`. Any difference: stop and report. (Task 9 is not merged yet, so both snapshots have the same sections.)

### Task 7: Highlight rules API **[P3-A]**

**Files:** Modify `backend/app.py`; Test `tests/test_app.py`

**Interfaces — Consumes:** Task 1, Task 6 (`compile_rules`), I4–I7, `color_or_gray`, `PALETTE`. **Produces** (all under `/api/projects/{pid}`, `kind` query/body defaults `rfi`, other → 400):
- `GET /highlight-rules?kind=rfi` (`view`) → `{rules: [{id, name, color, enabled, position, version, condition, summary, warnings, createdBy, createdAt, updatedBy, updatedAt}], palette: [{id, name}], canEdit}`; `summary = describe(cond, ctx)`; `warnings` = `[str(CompileError)]` for enabled-or-not rules that fail to compile, else `[]`; `createdBy/updatedBy` = member display name for the stored upn, else the upn; `import:flags.json` → `Set up from the previous highlight settings`; `color` returned as stored (frontend renders unknown as gray).
- `POST /highlight-rules` (`edit_rules`) `{kind, name, color, condition, enabled}` → 201 rule JSON. `PUT /highlight-rules/order` (`edit_rules`, **declared before** `PUT /highlight-rules/{id}`) `{kind, ids}` → `{rules}`; `RulesChanged` → 409 `{error: "rules_changed", rules}`. `PUT /highlight-rules/{id}` (`edit_rules`) `{version, name, color, condition, enabled}` → rule; `StaleRule` → 409 `{error: "stale_rule", rule: <current or null>}`. `DELETE /highlight-rules/{id}?version=` (`edit_rules`) → 204; stale → 409 as PUT. Unknown id (incl. another project's) → 404.
- Write validation (before the store): `check_rule_name`/`check_rule_color` ValueError, condition `kind` ≠ rule kind, `validate(cond, ctx, require_leaf=True)` messages, `DuplicateName` → all 422 `{error: "invalid_rule", messages: [..]}` (duplicate → `Another rule is already called "{name}"`); `RuleLimit` → 422 `{error: "rule_limit", limit: 30}`.
- `/api/admin/health`: each project gains `highlightSource`, `highlightShadowChecked`, `highlightShadowMismatches` (from `highlights.SHADOW.counts()`). `/api/health` unchanged (aggregate only).
- I7: if piece 3's `/conditions/try` does not yet handle `target: "highlight"`, add that branch there (access `edit_rules`, `require_leaf=True`); otherwise only add the access-matrix tests below.
- All new routes added to `PROTECTED`.

- [ ] **Step 1: Write failing tests:** `test_highlight_rules_get_staff_and_unassigned_principal_200`; `test_highlight_rules_write_unassigned_principal_403`; `test_staff_can_create_update_reorder_delete`; `test_create_returns_201_at_bottom`; `test_update_stale_409_with_current_rule_and_author_name`; `test_delete_stale_409`; `test_reorder_changed_set_409`; `test_reorder_route_not_shadowed_by_id_route`; `test_invalid_condition_422_messages` (no leaves; `v: 9`); `test_duplicate_name_422`; `test_31st_rule_422`; `test_other_project_rule_id_404`; `test_audit_row_per_write`; `test_get_has_no_raw_ids_except_rule_and_condition` (walk `summary`, `warnings`, `createdBy`, `updatedBy`, `palette` strings: no UUID / upn-free for named members); `test_admin_health_shadow_counts`; `test_try_highlight_requires_edit_rules`; extend `PROTECTED`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_app.py -q` — FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(api): per-project highlight rule routes`

### Task 8: `highlights_cli` and the equivalence test **[P3-A]**

**Files:** Create `backend/highlights_cli.py`; Test `tests/test_highlights_cli.py`, `tests/test_highlights_equivalence.py`

**Interfaces — Consumes:** Task 3 `convert_legacy`, Task 1 `replace_highlight_rules`/`set_highlight_source`, Task 6 `compile_rules`/`row_highlights`, `catalog.load_catalog(source="catalog")`. **Produces:**
- `import_legacy(store, pid, *, dry_run=False, replace=False, by="import:flags.json") -> dict` → `{"rules": [{name, leaves}], "missing": [...], "written": bool}`; existing rules and not `replace` → ValueError `rules_exist`; `missing` non-empty → nothing written.
- CLI: `python -m backend.highlights_cli import-legacy --project <id> [--dry-run] [--replace]` (prints the condition JSON per rule; exit 2 when missing — lists every missing name — or rules exist without `--replace`, or unknown project); `python -m backend.highlights_cli set-source --project <id> legacy|rules [--by <upn>]` (exit 2 unknown project).

- [ ] **Step 1: Write failing tests:** `test_import_writes_two_rules_with_legacy_keys_orange_in_file_order`; `test_import_dry_run_writes_nothing`; `test_import_missing_exit_2_nothing_written`; `test_import_refuses_rerun_without_replace`; `test_import_replace_one_migrated_audit`; `test_set_source_cli`. Equivalence (`tests/test_highlights_equivalence.py`, no DB): for a fixture set — `fx.real_rfis()` plus crafted RFIs: label-text Impact values (`"  metal  deck"`), `openRev1`/`openRev2`/`answeredManager`/`answeredRev2`, closed, Concrete with Increment INC 3 + CCD Required (in `impacting_field` only), Increment INC 3 as label text, missing attributes — `flags.row_flags(data, legacy)` == `row_highlights(data, compile_rules(converted, ctx))` for every RFI, rule by rule **and in order**.
- [ ] **Step 2: Run** `poetry run pytest tests/test_highlights_cli.py tests/test_highlights_equivalence.py -q` — FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(highlights): import-legacy and set-source CLI with equivalence test`

### Task 9: Snapshot `highlights` section and `prove --axis highlights`

**Files:** Modify `backend/snapshot_cli.py`; Test `tests/test_snapshot_cli.py`

**Interfaces — Consumes:** Task 6 (`ViewService(..., highlight_source=)`), I11. **Produces:**
- Section `highlights`: `{view: {"defs": [[key, label, color, active], ...] (response order), "rows": {rfi id: [flag keys in row order]} (rows with ≥ 1 key)}}`; differ `diff_highlights` naming rules by label and RFIs by number; added to `SECTIONS`.
- `AXES["highlights"] = ("legacy", "rules")`; `build_for_axis` dispatches by axis (`catalog` → `catalog_source=`, `highlights` → `highlight_source=`, keeping the base build's other overrides); `take --highlight-source legacy|rules` (in-process only).

- [ ] **Step 1: Write failing tests:** `test_highlights_section_keeps_order`; `test_prove_highlights_identical_after_import` (fixture store with the UCSF-shaped catalog, `import_legacy`, `prove(store, pid, "highlights")` → no lines); `test_prove_highlights_detects_order_change` (swap rule positions → a line naming both labels); `test_prove_highlights_detects_extra_match`; `test_take_highlight_source_not_persisted` (project row unchanged); `test_compare_old_snapshot_reports_section_only_in_second` (documented behaviour).
- [ ] **Step 2: Run** `poetry run pytest tests/test_snapshot_cli.py -q` — FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(snapshot): highlights section and prove --axis highlights`

### Task 10: Highlights editor page **[P3-D]** — HOLD

**Files:** Create `frontend/src/pages/HighlightsPage.jsx`, `src/components/highlights/RuleList.jsx`, `src/components/highlights/RuleEditor.jsx`; Modify `src/App.jsx` (`?page=highlights`, open for every project member — `view`), `src/pages/ProjectSetupPage.jsx` (replace the "Highlight rules" `LATER` placeholder with a link to the page), `src/pages/MainPage.jsx` (`Manage highlights` link beside the `Highlighted:` chips, always shown so a project with no rules can start one)

**Interfaces — Consumes:** Task 4 view-model, Task 7 API, Task 2 palette, I7–I9.
- List: drag handle (keyboard: move up/down buttons) · dot + name · enabled switch · summary · `changedText` · Edit · Duplicate (`"{name} (copy)"`, truncated to 60) · Delete (confirm). Drop → `PUT /highlight-rules/order`; 409 → reload + `conflictText`.
- Editor (side panel): Name · Color (radio group of 8 swatches, `aria-label` = color name) · `ConditionEditor` · `TryItPanel` (`target "highlight"`, `viewId` = the view open on MainPage, passed in the URL) · Cancel / Save (disabled while `validateDraft` or the editor reports errors); 422 messages inline; 409 keeps the draft on screen with the exact copy and a Reload button.
- Without `edit_rules` (`can(project, "edit_rules")` false): list and summaries only, the read-only note, no edit controls rendered.

- [ ] **Step 1: Write failing tests** (pure): extend `highlightRules.test.js` with the Duplicate name rule and the read-only row model (`canEdit false` → no actions).
- [ ] **Step 2: Implement** (impeccable before, taste after). **Step 3: Run** `npx vitest run && npm run lint && npm run build` — PASS; browser check against a local API with a test project (create, edit, Try it, reorder, delete, 409 from a second tab).
- [ ] **Step 4: Commit** on branch `feat/highlights-editor` — `feat(highlights): editor page`. **HOLD: do not merge into `v2` until Task 11 step 5** (otherwise UCSF users edit rules that the legacy source ignores).

### Task 11: UCSF import, shadow, proof, switch (live; user present)

- [ ] **Step 1:** User takes a DB backup (`pg_dump` of `cadocmgr` → `backups/cadocmgr-pre-highlights-<date>.dump`); confirm Tasks 1, 6–9 are deployed (`/api/health` version) and the migration applied (`schema_migrations`).
- [ ] **Step 2:** `poetry run python -m backend.highlights_cli import-legacy --project <ucsf id> --dry-run`; show the two rules (names, leaf counts) to the user. On exit 2: fix catalog data (import an ACC export / name the option in Setup → Fields), never the converter; rerun. Then without `--dry-run`.
- [ ] **Step 3:** `poetry run python -m backend.snapshot_cli prove --project <ucsf id> --axis highlights` → `identical`, exit 0. Otherwise stop and report the diff.
- [ ] **Step 4:** Shadow: users open INC 1–6 on Azure for at least one working day; `/api/admin/health` for UCSF must show `highlightShadowChecked > 0` and `highlightShadowMismatches == 0`.
- [ ] **Step 5:** `poetry run python -m backend.highlights_cli set-source --project <ucsf id> rules --by <upn>`; take `backups/snapshot-after-highlights-switch.json` and `compare` with Task 6's snapshot (taken before Task 9, so it has no `highlights` section). `compare` therefore exits **1**, and the ONLY expected output line is `highlights: only in second snapshot`; every other section must be identical (no other line at all). Any other line: roll back (`set-source ... legacy`), stop and report. Rollback = `set-source ... legacy`. Then merge `feat/highlights-editor` (Task 10) into `v2`.
- [ ] **Step 6:** For every other existing project (list via `GET /api/admin/health`), `set-source <id> rules --force` (they had no working flags and have no rules yet, so the CLI refuses without `--force`); confirm with the user first.
- [ ] **Step 7:** Update `docs/TODO.md` (Piece 4: UCSF imported, proven, switched; rollback command) and `CLAUDE.md` (`highlights_cli`, `/highlight-rules`, `highlights.py`), commit `docs: highlight rules live for UCSF`.

### Task 12 (deferred — after v2 side-by-side acceptance and the user's OK): remove the legacy path

**Files:** Delete `backend/userInput/flags.json`, `backend/flags.py`, `backend/highlights_legacy.py`, `tests/test_flags.py`, `tests/test_highlights_legacy.py`, `tests/test_highlights_equivalence.py`, `import-legacy` from `highlights_cli.py`; remove the `legacy` branch, shadow counter, `WARN_FLAGS_INACTIVE`, `legacy_inactive`, `AXES["highlights"]`, `--highlight-source`, admin-health shadow fields. Keep the `highlight_source` column (a later migration may drop it) but `for_view` ignores it.

- [ ] **Step 1:** `grep -rn "flags.json\|backend.flags\|from backend import flags\|WARN_FLAGS_INACTIVE\|highlights_legacy\|SHADOW" backend tests` lists only code being removed.
- [ ] **Step 2:** Remove; `poetry run pytest -q`, frontend suites — PASS; `take`/`compare` identical to Task 11's snapshot.
- [ ] **Step 3: Commit** `refactor(highlights): remove flags.json and the legacy flag path`

---

## Hold points (every push to `v2` deploys)

1. **Task 6** — push only after its live `compare` is identical (Step 6).
2. **Task 5** — push only after the user OKs the visual change (no row tint).
3. **Task 10** — branch only; merge after Task 11 step 5 (UCSF on `rules`).
4. **Task 11 step 5** — the switch is a DB write, only after `prove` exit 0 and shadow checked > 0 / mismatches 0.
5. **Task 12** — after v2 acceptance and the user's explicit OK.
Pushing Tasks 1–4, 7–9 is safe: additive schema, every existing project stays `legacy`, no frontend calls the new routes.

## Open questions (need the user before the marked task)

1. **(before Task 11 step 2)** If UCSF's catalog has no option named "Concrete" (or another `flags.json` label) because no RFI ever carried it, the converter refuses. Legacy still matches such a label as typed text. Acceptable fixes: import an ACC export listing it, or drop the label from the rule with your OK (a visible difference only if an RFI later gets that value as text). Which?
2. **(before Task 5 push)** The display change (no row tint; marker + chip column; "Flags" → "Highlights" in table and export) is visible to UCSF users before the editor exists. Ship it early, or hold it with Task 10?
3. **(before Task 11 step 4)** Shadow period: one working day with checks > 0 is proposed (piece 3 uses 3 days for conditions). Enough for two rules?
4. **(before Task 11 step 6)** Other existing projects on Azure get `legacy` from the migration; switching them to `rules` drops their (inactive) flags and the admin banner. OK to switch all?
5. **(Task 7)** Who adds `target: "highlight"` to `/conditions/try` — piece 3's plan or this one (I7)? Also confirm I1–I9 names with piece 3's plan and edit this plan's Interfaces blocks accordingly.
6. **Spec amendments to record:** placeholder migration number; `legacy` default for existing rows instead of naming UCSF; `?page=highlights`; palette module split; per-process shadow counts; new `highlights` snapshot section. Update the spec, or keep these notes here?
