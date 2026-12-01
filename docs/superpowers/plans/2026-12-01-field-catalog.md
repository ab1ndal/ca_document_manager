# Piece 2 — Per-project Field Catalog Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Tasks in the same **wave** (see "Parallel build map") touch disjoint files and may be built by parallel subagents in separate worktrees off `v2`; merge a wave before starting the next.

**Goal:** Every project gets its own catalog of RFI fields and dropdown options (discovered by sync, named by an ACC export import or by hand, hideable), read through one `Catalog` interface by every consumer; UCSF's hard-coded names move into UCSF catalog data, proven identical, then leave the code.

**Architecture:** Three additive tables (`catalog_fields`, `catalog_options`, `catalog_versions`) behind the `Store` protocol (Postgres + `InMemoryStore`, one contract suite). `backend/catalog.py` turns store rows + connector built-ins (`backend/acc/fields.py`) into frozen dataclasses. Every consumer (views, lookups, flags input, detail panel history, import, API, frontend) moves to that interface first while a **source switch** (`FIELD_CATALOG_SOURCE=legacy|catalog`, default `legacy`) still builds the `Catalog` from today's `fieldList.json` + `attribute_labels` (`backend/catalog_legacy.py`); so the consumer switch is proven by an unchanged `snapshot_cli` baseline, and the data switch is proven by `snapshot_cli prove --axis catalog` (legacy vs catalog in one process, one store read). Sync feeds an in-memory discovery accumulator and records it once per run, never failing the run.

**Tech Stack:** Python 3.11, FastAPI, psycopg 3 / Postgres, pytest; React 19, Vite, Tailwind 4, shadcn/ui, vitest.

**Spec:** `docs/superpowers/specs/2026-12-01-field-catalog-design.md` (parent `2026-11-30-multi-project-platform-overview.md`; seams for `2026-12-01-condition-builder-design.md` and `2026-12-01-highlight-rules-design.md`).

**Deviations from the spec (forced by the code as of `v2` 9f8253b):**
- **Migration number is 8, not 6.** `backend/db.py` already applies 6 (`rfi_derived` activity/comments) and 7 (member initials). The catalog migration is written self-contained (`_MIGRATION_FIELD_CATALOG`, no dependency on 6/7) like `_MIGRATION_MEMBER_INITIALS`, so its number can move at merge time. Pieces 3/4 take the numbers after it.
- **Branch is `v2`** (the spec header still says `feat/v2-sync`).
- **"Custom Search" is being removed in a parallel change** (only INC 1–6 remain). This plan never edits the `INCREMENTS` / `VIEWS` / `DEFAULT_INCREMENT` constants or `ViewService._resolve`; whichever branch lands second rebases. Snapshot format 2 keys views by name, so it works with or without "Custom Search". Take the Task 0 baseline **after** that change has landed (otherwise `compare` correctly reports "Custom Search: view only in first snapshot").
- **No React render-test infrastructure exists** (vitest with no jsdom / testing-library; all frontend tests are pure `src/lib/__tests__`). The spec's "FieldsSection render test asserts no UUID text" is implemented as a test of the section's pure view-model (`lib/fieldsSetup.js`), which produces every string the component renders.
- **`rfiTypeId` options** are built at `load_catalog` time from the synced `rfi_types` config (source `sync`), not copied into `catalog_options`. Built-in option hiding is not offered (the setup page shows built-ins with a Hide toggle only); `PATCH .../options/...` on a built-in field → 404.
- **Custom field `type` is always `"string"`** (cells are flattened to text server-side today; keeps the `fields` proof section identical). `value_kind` still carries the inferred kind for pieces 3/4.

## Global Constraints

- **UCSF never stops working.** v1 (`main`) untouched. Every commit keeps the full suites green: `env -u PG_TEST_DB poetry run pytest -q -p no:cacheprovider` (and with `PG_TEST_DB=cadocmgr_test` where a task touches the store), `cd frontend && npx vitest run && npm run lint && npm run build`.
- **Proof gates (live UCSF, read-only):** Task 0 baseline `take`; after Task 8 (consumers on the interface, source `legacy`) a fresh `take` must `compare` identical to the baseline; Task 15 `prove --project <ucsf id> --axis catalog` must exit 0 before Task 16 switches the default.
- **No project data in code.** After Task 17 nothing project-specific remains (`fieldList.json` gone). Until then the legacy path is the only reader of it.
- **No ids in the UI.** Unnamed or hidden fields never reach pickers, columns, exports, the detail panel's custom fields or lookups-driven headers. Unnamed option in a cell: exactly `Unlabelled option`; in editors/setup: exactly `Unnamed option`; unnamed field in editors/setup: exactly `Unnamed field`. Import summaries shown to the UI carry no attribute/option ids.
- **Names:** trimmed; 1–120 chars; no control characters (`unicodedata.category(c)[0] == "C"` rejected). Display name = first non-empty of `name_manual` > `name_import` > `name_sync`. Folding for duplicates and option-text matching: `fold(s) = " ".join(s.split()).lower()` (= `fields.norm_label`); no Unicode/dash/punctuation folding.
- **Never delete** catalog fields/options; `last_seen_at` only. `attribute_labels` stays (frozen after Task 16; dropped by a later migration after v2 acceptance — out of scope).
- **Reserved keys:** a discovered/imported custom key equal to a built-in key or to `daysOpen` / `anyText` is skipped with a log line, never stored.
- **Access:** `GET /fields` → `view`; `all=1`, `PATCH`, `POST import` → `edit_settings` (403). Unknown project / archived for non-admin → 404 (existing `project_access`). Audit actions exactly `field_updated`, `option_updated`, `fields_imported`.
- **Upload:** `.xlsx`, `.xlsm`, `.csv` only; 10 MB (10 × 1024 × 1024 bytes) cap.
- **UI copy (exact):** header `"{n} fields · {m} need names"`; badge `Needs a name`; sources `From ACC export` (import), `Named by hand` (manual), `From ACC` (sync); usage `Used on {n} RFIs, e.g. {a}, {b}`; duplicate `Another field is already called "{name}"` / `Another option is already called "{name}"`; import kept-name line `Kept your name "{name}" for column "{header}"`; import instructions `In ACC: RFIs → Export → Excel, with all columns.`
- Frontend work uses the `impeccable` skill before and `taste` after (user preference for all frontend work, incl. subagents).
- Conventional-commit subjects; commit after every task. New dataclass/constructor params go last with defaults.

## Review Focus

