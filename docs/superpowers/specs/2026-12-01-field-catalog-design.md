# Piece 2 — Per-project field catalog (design)

Date: 2026-12-01 · Branch: `feat/v2-sync` · Parent: `2026-11-30-multi-project-platform-overview.md`
After piece 1 (done). Pieces 3 and 4 consume the **Contract for later pieces** below.

## Intent

Each project gets its own list of RFI fields and dropdown options with human names. Sync finds
the ids, an ACC export import or a person names them. UCSF's hard-coded names
(`fieldList.json` `custom_groups` + its six `customAttributes` entries) and its learned
`attribute_labels` rows become UCSF catalog data, proven identical, then leave the code.

## Goals

- Per project and item kind (`rfi` now; Submittals reuse the tables). Every sync discovers
  custom fields/options without ever failing or slowing the run.
- Names from `sync`, `import`, `manual` with fixed precedence; no ids in the UI.
- Setup page "Fields": name by hand, hide, import an ACC export. One read interface for every
  consumer (table, export, config tab, lookups, flags, classifier, pieces 3–4).

## Non-goals

- Reading ACC attribute definitions (admin API, 403); offering options no RFI uses yet.
- Renaming built-ins per project; per-user field preferences.
- Replacing hard-coded ids in the classifier (`INCREMENT_ATTR`), INC 3 log (`CCD_NUMBER_ATTR`)
  and `flags.json` — pieces 3, 4 and the INC 3 export item; here they only read catalog names.

## Model

**Field** = one column-able value of an item. Two origins:

- `builtin` — defined by the connector in code (`backend/acc/fields.py`, `BUILTIN_RFI_FIELDS`;
  today's `fieldList.json` `groups` minus the custom entries): `key`, `name`, `type`, `category`,
  `value_kind`, fixed `options` where the platform defines them (status values with their display
  names; `rfiTypeId` options come from the synced `rfi_types` config, source `sync`). Not project
  data. Per project they can only be **hidden**. `receivedByNyaAt` stays a derived built-in;
  piece 3 owns its definition.
- `custom` — a platform custom attribute. `key` = the platform's attribute id verbatim (ACC
  UUID), which is also today's row/column key and the key saved in increment configs, so nothing
  saved changes. A discovered custom key equal to a built-in key or to one of piece 3's engine
  pseudo-field keys (`daysOpen`, `anyText`; not catalog fields) is rejected (logged, skipped);
  a future connector whose ids could collide must namespace them.

**Option** = one value id of a dropdown field: `(field key, option id)`; ACC option ids are UUIDs.

**Names.** Each field and option stores `name_sync`, `name_import`, `name_manual` separately.
Display name = first non-empty of **manual > import > sync**. No name → *unnamed*.

**Visibility.** A field is *visible* iff it has a display name and is not `hidden`. Only visible
fields reach pickers, table columns and exports. Unnamed/hidden fields appear only on the setup
page. An unnamed option in a cell reads "Unlabelled option" (today's text, kept for identical
output); in editors "Unnamed option". Free-text values are shown as they are.

**value_kind** (what conditions can do): built-ins from their type — `string`→`text`,
`datetime`/`date`→`date`, `userId`/`userList`→`people`, `int`→`number`, `locationList`→`location`,
`array[object]`/`list`→`complex` (not filterable); `status`, `rfiTypeId`, `priority` →
`options`. Custom, inferred from stored values: all UUIDs → `options`; all ISO dates → `date`;
all numbers → `number`; else `text`; no value seen → `unknown` (no override; decision 6).

**Never deleted.** Sync cannot see deletions on the platform, so fields and options are never
removed; `last_seen_at` records the last sync that saw them on an RFI.

## Data model (migration 6, additive)

```sql
CREATE TABLE catalog_fields (
    project_id  text NOT NULL REFERENCES projects(id),
    item_kind   text NOT NULL DEFAULT 'rfi' CHECK (item_kind IN ('rfi')),
    field_key   text NOT NULL,
    origin      text NOT NULL CHECK (origin IN ('builtin', 'custom')),
    name_sync text, name_import text, name_manual text,
    value_kind  text NOT NULL DEFAULT 'unknown',
    hidden      boolean NOT NULL DEFAULT false,
    first_seen_at timestamptz, last_seen_at timestamptz,
    updated_at  timestamptz NOT NULL, updated_by text NOT NULL,   -- 'sync' | 'import' | upn
    PRIMARY KEY (project_id, item_kind, field_key)
);
CREATE TABLE catalog_options (
    project_id text NOT NULL, item_kind text NOT NULL, field_key text NOT NULL,
    option_id  text NOT NULL,
    name_sync text, name_import text, name_manual text,
    hidden     boolean NOT NULL DEFAULT false,
    first_seen_at timestamptz, last_seen_at timestamptz,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL,
    PRIMARY KEY (project_id, item_kind, field_key, option_id),
    FOREIGN KEY (project_id, item_kind, field_key) REFERENCES catalog_fields
);
CREATE TABLE catalog_versions (
    project_id text NOT NULL REFERENCES projects(id), item_kind text NOT NULL,
    version bigint NOT NULL, PRIMARY KEY (project_id, item_kind)
);
```

- Built-in rows exist only when a project hides one. Every change bumps `version` in the same
  transaction (cache key). Names: trimmed, 1–120 chars, no control characters.
- New tables join `DATA_TABLES` and the per-project cleanup. `attribute_labels` is frozen after
  the switch and dropped later (move-over step 6).

## Discovery during sync

- `RunSync` keeps an in-memory `Discovery` accumulator. Every RFI it stores (search upsert,
  detail upsert, custom-attribute pass) is fed to `connector.discover(rfi)`, which yields
  `field key -> {option ids seen, value kinds seen, name if the payload carries one}`. ACC today
  carries no attribute names in RFI payloads, so ACC sync names are `None` except `rfiTypeId`
  options (from `rfi_types`).
- At the end of the run, after all data writes, one call
  `store.record_discovered(pid, "rfi", discovered, seen_at)` upserts new fields/options
  (`first_seen_at`), refreshes `last_seen_at`, widens `value_kind`, sets `name_sync`. Wrapped in
  its own `try/except`: failure = one sync warning ("field list not updated"), never a failed run.
  Fenced like other writes (skipped if the run is fenced).
- **Full sync** rescans every stored RFI (DB only, `list_rfis`) so `value_kind` and
  `last_seen_at` are exact once a day. The same rescan is `catalog_cli discover` (backfill).

## Import path (per project)