1. **UCSF's learned labels name an Increment option the field list lacks.** Today `increment_options()` reads `fieldList.json` only; the catalog's Increment options are field list ∪ learned. Such an option would start counting as dropdown evidence and move RFIs between buckets. Expected: the Task 8 live `compare` stays identical; if it does not, stop and ask the user (see Open questions). **Resolved (user decision, Task 8):** Increment options stay field-list-only (`fields.increment_options()`) until piece 3; pinned by `test_increment_options_stay_field_list_only`.
2. **ACC returns a dropdown value as label text with different case/spacing** ("inc  3" vs option "INC 3"). Expected: matches via `matches_option` rule 2; an *unnamed* option never matches by text; ids compare case-sensitively. Pinned in Task 5.
3. **Two admins edit the Fields page at once / name two fields alike.** Expected: stale `version` → 409 with the fresh catalog, nothing written; case/space-folded duplicate among visible fields (incl. built-ins) or among options of one field → 409 with the exact copy. Pinned in Tasks 2 and 10.
4. **Discovery breaks mid-sync or the run is fenced.** Expected: failing `record_discovered` = one warning `field list not updated`, run status `warning`, RFIs and watermark still stored; a fenced run records nothing. Pinned in Task 7.
5. **First visit with `/fields` failing and no cached catalog.** Expected: saved custom columns are skipped (never a raw key or UUID header), built-ins render with their saved labels, the table still loads. Pinned in Task 4.

---

## File Structure

| File | Responsibility |
|---|---|
| `backend/acc/fields.py` (create) | ACC connector field knowledge: `BUILTIN_RFI_FIELDS`, status options, reserved keys, per-RFI discovery, value-kind inference |
| `backend/db.py` (modify) | Migration 8 (three catalog tables); `DATA_TABLES` |
| `backend/store.py` (modify) | Protocol methods, `DiscoveredField`, `UNSET`, name/kind helpers, `PROJECT_DATA_TABLES` |
| `backend/errors.py` (modify) | `StaleCatalog`, `DuplicateName` |
| `backend/pg_store.py`, `tests/fakes.py` (modify) | Store implementations; platform-project clear includes catalog |
| `backend/catalog.py` (create) | `Catalog`/`CatalogField`/`CatalogOption`/`Resolution`, `load_catalog`, `catalog_usage`, `default_source`, `catalog_json` |
| `backend/catalog_legacy.py` (create; deleted in Task 17) | `legacy_catalog(store, pid)` from `fieldList.json` + `attribute_labels` |
| `backend/discovery.py` (create) | `Discovery` thread-safe accumulator; `rescan(store, pid)` |
| `backend/sync.py` (modify) | Feed discovery; record at end of run; full-sync rescan |
| `backend/views.py`, `backend/lookups.py` (modify) | Read the `Catalog` (source-aware) |
| `backend/import_acc_export.py` (modify) | Known names from the catalog; writes `name_import` (+ legacy table until Task 17); id-free UI summary |
| `backend/app.py` (modify) | `/fields` routes, import upload, `/rfis/attributes` alias from the catalog |
| `backend/catalog_cli.py` (create) | `seed-legacy`, `discover` |
| `backend/snapshot_cli.py` (modify) | Format 2, `values`/`fields` sections, `MemoStore`, `--catalog-source`, `prove --axis catalog` |
| `pyproject.toml` (modify) | `python-multipart` (FastAPI `UploadFile`) |
| `frontend/src/lib/fieldCatalog.js` (create; replaces `fieldTypes.js`) | Catalog cache by project+version, picker list, column resolution |
| `frontend/src/lib/fieldsSetup.js` (create) | Pure view-model for the Fields section |
| `frontend/src/lib/api.js` (modify) | `postForm` (multipart) |
| `frontend/src/pages/MainPage.jsx`, `components/ConfigTab.jsx`, `components/RFITable.jsx`, `lib/exportSheets.js` (modify) | Use the catalog |
| `frontend/src/components/setup/FieldsSection.jsx` (create), `pages/ProjectSetupPage.jsx` (modify) | Setup page "Fields" |

## Parallel build map

| Wave | Tasks (parallel within a wave) | Needs merged |
|---|---|---|
| 0 | Task 0 (live baseline; main session, user present) | the Custom Search removal |
| A | **1** built-ins · **3** snapshot format 2 · **4** frontend `fieldCatalog.js` + `api.postForm` | — |
| A2 | **2** store/migration (may run while 3 and 4 are still in flight) | 1 |
| B | **5** `catalog.py` · **7** sync discovery | 5: 1, 2 · 7: 1, 2 |
| C | **6** legacy catalog | 5 |
| D | **8** backend consumers · **9** import path · **11** `catalog_cli` · **13** frontend consumers · **14** Fields section UI | 8: 5, 6 · 9: 5 · 11: 6, 7 · 13: 4 · 14: 4 |
| E | **10** API routes · **12** snapshot proof | 10: 5, 9 · 12: 3, 6, 8, 11 |
| F | **15** UCSF seed + prove (live; user present) → **16** switch default → **17** delete legacy (after one release, user OK) | everything |

File-disjointness inside each wave: A (acc/fields.py + `DiscoveredField` in store.py · snapshot_cli · frontend lib), A2 (db/store/pg_store/fakes/errors — Task 2 needs Task 1's `BUILTIN_KEYS` and `DiscoveredField`), B (catalog.py · sync.py/discovery.py), D (views.py/lookups.py · import_acc_export.py · catalog_cli.py · MainPage/ConfigTab/RFITable/exportSheets · FieldsSection/ProjectSetupPage/fieldsSetup.js), E (app.py/pyproject · snapshot_cli.py). Tasks 13 and 14 build against the `GET /fields` JSON contract (spec §Frontend JSON) with mocked `api`; their live check waits for Task 10.

---

### Task 0: Baseline snapshot of UCSF (gate, no code)

- [ ] **Step 1:** Confirm the Custom Search removal has merged into `v2` (`git log v2 --oneline | head`); if not, wait or ask the user.
- [ ] **Step 2:** `poetry run python -m backend.snapshot_cli take --project <ucsf id> --out backups/snapshot-pre-catalog.json`; report per-view counts to the user.

### Task 1: Connector built-ins and discovery primitives

**Files:** Create `backend/acc/fields.py`; Modify `backend/store.py` (add `DiscoveredField` only); Test `tests/test_acc_fields.py`

**Interfaces — Produces:**
- `BUILTIN_RFI_FIELDS: tuple[dict, ...]` — exactly today's `fieldList.json` `groups` minus `category == "customAttributes"`, same order, each `{key, name, type, category, value_kind}` (`name` = today's `label`).
- `STATUS_OPTIONS: tuple[tuple[str, str], ...]` — `(id, name)` for `draft, submitted, open, openRev1, openRev2, answered, answeredManager, answeredRev1, answeredRev2, rejected, closed, void` with the names in `frontend/src/lib/labels.js` `STATUS` ("Open (Rev. 1)" …).
- `RESERVED_FIELD_KEYS = frozenset({"daysOpen", "anyText"})`; `BUILTIN_KEYS: frozenset[str]`; `custom_key_allowed(key: str) -> bool`.
- `builtin_value_kind(key: str, type_: str) -> str` — `string→text`, `datetime|date→date`, `userId|userList→people`, `int→number`, `locationList→location`, `array[object]|list→complex`; keys `status`, `rfiTypeId`, `priority` → `options`.
- `infer_value_kind(value) -> str` — str UUID (reuse the `_UUID` pattern) → `options`; str matching `^\d{4}-\d{2}-\d{2}([T ].*)?$` → `date`; int/float (not bool) or str matching `^-?\d+(\.\d+)?$` → `number`; else `text`.
- In `backend/store.py`: `@dataclass class DiscoveredField: kinds: set[str]; options: set[str]; name: str | None = None` with `merge(other) -> None` (union; first non-None name kept).
- `discover_rfi(rfi: dict) -> dict[str, DiscoveredField]`: one entry per `customAttributes` id with non-empty values (`fields.attr_values`), `kinds` = inferred kind per value, `options` = UUID values, `name` = `attr.get("name")` stripped or None; keys failing `custom_key_allowed` skipped with `logger.info`.