- `import_acc_export.import_export(path, store, pid)` keeps its learning logic; it reads known
  names from the catalog (`Catalog.attribute_names()` / `option_labels()`) and built-in headers
  from `BUILTIN_RFI_FIELDS`, and writes via `store.set_catalog_names(pid, "rfi", "import",
  fields, options, by)` (fills `name_import`; creates a custom field/option row if the export
  names one discovery hasn't seen). People names keep going to `merge_people`.
- New route `POST /api/projects/{pid}/fields/import` (multipart file, `dryRun` form field;
  `.xlsx`/`.xlsm`/`.csv`; 10 MB cap) → the existing summary dict, with ids removed from what the
  UI shows (it renders header → field name, counts, conflicts in words). CLI stays.
- An import never overwrites a manual name; it reports "kept your name 'X' for column 'Y'".

## Manual naming — setup page "Fields" section

Replaces the "Fields — Not set up yet" placeholder in `ProjectSetupPage.jsx`
(`components/setup/FieldsSection.jsx`). Editable by `edit_settings` holders (Admin, PM, assigned
Principal); others with setup access see it read-only.

- Header line: "12 fields · 2 need names" (needs-name count = custom fields with values seen and
  no name). Doesn't block the project from going `active`.
- **Custom fields** list, unnamed first with a "Needs a name" badge. Each row: name (inline edit;
  empty = clear manual name), where the name came from ("From ACC export", "Named by hand", "From
  ACC"), "Used on 34 RFIs, e.g. 05887, 05891" (RFI numbers, never ids), sample free-text values
  for text fields, Hide toggle. Expanding a dropdown field lists its options the same way
  (name, source, usage, Hide).
- **Built-in fields** (collapsed): name, Hide toggle.
- **Import ACC export**: file pick → dry-run preview ("names 3 fields and 14 options; 1
  conflict") → Apply. Instructions: in ACC, RFIs → Export → Excel, all columns.
- Duplicate names: a manual name equal (case-/space-folded) to another visible field's name, or
  to another option of the same field, is refused (409, "Another field is already called …").

## API (all project-scoped, access-checked by `project_access`)

| Route | Access | Purpose |
|---|---|---|
| `GET /api/projects/{pid}/fields?kind=rfi` | `view` | catalog for consumers (visible only) |
| `GET /api/projects/{pid}/fields?kind=rfi&all=1` | `edit_settings` (403) | + unnamed/hidden, usage |
| `PATCH /api/projects/{pid}/fields/{key}` | `edit_settings` | `{name?: str\|null, hidden?: bool, version}` |
| `PATCH /api/projects/{pid}/fields/{key}/options/{option_id}` | `edit_settings` | same body |
| `POST /api/projects/{pid}/fields/import` | `edit_settings` | import / dry run |

- PATCH carries the catalog `version` the editor saw; stale → 409 with the fresh catalog (the
  editor re-applies). Unknown key/option → 404. Audit actions `field_updated`, `option_updated`,
  `fields_imported` (detail: key, before/after names, counts).
- `GET /rfis/attributes` stays as a legacy-shaped alias until the frontend switches; `GET
  /lookups` keeps its `options`/`attributes` maps, now built from the catalog (named only).

## Consumers

| Consumer | Today | With the catalog |
|---|---|---|
| `views.py` `_context` | `get_attribute_labels` + `option_labels` + `increment_options` | `load_catalog` once per view build; `catalog.option_labels()`; increment options = `catalog.field(INCREMENT_ATTR)` option names |
| `fields.flatten_custom_attributes` | fieldList + learned map | `catalog.option_labels()` (unchanged signature) |
| `flags.py` resolve | `attribute_labels(learned)` | `catalog.attribute_names()`, `catalog.option_labels()` |
| `import_acc_export.py` | fieldList + learned | catalog names + `BUILTIN_RFI_FIELDS` |
| `inc3_log.py` | attr id constant | unchanged (out of scope), labels via catalog |
| MainPage / ConfigTab | `/rfis/attributes` | `/fields`; `lib/fieldCatalog.js` (replaces `fieldTypes.js` cache; keyed by project + version) |
| RFITable / ExportButton | saved config label + type | type from catalog; header of a **custom** field = catalog name (renames propagate); built-in headers keep the saved label; saved fields not visible in the catalog are skipped (kept in the saved config, so unhiding restores them) |
| `lib/lookups.js` | `options`/`attributes` maps | unchanged shape |

If `/fields` fails the frontend uses its cached catalog, else built-ins only (never raw keys).

## Contract for later pieces

Python (`backend/catalog.py`; pure dataclasses; one DB read):

```python
ItemKind = Literal["rfi"]
NameSource = Literal["manual", "import", "sync", "builtin"]
ValueKind = Literal["options", "text", "number", "date", "people", "location", "complex", "unknown"]

@dataclass(frozen=True)
class CatalogOption:
    id: str                      # stable reference; never shown
    name: str | None             # None = unnamed
    name_source: NameSource | None
    hidden: bool
    last_seen_at: datetime | None

@dataclass(frozen=True)
class CatalogField:
    key: str                     # stable reference; = row key, saved-config key
    origin: Literal["builtin", "custom"]
    name: str | None
    name_source: NameSource | None
    type: str                    # formatting type (string, datetime, date, userId, ...)
    value_kind: ValueKind
    category: str                # ConfigTab group (core, dates, ..., customAttributes)
    hidden: bool
    options: tuple[CatalogOption, ...]   # sorted by name (natural), unnamed last
    @property
    def visible(self) -> bool: ...       # name is not None and not hidden
    def option(self, option_id: str) -> CatalogOption | None: ...
    def option_text(self, option_id: str) -> str: ...  # name, else "Unlabelled option"
    def matches_option(self, option_id: str, value: object) -> bool: ...  # Option matching rule below

@dataclass(frozen=True)
class Catalog:
    project_id: str
    item_kind: ItemKind
    version: int
    fields: tuple[CatalogField, ...]     # built-ins (connector order), then custom by name
    def field(self, key: str) -> CatalogField | None: ...     # any field, incl. hidden/unnamed
    def visible_fields(self) -> list[CatalogField]: ...
    def attribute_names(self) -> dict[str, str]: ...          # custom key -> name (named only)
    def option_labels(self) -> dict[str, dict[str, str]]: ... # key -> {option id -> name}
    def resolve(self, key: str, option_ids: Iterable[str]) -> Resolution: ...

@dataclass(frozen=True)
class Resolution:
    field: CatalogField | None   # None = key unknown to the catalog
    named: dict[str, str]        # option id -> name
    unnamed: list[str]           # known ids without a name
    unknown: list[str]           # ids the catalog has never seen

def load_catalog(store: Store, project_id: str, item_kind: ItemKind = "rfi") -> Catalog: ...
def catalog_usage(store: Store, project_id: str, item_kind: ItemKind = "rfi") -> dict[str, Usage]: ...
```

Store protocol additions (`store.py`, `pg_store.py`, `InMemoryStore`, contract-tested):
`get_catalog(pid, kind) -> {"version", "fields": [row], "options": [row]}`;
`record_discovered(pid, kind, discovered, seen_at) -> int`;
`set_catalog_names(pid, kind, source, fields: dict[str, str], options: dict[str, dict[str, str]], by) -> dict[str, int]`;
`update_catalog_field(pid, kind, key, *, name=UNSET, hidden=UNSET, expected_version, by) -> int`;
`update_catalog_option(pid, kind, key, option_id, *, name=UNSET, hidden=UNSET, expected_version, by) -> int`.

Frontend JSON (`GET /fields`):

```json
{"projectId": "ucsf-hdh", "itemKind": "rfi", "version": 42,
 "fields": [
  {"key": "status", "origin": "builtin", "name": "Status", "nameSource": "builtin",
   "type": "string", "valueKind": "options", "category": "core", "hidden": false,
   "options": [{"id": "open", "name": "Open", "hidden": false}]},
  {"key": "ba7a05f1-…", "origin": "custom", "name": "Increment", "nameSource": "manual",
   "type": "string", "valueKind": "options", "category": "customAttributes", "hidden": false,
   "options": [{"id": "75373abc-…", "name": "INC 1", "nameSource": "manual", "hidden": false}]}
 ]}
```

`all=1` adds unnamed/hidden fields (`"name": null`), unnamed options, and per field/option
`"usage": {"rfis": 34, "examples": ["05887", "05891"], "samples": ["…"]}` (samples: text only).

**Referencing.** Conditions, rules and saved configs store `{"field": <key>}` and option **ids**
(`"values": ["<option id>", …]`), never names. There is no `attr:` prefix: a custom field is
referenced by the bare platform attribute id (the superseded 2026-11-30 highlight draft's
`"attr:<uuid>"` becomes the bare key; pieces 3 and 4 follow this). Renames never break a rule:
ids always keep matching; the only place a name is read during evaluation is the label-text
fallback below.

**Option matching (the one rule every evaluator uses — pieces 3 and 4 cite this).** A stored
condition value is an option id `X` of field `F`. A stored RFI value `v` of `F` matches `X` when:

1. `v == X` — exact string equality, case-sensitive (ids are compared verbatim); or
2. `v` is a string, `F.option(X)` has a display name `N` (manual > import > sync, read from the
   catalog at evaluation time; hidden options count, unnamed options have no `N` so only rule 1
   applies), and `fold(v) == fold(N)`, where `fold(s) = " ".join(s.split()).lower()` — leading
   and trailing whitespace dropped, internal whitespace runs collapsed to one space, compared
   case-insensitively; no Unicode, dash or punctuation folding (exactly today's
   `fields.norm_label`, which `flags.py` uses).

Rule 2 exists because ACC returns some custom-attribute values as label text, not option ids
(today's `flags.py` matches both). Implemented once as `CatalogField.matches_option(X, v)`; the
condition engine and highlight evaluation call it, nothing re-implements it. Conditions still
**store ids only**; a rename changes which label-text values match, never which ids match.

**Behaviour pieces 3–4 must implement:**
- Pickers offer `visible_fields()` with `value_kind != "complex"`, and options that are named and
  not hidden.
- A stored reference to an **unnamed** field/option still evaluates; the editor shows "Unnamed
  field" / "Unnamed option" with a warning "needs a name in Project setup → Fields".
- A **hidden** field/option still evaluates (hidden is display-only); the editor shows its name
  marked "hidden".
- An **unknown** key/option id (`Resolution.unknown`, e.g. never seen or a typo in imported
  data) evaluates as "no RFI has it" and the editor warns "1 value is no longer known". There is
  no "deleted" state: the catalog never deletes. Cache resolutions by `catalog.version`.
- Catalog edits (name, hide) never decide which views list an RFI beyond the conditions that
  reference them. Views are evaluated independently: an RFI matching two or more increments /
  base filters / views is listed in all of them (binding user rule 2026-12-01; piece 3
  §Base filters).

## UCSF move-over (never stop functioning)

1. **Deploy additive**: migration 6, `backend/catalog.py`, store methods, discovery, routes;
   all readers still on the legacy path (`FIELD_CATALOG_SOURCE=legacy`, default during steps
   1–3).
2. **Seed** (`python -m backend.catalog_cli seed-legacy --project <ucsf id> [--dry-run]`,
   idempotent): `fieldList.json` custom names/options → `name_manual`, `updated_by
   'seed:fieldList.json'` (manual because today the field list wins over learned labels — this
   keeps precedence identical); `attribute_labels` rows → `name_import`; then `discover` over
   stored RFIs. Writes a JSON export of the result to `backups/` (gitignored). DB backup first.
3. **Prove**: `snapshot_cli` is extended once, here, in a shape pieces 3 and 4 extend further
   (they add sections and axes, never a second format or a second compare):
   - **Format 2**: `{"format": 2, "views": {<view name>: today's per-view content}, <section>:
     …}`. Views are keyed by **name** ("INC 3", "Custom Search"), so piece 3's view ids don't
     break comparison with legacy. `compare` diffs every section present in either file and
     reads a format-1 file (today's: view names at top level) as `{"views": file}`.
   - Piece 2 adds sections `values` (per view, per row, every custom-attribute cell after
     flattening) and `fields` (visible fields: key, name, type, category, and option id → name).
     Field *order* is compared per category as a set (see decisions).
   - **Source overrides** on `take`, in-process for that run only, never written to the DB or
     env: piece 2 adds `--catalog-source legacy|catalog` (piece 3 adds `--conditions-mode`,
     piece 4 `--highlight-source`). Default = what the project currently uses.
   - **`prove --project <id> --axis catalog`**: one store read, the snapshot built twice (axis
     set to each value), all sections diffed; exit 0 = identical. No ACC calls, read-only, so
     sync need not be paused. Piece 3 adds axis `conditions`, piece 4 axis `highlights`.
   `prove --axis catalog` must exit 0.
4. **Switch**: default `catalog`; legacy kept one release as rollback (env flip).
5. **Delete project data from code**: `fieldList.json` removed (built-ins live in
   `backend/acc/fields.py`); `load_field_list`, legacy `attribute_labels`/`option_labels`/
   `field_catalog` and the env switch removed; `/rfis/attributes` alias removed after the
   frontend ships. `seed-legacy` is deleted in the same commit (its input is gone).
6. After v2 is accepted on UCSF: migration drops `attribute_labels`.

Fixes a leak: today `fieldList.json` names apply to every project.

## Tests

- `test_catalog.py`: precedence + fallback on clear, visibility, natural option sort,
  `resolve()` named/unnamed/unknown, neutral text, built-in key collision, value-kind inference.
- `test_store_contract.py` (InMemory + Postgres on `PG_TEST_DB` only): new methods, version
  bumps, `expected_version` conflicts, never-delete, per-project and item-kind isolation.
- `test_sync.py`: discovery records new ids; failing `record_discovered` = warning + successful
  run; fenced runs record nothing; full-sync rescan.
- `test_import_acc_export.py`: fills `name_import`, never overwrites manual, creates unseen fields.
- `test_app.py`: access matrix (Staff 403 on PATCH/import/`all=1`; other project 404), 409s,
  audit rows, upload limits, alias shape.
- `test_snapshot_cli.py`: format 2 + reading format-1 files; `values`/`fields` sections;
  `prove --axis catalog` legacy vs catalog identical after `seed-legacy` on the UCSF fixture.
- `test_catalog.py` also covers `matches_option`: id exact (case-sensitive), label text folded
  (case, outer/inner whitespace), unnamed option id-only, hidden option still matches, rename.
- Frontend: `fieldCatalog.js` cache by version, skipping non-visible saved fields, custom
  headers from the catalog; FieldsSection render test asserts no UUID text.

## Decisions I made (for review)

1. **Field key = platform attribute id verbatim** (no `attr:` prefix); saved configs and row
   keys unchanged. *Cost if wrong:* a colliding future connector needs a prefix migration.
2. **Per-source name columns, manual > import > sync.** *Cost:* reordering is a one-line rule
   change; no data lost.
3. **fieldList.json names seeded as `manual`** (keeps "field list wins"). *Cost:* an import
   can't correct them until someone clears the manual name.
4. **Built-ins are connector code, hide-only per project.** *Cost:* per-project renames later
   reuse the existing `name_manual` column.
5. **Never delete fields/options; `last_seen_at` only.** *Cost:* dead attributes accumulate on
   the setup page (hideable).
6. **value_kind inferred (UUID → options), no override.** *Cost:* UUID-like free text would show
   as a dropdown of unnamed options until an override is added.
7. **Unnamed fields hidden; unnamed option cells keep "Unlabelled option".** *Cost:* wording only.
8. **Custom headers follow the catalog name; built-ins keep the saved label.** *Cost:* none
   lost — ConfigTab has no rename today.
9. **Saved fields no longer visible are skipped, not deleted.** *Cost:* a hidden field quietly
   leaves a view (setup page shows it as hidden).
10. **Duplicate manual names refused (409).** *Cost:* an admin must pick a distinct name.
11. **Optimistic concurrency via catalog `version`.** *Cost:* occasional reload-and-retry.
12. **Discovery batched per run + daily full rescan.** *Cost:* a new field appears one run
    (≤ 10 min) later.
13. **Proof compares field order as sets per category; custom fields sorted by name.** *Cost:*
    UCSF's 6 custom fields reorder in the ConfigTab picker (cosmetic).
14. **Legacy path kept one release behind `FIELD_CATALOG_SOURCE`.** *Cost:* dead code for one
    release.
15. **`attribute_labels` frozen, dropped after v2 acceptance.** *Cost:* stale table for weeks.
16. **Option matching = id, or the option's current catalog name as folded text** (reconciled
    with pieces 3/4; replaces "evaluation compares ids only"). Conditions still store ids only.
    *Cost:* a rename can change which label-text values match; needed for UCSF identity.
17. **One `snapshot_cli` extension shape** (format 2 with sections, in-process source overrides,
    `prove --axis`), defined here and extended by pieces 3/4 (reconciled). *Cost:* format-1
    files need the compatibility read.
18. **Piece 3 pseudo-field keys (`daysOpen`, `anyText`) reserved** against custom keys
    (reconciled). *Cost:* none for ACC (UUID keys).

## Order with pieces 3 and 4

2 → 3 → 4. Piece 3's UCSF proof and piece 4's converter read UCSF names from the catalog, so
step 4 here (switch to `catalog`) lands before piece 3 phase C and piece 4 phase C. Migration
numbers follow landing order: this piece is migration 6, piece 3 then piece 4 take the next ones.

## Open questions

None.

## Risks

- **UUID heuristic misclassifies** a free-text attribute (decision 6); visible on the setup page.
- **Import mis-pairs a column** → dry-run preview + conflicts before Apply; manual names win.
- **Proof gap**: today's snapshot covers buckets/flags/counts only; the `values`/`fields`
  sections are required before step 4, or a label regression would pass the check.
- **Hard-coded ids outside piece 2** (`INCREMENT_ATTR`, `CCD_NUMBER_ATTR`, `flags.json`) keep
  UCSF logic until pieces 3/4; if the catalog lacks the field they degrade to no names.
- **Live DB**: seeding writes to `cadocmgr`; dry-run + backup + idempotent upserts; no deletes.