- [ ] **Step 1: Write failing tests:** `test_builtins_match_field_list_groups` (keys/order/type/category/label equal to `load_field_list()["groups"]` non-custom); `test_builtin_value_kinds` (`status`→options, `createdAt`→date, `assignedTo`→people, `locations`→location, `responses`→complex, `commentsCount`→number, `title`→text); `test_infer_value_kind` (UUID, `"2026-01-02"`, `"2026-01-02T03:04:05Z"`, `3`, `"4.5"`, `True`→text, `"INC 3"`→text); `test_discover_rfi_collects_options_and_kinds`; `test_discover_rejects_builtin_and_reserved_keys` (custom id `"status"`, `"daysOpen"` skipped); `test_discover_ignores_empty_values`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_acc_fields.py -q` — FAIL (module missing).
- [ ] **Step 3: Implement** `backend/acc/fields.py`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(catalog): ACC built-in RFI fields and discovery primitives`

### Task 2: Migration 8 and catalog store methods

**Files:** Modify `backend/db.py`, `backend/store.py`, `backend/errors.py`, `backend/pg_store.py`, `tests/fakes.py`; Test `tests/test_store_contract.py` (incl. the `register_existing` table-set assertion near line 1509)

**Interfaces — Produces:**
- `db._MIGRATION_FIELD_CATALOG` = the spec's three `CREATE TABLE`s verbatim; `MIGRATIONS` gains `(8, _MIGRATION_FIELD_CATALOG)`; `DATA_TABLES` gains `catalog_options, catalog_fields, catalog_versions`.
- `store.PROJECT_DATA_TABLES` gains the same three. `set_platform_project` with a changed platform id also deletes the project's `catalog_options`, `catalog_fields`, `catalog_versions` rows (options first).
- In `backend/store.py`: `UNSET = object()`; `check_catalog_name(name) -> str` (rules in Global Constraints, ValueError otherwise); `widen_kind(stored: str, seen: Iterable[str]) -> str` (no seen → stored; stored `unknown` and one seen kind → it; all equal to stored → stored; otherwise `text`); `fold_name(s) -> str`.
- In `backend/errors.py`: `class StaleCatalog(Exception)` (attr `version: int`, the current one); `class DuplicateName(Exception)` (attrs `name: str`, `what: "field"|"option"`).
- Protocol (both stores; `kind` must be `"rfi"`, else ValueError):
  - `get_catalog(pid, kind) -> {"version": int, "fields": [row], "options": [row]}`; version 0 when none. Field row keys: `field_key, origin, name_sync, name_import, name_manual, value_kind, hidden, first_seen_at, last_seen_at, updated_at, updated_by`; option row: `field_key, option_id, name_sync, name_import, name_manual, hidden, first_seen_at, last_seen_at, updated_at, updated_by`.
  - `record_discovered(pid, kind, discovered: dict[str, DiscoveredField], seen_at) -> int` — one transaction: insert unseen custom fields/options (`origin='custom'`, `first_seen_at=last_seen_at=seen_at`, `updated_by='sync'`), refresh `last_seen_at`, `value_kind = widen_kind(...)`, `name_sync` when given (invalid names skipped); returns rows inserted or changed (a `last_seen_at`-only refresh does not count); bumps `version` only if the count > 0.
  - `set_catalog_names(pid, kind, source: "import"|"sync"|"seed", fields: dict[str,str], options: dict[str, dict[str,str]], by) -> {"fields": n, "options": n}` — writes only `name_<source>` (`"seed"` writes `name_manual`; used only by Task 11's `seed-legacy` and removed with it in Task 17); creates missing custom field/option rows (`value_kind 'unknown'`, seen times NULL); invalid names skipped; counts changed values; one version bump if any.
  - `update_catalog_field(pid, kind, key, *, name=UNSET, hidden=UNSET, expected_version: int, by) -> int` and `update_catalog_option(pid, kind, key, option_id, *, name=UNSET, hidden=UNSET, expected_version, by) -> int` — one transaction under a per-project row lock on `catalog_versions` (create the row at 0 if absent): version ≠ `expected_version` → `StaleCatalog`; unknown custom key/option → `KeyError`; a built-in key (in `acc.fields.BUILTIN_KEYS`) accepts only `hidden` (inserts the `origin='builtin'` row on first hide; `name` → ValueError) and has no options (`update_catalog_option` → KeyError); `name=None` clears `name_manual`, a str sets it (`check_catalog_name`); duplicate (folded) vs another *visible* field's display name — built-in names included — or another option of the same field → `DuplicateName`; writes audit `field_updated` / `option_updated` with detail `{key, option?, before: {name, hidden}, after: {name, hidden}}` in the same transaction; returns the new version.

- [ ] **Step 1: Write failing contract tests** (run on `InMemoryStore` and, with `PG_TEST_DB`, Postgres): `test_catalog_empty_version_0`; `test_record_discovered_inserts_and_refreshes` (second call with same data: returns 0, version unchanged, `last_seen_at` moved); `test_record_discovered_widens_kind` (options then text → text; unknown then date → date); `test_set_catalog_names_import_never_touches_manual`; `test_set_catalog_names_seed_writes_manual`; `test_set_catalog_names_creates_unseen_rows`; `test_set_catalog_names_skips_invalid_names` (`""`, 121 chars, `"a\x07b"`); `test_update_field_name_clear_and_hide_bump_version`; `test_update_stale_version_raises_and_writes_nothing`; `test_update_duplicate_name_folded` (`"  increment "` vs visible "Increment" → DuplicateName; vs a *hidden* field's name → allowed); `test_update_duplicate_builtin_name` ("status" → DuplicateName); `test_update_option_duplicate_within_field_only`; `test_builtin_hide_only` (hide `title` ok; name `title` → ValueError; option on `status` → KeyError); `test_update_unknown_key_keyerror`; `test_catalog_audit_rows`; `test_catalog_never_deletes`; `test_catalog_project_isolation`; `test_catalog_bad_item_kind_valueerror`; `test_platform_change_clears_catalog`; update `test_register_existing_changes_no_data_rows` table set.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -q` — new tests FAIL.
- [ ] **Step 3: Implement** migration, helpers, errors, `InMemoryStore`, `PostgresStore` (version bump via `INSERT ... ON CONFLICT DO UPDATE SET version = catalog_versions.version + 1`).
- [ ] **Step 4: Run** `poetry run pytest -q` and `PG_TEST_DB=cadocmgr_test poetry run pytest tests/test_store_contract.py -q` — PASS.
- [ ] **Step 5: Commit** `feat(catalog): migration 8 and catalog store methods`

### Task 3: Snapshot format 2 (sections, format-1 compat, memo store)

**Files:** Modify `backend/snapshot_cli.py`; Test `tests/test_snapshot_cli.py`

**Interfaces — Produces:**
- `snapshot(views_service, user, project_id=None) -> {"format": 2, "views": {name: today's per-view dict}, "values": {name: {rfi id: {attr id: cell text}}}}` — `values` = every custom-attribute key of each listed row (`get_view(fields="*")`; keys = the ids in the raw RFI's `customAttributes`), all buckets.
- `SECTIONS: dict[str, Callable[[dict, dict], list[str]]]` — section name → differ; `diff(a, b)` normalizes both (`normalize(snap) -> dict`: a file without `"format"` is format 1 → `{"format": 2, "views": file}`), then runs every differ for sections present in either file (section only in one file → one line `"<section>: only in first|second snapshot"`). The `views` differ is today's `diff` body. Pieces 3/4 add sections by adding to `SECTIONS`.
- `class MemoStore` — wraps a store; any attribute call whose name starts with `get_`, `list_`, `open_`, `sync_`, `all_`, `candidate_` is memoized by `(name, args, sorted kwargs)` (returns the same object); every other method raises `RuntimeError("read-only snapshot store")`.
- `take` writes format 2; `compare` accepts format 1 or 2 on either side.

- [ ] **Step 1: Write failing tests:** update `test_snapshot_excludes_volatile_fields` to `snap["views"]` (iterate `snap["views"]`, do not assert the view-name list — the parallel change owns it); `test_snapshot_values_section_has_flattened_custom_cells` (fixture RFI with the Increment attr → `"INC 3"`, an unknown option UUID → `"Unlabelled option"`); `test_compare_reads_format1_against_format2` (format-1 file built from `snap["views"]` vs format-2 → exit 0); `test_compare_reports_values_change`; `test_compare_section_only_in_one_file`; `test_memo_store_reads_once_and_refuses_writes`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_snapshot_cli.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(snapshot): format 2 with sections, format-1 compare, memo store`

### Task 4: Frontend catalog helpers and multipart upload

**Files:** Create `frontend/src/lib/fieldCatalog.js`, `frontend/src/lib/__tests__/fieldCatalog.test.js`; Modify `frontend/src/lib/api.js`, `frontend/src/lib/__tests__/api.test.js`

**Interfaces — Produces** (`fieldCatalog.js`; input = `GET /fields` JSON per spec):
- `normalizeCatalog(raw) -> {projectId, version, fields} | null` (bad shape → null).
- `readCachedFieldCatalog(projectId)`, `saveCachedFieldCatalog(projectId, catalog)` — `localStorage` key `projectKey(projectId, "fieldCatalog")`; save keeps the newer `version` (never overwrites with a lower one). Remove the old `"fieldTypes"` key on save.
- `pickerFields(catalog) -> [{key, label, type, category, options?: [{key, label}]}]` — visible fields only (`name` non-null and not hidden), the legacy `/rfis/attributes` shape ConfigTab already renders; options named and not hidden.
- `resolveColumns(savedFields, catalog) -> fields` — keeps saved order/enabled; `type` = catalog type, else saved type, else `inferType(key)` (move `inferType` here); custom field (`origin === "custom"`): `label` = catalog name; built-in: saved label kept (catalog name if none); a saved key absent from the catalog or not visible is **dropped from the result but not from the saved config**; with `catalog === null`: keep only fields whose key is not UUID-shaped (`isOpaqueId(key)`, same regex as the backend) — never shows a raw key.
- `isOpaqueId(s) -> boolean`.
- `api.postForm(path, formData, opts)` on base and project-scoped wrappers (no `Content-Type` header; JSON response).

- [ ] **Step 1: Write failing tests:** `normalizeCatalog` bad input → null; cache round trip + "older version never overwrites newer"; `pickerFields` drops unnamed/hidden fields and unnamed/hidden options; `resolveColumns` (custom header follows catalog rename; built-in keeps saved "Due (per ACC)"; hidden custom dropped, input not mutated; type from catalog; `catalog=null` drops the UUID-keyed saved field and keeps `dueDate` with its saved label); `api.postForm` sends `FormData` body without JSON content type.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib/__tests__/fieldCatalog.test.js src/lib/__tests__/api.test.js` — FAIL.
- [ ] **Step 3: Implement.** (`fieldTypes.js` stays until Task 13 removes its last import.)
- [ ] **Step 4: Run** — PASS; `npm run lint`.
- [ ] **Step 5: Commit** `feat(frontend): field catalog helpers and multipart upload`

### Task 5: `backend/catalog.py` — the read interface

**Files:** Create `backend/catalog.py`; Test `tests/test_catalog.py`

**Interfaces — Consumes:** Task 1 (`BUILTIN_RFI_FIELDS`, `STATUS_OPTIONS`), Task 2 (`get_catalog`, `fold_name`). **Produces** (exact contract in spec §Contract for later pieces; additions marked +):
- `ItemKind`, `NameSource`, `ValueKind`, `CatalogOption`, `CatalogField` (`visible`, `option`, `option_text`, `matches_option`), `Catalog` (`field`, `visible_fields`, `attribute_names`, `option_labels`, `resolve`), `Resolution` — as in the spec. `attribute_names()` and `option_labels()` include hidden entries (named only): they are name maps, hidden is display-only.
- + `UNLABELLED_OPTION = "Unlabelled option"`.
- + `build_catalog(project_id, item_kind, rows: dict, rfi_types: dict[str, str]) -> Catalog` — pure: built-ins in `BUILTIN_RFI_FIELDS` order (`name_source "builtin"`, hidden from a stored built-in row; `status` options from `STATUS_OPTIONS` with source `builtin`; `rfiTypeId` options from `rfi_types` with source `sync`), then custom fields sorted by display name (natural: digit runs compared as ints, then folded text), unnamed last by `first_seen_at`, key; custom `type "string"`, `category "customAttributes"`; options natural-sorted, unnamed last.
- + `default_source() -> Literal["legacy", "catalog"]` — `os.environ.get("FIELD_CATALOG_SOURCE", "legacy")`; anything else → ValueError.
- `load_catalog(store, project_id, item_kind="rfi", source: str | None = None) -> Catalog` — `source or default_source()`; `"catalog"` → `build_catalog(pid, kind, store.get_catalog(pid, kind), store.get_config(pid, "rfi_types") or {})`; `"legacy"` → `backend.catalog_legacy.legacy_catalog(store, project_id)` (imported lazily; Task 6).
- `@dataclass(frozen=True) class Usage: rfis: int; examples: tuple[str, ...]; samples: tuple[str, ...]`; `catalog_usage(store, pid, kind="rfi") -> dict[str, Usage]` — keys `field key` and `f"{field key}\x00{option id}"`; one pass over `store.list_rfis`; `examples` = up to 2 `customIdentifier`s (descending); `samples` = up to 3 distinct non-UUID text values (text fields only).
- + `catalog_json(catalog, *, all_: bool = False, usage: dict | None = None) -> dict` — the spec's frontend JSON (`projectId`, `itemKind`, `version`, `fields[...]`, camelCase); `all_=False` → visible fields and named, non-hidden options only; `all_=True` → everything plus `usage` per field/option.

- [ ] **Step 1: Write failing tests:** `test_name_precedence_manual_import_sync` and `test_clear_manual_falls_back_to_import`; `test_visibility_unnamed_or_hidden`; `test_natural_option_sort` (`INC 2` < `INC 10`, unnamed last); `test_builtins_first_then_custom_by_name`; `test_rfi_type_options_from_config`; `test_status_options_named`; `test_resolve_named_unnamed_unknown`; `test_option_text_neutral` (`"Unlabelled option"`); `test_matches_option_id_exact_case_sensitive`; `test_matches_option_label_folded` (`"  inc   3 "` matches option named "INC 3"); `test_matches_option_unnamed_id_only`; `test_matches_option_hidden_still_matches`; `test_matches_option_after_rename` (old text stops, new text matches, id still matches); `test_attribute_names_include_hidden_named_only`; `test_catalog_json_visible_vs_all_has_no_unnamed_in_visible`; `test_catalog_usage_counts_examples_samples`; `test_default_source_env` (unset → legacy; `catalog`; `bogus` → ValueError).
- [ ] **Step 2: Run** `poetry run pytest tests/test_catalog.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(catalog): Catalog read interface, option matching, usage, JSON`

### Task 6: Legacy catalog source

**Files:** Create `backend/catalog_legacy.py`; Test `tests/test_catalog_legacy.py`

**Interfaces — Consumes:** Task 5 `build_catalog`. **Produces:** `legacy_rows(learned: dict) -> dict` (the `get_catalog` row shape) and `legacy_catalog(store, pid) -> Catalog` = `build_catalog(pid, "rfi", legacy_rows(store.get_attribute_labels(pid)), rfi_types)` with version `-1`. Rows: every `fieldList.json` custom field (`groups` customAttributes + `custom_groups`) → `name_manual` = its label, options → `name_manual`; learned attributes/options → `name_import`; `value_kind` `options` if the field has any option else `unknown`. Same function feeds Task 11's seed, so seed output ≡ legacy view by construction.

- [ ] **Step 1: Write failing tests:** `test_legacy_names_equal_today` — for a learned fixture, `catalog.attribute_names() == fields.attribute_labels(learned)` and `catalog.option_labels() == fields.option_labels(learned)`; `test_legacy_visible_set_equals_field_catalog` (set of `(key, name)` of visible fields == `{(g["key"], g["label"]) for g in fields.field_catalog(learned)}`); `test_legacy_increment_options_superset_of_field_list`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(catalog): legacy source from fieldList.json and learned labels`

### Task 7: Discovery during sync

**Files:** Create `backend/discovery.py`; Modify `backend/sync.py`; Test `tests/test_discovery.py`, `tests/test_sync.py`

**Interfaces — Consumes:** Task 1 `discover_rfi`, Task 2 `record_discovered`, `DiscoveredField`. **Produces:**
- `class Discovery` — `add(rfi: dict)` (thread-safe; never raises: a bad RFI is logged and skipped), `add_all(rfis)`, `result() -> dict[str, DiscoveredField]`.
- `rescan(store, pid, seen_at) -> int` — `Discovery` over `store.list_rfis(pid)`, then `record_discovered`.
- `_Run.discovery: Discovery`, fed in `page_all` (each search page), `fetch_details` (good details), `custom_attributes` (merged rows). `_run_locked`: after `lookups()` and before the final `run.guard()`: full → `rescan(...)`; incremental → `record_discovered(pid, "rfi", run.discovery.result(), run_start)`; wrapped `except Fenced: raise` / `except Exception` → `run.warn("field list not updated")`; `run.counts["fields_changed"]` = returned count. Runs also when `lookups=False` (on-open refresh) — it is DB-only and cheap.

- [ ] **Step 1: Write failing tests:** `test_discovery_merges_across_rfis_threadsafe`; `test_discovery_skips_bad_rfi`; in `test_sync.py`: `test_sync_records_new_custom_field` (new attr id appears in `get_catalog`); `test_sync_discovery_failure_is_warning` (store's `record_discovered` raises → status `warning`, warning text `field list not updated`, RFIs stored, watermark set); `test_fenced_run_records_nothing` (lock lost → no catalog rows); `test_full_sync_rescans_stored_rfis` (an RFI stored earlier but not returned in this run still refreshes `last_seen_at`).
- [ ] **Step 2: Run** `poetry run pytest tests/test_discovery.py tests/test_sync.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(sync): discover custom fields and options every run`

### Task 8: Backend consumers on the Catalog interface

**Files:** Modify `backend/views.py`, `backend/lookups.py`; Test `tests/test_views.py`, `tests/test_lookups.py`

**Interfaces — Consumes:** Task 5 `load_catalog`, Task 6. **Produces:**
- `ViewService(store, project_id, now=None, *, catalog_source: str | None = None)`; `ViewService._catalog() -> Catalog` = `load_catalog(store, pid, source=self.catalog_source)`, read once per `_context()` / `rfi_detail()`.
- `_context()`: `option_map = catalog.option_labels()`; `options` (increment) = `fields.increment_options()` unchanged (**user decision:** field-list-only until piece 3; `catalog.py` has no increment-option API); `flags = flag_rules.resolve(load_rules(), catalog.attribute_names(), option_map)`; new key `catalog`.
- `rfi_detail()`: `customFields` = visible custom fields present on the RFI, in `catalog.fields` order (legacy source: today's field-list-then-learned order, via `custom_field_order`, until Task 17), `label` = name; timeline ctx `attr_labels = catalog.attribute_names()`, `option_map = catalog.option_labels()`.
- `build_lookups(store, pid, source=None)`: `options`/`attributes` from `load_catalog(...)` (same shapes).
- `fields.increment_options`, `custom_field_order` lose their last production callers (deleted in Task 17, not now).

- [ ] **Step 1: Write failing tests:** `test_increment_options_stay_field_list_only` (both sources: a catalog-named Increment option the field list lacks, an unnamed one, and a catalog rename of a field-list option give no new evidence; replaces the original `test_increment_options_from_catalog_field_names_only` per the user decision); `test_view_catalog_source_catalog_uses_db_names` (rename via `update_catalog_field` changes the detail panel label); `test_rfi_detail_hides_hidden_custom_field`; `test_lookups_from_catalog`. Existing `test_views.py`, `test_flags.py`, `test_lookups.py` stay green unchanged (legacy default).
- [ ] **Step 2: Run** `poetry run pytest tests/test_views.py tests/test_lookups.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Live gate:** `poetry run python -m backend.snapshot_cli take --project <ucsf id> --out backups/snapshot-after-consumers.json` then `compare backups/snapshot-pre-catalog.json backups/snapshot-after-consumers.json` → `identical` (views section; the baseline is format 1). Any difference: stop, report it, ask the user (Review Focus 1).
- [ ] **Step 6: Commit** `refactor(views): read fields and options through the Catalog`

### Task 9: Import path writes the catalog

**Files:** Modify `backend/import_acc_export.py`; Test `tests/test_import_acc_export.py`

**Interfaces — Consumes:** Task 5 (`load_catalog`, `custom_key_allowed`), Task 2 (`set_catalog_names`). **Produces:**
- `learn(...)` unchanged except: `core` headers from `BUILTIN_RFI_FIELDS` names (not `load_field_list`); conflict text says `the catalog calls` instead of `the field list calls` / `field list says`.
- `import_export(path, store, project_id, dry_run=False, by="import") -> dict` — known names = `load_catalog(store, pid, source="catalog")` merged under the legacy maps while the legacy source exists (`{**legacy, **catalog}` so a catalog manual name is respected); writes `set_catalog_names(pid, "rfi", "import", attrs, options, by)` (keys failing `custom_key_allowed` dropped) **and** `merge_attribute_labels` (dual write, removed in Task 17); people unchanged.
- Return dict keeps every existing key (CLI output) and adds `"ui": {"dryRun", "rows", "joined", "unmatched", "ambiguous", "columns": [{"header", "field"}], "fieldsNamed", "optionsNamed", "peopleNamed", "kept": [{"header", "name"}], "conflicts": [str], "unusedColumns"}` — no ids anywhere in `ui`; `field` = the resulting display name; `kept` lists columns whose field has a manual name different from the header.

- [ ] **Step 1: Write failing tests:** `test_import_fills_name_import`; `test_import_never_overwrites_manual_and_reports_kept`; `test_import_creates_unseen_field`; `test_import_dry_run_writes_nothing_to_catalog`; `test_import_ui_summary_has_no_uuid` (regex over `json.dumps(summary["ui"])`); `test_import_still_writes_legacy_labels`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_import_acc_export.py -q` — FAIL.
- [ ] **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(import): ACC export names land in the project catalog`

### Task 10: Fields API

**Files:** Modify `backend/app.py`, `pyproject.toml`/`poetry.lock` (`python-multipart`); Test `tests/test_app.py`

**Interfaces — Consumes:** Tasks 2, 5, 9. **Produces:**
- `GET /api/projects/{pid}/fields?kind=rfi[&all=1]` → `catalog_json(load_catalog(store, pid, source="catalog"), all_=..., usage=catalog_usage(...) if all_)`; `all=1` requires `edit_settings` (check `ctx.access` → `Forbidden`); `kind` other than `rfi` → 400. The editor always reads the **catalog** source (it edits that data, also while views still read legacy).
- `PATCH /api/projects/{pid}/fields/{key}` and `PATCH .../fields/{key}/options/{option_id}` (`edit_settings`), body `{name?: str|null, hidden?: bool, version: int}` (missing `version` or no change key → 400) → 200 `catalog_json(..., all_=True, usage=...)`. Mapping: `StaleCatalog` → 409 `{"error": "stale_catalog", "catalog": <all=1 JSON>}`; `DuplicateName` → 409 `{"error": "duplicate_name", "what", "name"}`; `ValueError` → 400 `{"error": "invalid_name"}`; `KeyError` → 404.
- `POST /api/projects/{pid}/fields/import` (`edit_settings`, multipart `file`, form `dryRun`): extension check → 400 `{"error": "unsupported_file"}`; > 10 MB (read in chunks, stop early) → 413 `{"error": "file_too_large", "maxMb": 10}`; saved to a temp file with the original suffix, `import_export(..., dry_run, by=ctx.user.upn)`, temp removed in `finally`; unreadable file (ValueError) → 400 `{"error": "unreadable_file"}`; not dry-run → audit `fields_imported` with the counts; returns `summary["ui"]`.
- `GET /rfis/attributes` alias: `pickerFields`-equivalent legacy shape built from `load_catalog(store, pid)` (default source); DB error fallback = built-ins only (`BUILTIN_RFI_FIELDS` as `{key, label, type, category}`), never `fieldList.json`.
- All new routes added to the `PROTECTED` list.

- [ ] **Step 1: Write failing tests:** `test_fields_visible_only_for_staff`; `test_fields_all_requires_edit_settings` (Staff 403, PM 200 with `usage`); `test_fields_other_project_404`; `test_patch_field_name_and_audit`; `test_patch_stale_version_409_with_catalog`; `test_patch_duplicate_name_409`; `test_patch_invalid_name_400`; `test_patch_unknown_key_404`; `test_patch_option_on_builtin_404`; `test_patch_staff_403`; `test_import_upload_dry_run_and_apply` (CSV fixture from `tests/data`); `test_import_rejects_extension_and_size`; `test_import_audit_fields_imported`; `test_rfi_attributes_alias_shape_unchanged` (legacy default → same set of `(key, label, type, category)` as today's `field_catalog(learned)`; order may differ per decision 13); extend `PROTECTED`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_app.py -q` — FAIL.
- [ ] **Step 3: Implement** (`poetry add python-multipart`).
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(api): project field catalog routes and ACC export upload`

### Task 11: `catalog_cli` — seed and discover

**Files:** Create `backend/catalog_cli.py`; Test `tests/test_catalog_cli.py`

**Interfaces — Consumes:** Task 6 `legacy_rows`, Task 7 `rescan`, Task 2 store. **Produces:**
- `seed_legacy(store, pid, dry_run=False) -> dict` — field list custom names/options (from `legacy_rows`) → `set_catalog_names(..., source="seed", by="seed:fieldList.json")` (writes `name_manual`); learned `attribute_labels` → `name_import`; then `rescan`. Idempotent (second run: all counts 0). Returns `{"fieldsNamed", "optionsNamed", "discovered", "dryRun"}`; `dry_run` computes counts against a copy of `get_catalog` and writes nothing.
- CLI: `python -m backend.catalog_cli seed-legacy --project <id> [--dry-run] [--out backups/catalog-<id>.json]` (writes `catalog_json(..., all_=True)` after seeding; default out path `backups/catalog-seed-<id>.json`); `python -m backend.catalog_cli discover --project <id>`. Unknown project → exit 2.

- [ ] **Step 1: Write failing tests:** `test_seed_legacy_names_manual_and_import`; `test_seed_legacy_idempotent`; `test_seed_dry_run_writes_nothing`; `test_seed_then_catalog_equals_legacy` (`load_catalog(source="catalog")` vs `"legacy"`: same `attribute_names()`, `option_labels()`, visible `(key, name, type, category)` set); `test_cli_unknown_project_exit_2`; `test_cli_discover`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(catalog): seed-legacy and discover CLI`

### Task 12: Snapshot `fields` section, source override, `prove --axis catalog`

**Files:** Modify `backend/snapshot_cli.py`; Test `tests/test_snapshot_cli.py`

**Interfaces — Consumes:** Tasks 3, 5, 6, 8. **Produces:**
- `snapshot(views_service, user, project_id=None)` adds section `fields`: `{category: sorted list of [key, name, type, sorted [[option id, name], …]]}` from `views_service._catalog().visible_fields()` (order compared per category as a set, spec decision 13).
- `AXES: dict[str, tuple[str, str]] = {"catalog": ("legacy", "catalog")}`; `build_for_axis(views_service, axis, value) -> ViewService` (catalog → `ViewService(store, pid, now=..., catalog_source=value)`); pieces 3/4 add entries.
- `take ... [--catalog-source legacy|catalog]` (in-process only; never written).
- `prove --project <id> --axis catalog` — one `MemoStore` over the real store, snapshot built for each axis value, `diff`; prints `identical` → exit 0, else the diff → exit 1; read-only, no ACC.

- [ ] **Step 1: Write failing tests:** `test_fields_section_visible_only`; `test_take_catalog_source_override_not_persisted` (env unchanged, store `app_config` unchanged); `test_prove_identical_after_seed_legacy` (UCSF fixture: `fx.real_rfis()` + learned labels + `seed_legacy` → `prove` exit 0); `test_prove_detects_name_difference` (rename a catalog option → exit 1 with the `values`/`fields` lines); `test_prove_unknown_axis_exit_2`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(snapshot): fields section, catalog source override, prove --axis catalog`

### Task 13: Frontend consumers use the catalog

**Files:** Modify `frontend/src/pages/MainPage.jsx`, `components/ConfigTab.jsx`, `components/RFITable.jsx` (header only if needed), `lib/exportSheets.js` (none if columns arrive resolved); Delete `lib/fieldTypes.js` and its test (move surviving cases to `fieldCatalog.test.js`)

**Interfaces — Consumes:** Task 4. **Produces:**
- MainPage: state `fieldCatalog` from `readCachedFieldCatalog(projectId)`, refreshed from `GET /fields?kind=rfi`, saved with `saveCachedFieldCatalog`; `activeFields = resolveColumns(activeConfig.fields, fieldCatalog)` feeds RFITable and ExportButton (so table headers and Excel headers agree); passes `fieldCatalog` to ConfigTab.
- ConfigTab: picker list = `pickerFields(fieldCatalog)` (prop) — drops its own `/rfis/attributes` request; saved configs still store `{key, label, type, order, enabled}` unchanged; a saved field not in `pickerFields` stays in the saved config (not shown, not deleted).
- Do not touch the `INCREMENTS` / `DEFAULT_INCREMENT` constants (parallel change).

- [ ] **Step 1: Write failing tests** (pure, in `fieldCatalog.test.js` / `exportSheets.test.js`): `exportSheets` columns built from `resolveColumns` output carry the catalog name for a renamed custom field and skip a hidden one.
- [ ] **Step 2: Run** `npx vitest run` — FAIL. **Step 3: Implement** (impeccable before, taste after). **Step 4: Run** `npx vitest run && npm run lint && npm run build` — PASS.
- [ ] **Step 5: Commit** `feat(frontend): tables, config and export read the project field catalog`

### Task 14: Setup page "Fields" section

**Files:** Create `frontend/src/lib/fieldsSetup.js`, `src/lib/__tests__/fieldsSetup.test.js`, `src/components/setup/FieldsSection.jsx`; Modify `src/pages/ProjectSetupPage.jsx` (drop `Fields` from `LATER`, render `FieldsSection` for `can(project, "manage_members")`; editable iff `can(project, "edit_settings")`)

**Interfaces — Consumes:** Task 4, the API contract of Task 10. **Produces** (`fieldsSetup.js`, pure):
- `fieldsHeader(catalog) -> string` — `"{n} fields · {m} need names"` (n = custom fields; m = custom fields with `usage.rfis > 0` and `name === null`).
- `customRows(catalog) -> [{key, title, needsName, source, usage, samples, hidden, options: [...]}]` — unnamed first; `title` = name or `Unnamed field`; `source` ∈ `From ACC export` / `Named by hand` / `From ACC` / `""`; `usage` = `Used on {n} RFIs, e.g. {a}, {b}` (omitted when 0); options same shape with `Unnamed option`.
- `builtinRows(catalog) -> [{key, title, hidden}]`.
- `importPreview(summary) -> {line, kept: [string], conflicts: [string]}` — `line` = `names {f} fields and {o} options; {c} conflict(s)`.
- `errorText(err) -> string` — `duplicate_name` → exact duplicate copy; `stale_catalog` → `Someone else changed the fields — your edit was re-applied to the latest list.`; others via `lib/setup.js` wording.
- `FieldsSection`: loads `GET /fields?kind=rfi&all=1`; inline name edit (empty = clear manual name) and Hide toggle → `PATCH` with the held `version`; on 409 `stale_catalog` adopt `catalog` from the body and retry the same edit once; import: file pick → `postForm("/fields/import", {file, dryRun: "true"})` → preview → Apply (`dryRun: "false"`) → reload; read-only for non-`edit_settings`.

- [ ] **Step 1: Write failing tests:** header counts; unnamed-first ordering + badge; source words; usage text; `test_no_uuid_in_any_view_model_string` (walk every string produced by `fieldsHeader`/`customRows`/`builtinRows`/`importPreview` for a fixture with UUID keys/options → none matches the UUID regex); `errorText` for both 409s.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement** (impeccable before, taste after). **Step 4: Run** `npx vitest run && npm run lint && npm run build` — PASS.
- [ ] **Step 5: Commit** `feat(setup): Fields section — name, hide, import ACC export`

### Task 15: UCSF seed and proof (live; user present)

- [ ] **Step 1:** User takes a DB backup (`pg_dump` of `cadocmgr`), restarts the API so migration 8 applies.
- [ ] **Step 2:** `poetry run python -m backend.catalog_cli seed-legacy --project <ucsf id> --dry-run`; show counts to the user; then without `--dry-run` (writes `backups/catalog-seed-<id>.json`).
- [ ] **Step 3:** `poetry run python -m backend.snapshot_cli prove --project <ucsf id> --axis catalog` → must print `identical`, exit 0. Otherwise stop and report the diff.
- [ ] **Step 4:** Update `docs/TODO.md` (Piece 2: seeded, proven) and commit `docs(todo): UCSF catalog seeded and proven`.

### Task 16: Switch the default source to `catalog`

**Files:** Modify `backend/catalog.py` (`default_source` default `"catalog"`), `CLAUDE.md` (env var `FIELD_CATALOG_SOURCE`, `catalog_cli`, `/fields`), `docs/TODO.md`; Test `tests/test_catalog.py` (flip the default assertion), and pin tests that relied on the legacy default with `monkeypatch.setenv("FIELD_CATALOG_SOURCE", "legacy")` where they assert field-list names without seeding.

- [ ] **Step 1:** Flip the test, run — FAIL. **Step 2:** Implement. **Step 3:** `poetry run pytest -q` — PASS.
- [ ] **Step 4:** Restart the API; `take` → `compare` with `snapshot-after-consumers.json` → identical in `views`/`values` (format 1 vs 2 compat).
- [ ] **Step 5: Commit** `feat(catalog): views read the project catalog by default` — rollback = `FIELD_CATALOG_SOURCE=legacy`.

### Task 17 (deferred — after one release and the user's OK): delete legacy project data from code

**Files:** Delete `backend/userInput/fieldList.json` (keep the directory for `flags.json`), `backend/catalog_legacy.py`, `tests/test_catalog_legacy.py`, `seed-legacy` from `catalog_cli.py` (+ `set_catalog_names` `"seed"` source and its test); remove `load_field_list`, `attribute_labels`, `attribute_label`, `option_labels`, `field_catalog`, `custom_field_order`, `increment_options` from `backend/fields.py` and their tests; `FIELD_CATALOG_SOURCE` / `default_source` / `catalog_source` override and `AXES["catalog"]`; import dual write to `attribute_labels`; `/rfis/attributes` alias; `tests/live/test_live.py` reads `BUILTIN_RFI_FIELDS`.

- [ ] **Step 1:** `grep -rn "fieldList\|load_field_list\|attribute_labels(\|FIELD_CATALOG_SOURCE\|rfis/attributes" backend frontend/src tests` lists only the code being removed.
- [ ] **Step 2:** Remove; `poetry run pytest -q`, `npx vitest run && npm run lint && npm run build` — PASS; `take`/`compare` identical to Task 16's snapshot.
- [ ] **Step 3: Commit** `refactor(catalog): remove fieldList.json and the legacy field path`

---

## Seams left for pieces 3 and 4

- `Catalog.field(key)`, `CatalogField.matches_option`, `resolve()`, `version`, `value_kind` are the only reads the condition engine and highlight evaluation need; nothing in this plan re-implements option matching elsewhere (flags.py keeps its own until piece 4 replaces it).
- `RESERVED_FIELD_KEYS` already blocks `daysOpen`/`anyText`; `receivedByNyaAt` stays a built-in (value kind `date`) whose value piece 3 defines.
- `snapshot_cli.SECTIONS` and `snapshot_cli.AXES` are the only extension points pieces 3/4 need (`--conditions-mode` / `--highlight-source`, axes `conditions` / `highlights`).
- Migration numbering: this piece is 8; the condition-builder and highlight specs say "after piece 2's migration 6" — they take 9+.

## Open questions (need the user before the marked task)

1. **Increment options source (before Task 8's live gate).** The plan reads Increment options from the catalog field (field list ∪ learned labels). If UCSF's learned labels name an Increment option the field list lacks, INC buckets change. Accept the change if the gate shows one, or keep field-list-only Increment options until piece 3?
2. **Global vs per-project source switch (before Task 15).** `FIELD_CATALOG_SOURCE` is process-wide (spec decision 14). While it is `legacy`, any new project would see UCSF's field-list names. Plan assumes Tasks 15–16 run in one sitting so no other project is set up in between. OK?
3. **"One release" before Task 17.** v2 is not deployed yet. Delete the legacy path one release after Task 16, or after the UCSF v1→v2 cutover is accepted?
4. **New dependency `python-multipart`** for the import upload (Task 10). OK to add?
5. **Spec amendments to record:** migration 8 (not 6) and pieces 3/4 taking 9+; built-in option hiding not offered; custom `type` stays `"string"`; Fields-section "render" test done on the pure view-model (no jsdom/testing-library). Update the specs, or keep these notes in the plan only?
