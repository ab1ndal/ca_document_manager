Status: plan, not started. Prerequisite before any build task: the firm's Azure AI Foundry endpoint +
API key in Key Vault `nya-cadocmgr-kv` and referenced from the API's App Settings (see P0).

# AI-filled NYA columns

Date: 2026-12-09. Source: user decisions of 2026-12-09 (listed under "Agreed requirements" below).
Some NYA columns are facts already written in the item text: "Reference detail" from "Ref.: 5/A-501"
in an RFI title or question, drawing / sheet numbers, a spec section, a discipline. Today a person
types them. A team should be able to add such a column themselves (a rule on an NYA column), preview
it, and have the app fill it, with no engineer backfill.

## Agreed requirements (2026-12-09)

- A **rule** sits on one NYA column (existing or new): the fields it reads (dependencies), a plain
  English instruction, and a structured answer derived from the column type. Each answer:
  `value | not_found`, a source quote, a confidence.
- **Models**: the firm's own Azure AI Foundry only (endpoint + key in Key Vault, an App Setting,
  never shown, never stored in the database). Any deployment, picked per rule by deployment name;
  classifier ("decision") deployments allowed for Choice / Yes-No. No outside API.
- **Deterministic first**: a rule that is a plain pattern runs as a pattern (free); the model only
  for the rest.
- **Grouping is automatic**: all AI columns of one kind on the same deployment are filled for an
  item in **one call** (union of dependencies, combined answer schema); partial re-asks only for
  the columns that need it; AI columns reading other AI columns run in stages (topological order);
  a cycle is refused on save; one column failing validation is blank + "Check", the others fill.
- **Inputs**: item fields only (title, question / description, response, spec section, custom
  fields, other NYA columns). No attachments, not even their names.
- **Triggers**: after every sync for new / changed items; a first "Fill empty cells" run per rule
  (background, progress, one Undo per run that reverts only untouched cells); a preview on ~10
  sample items before saving.
- **Never overwrite people**: manual values are never overwritten; a source change after an auto
  fill only **flags** the cell ("Source changed"), a person re-fills. Per-cell provenance: empty /
  auto / manual (+ rule version, model, run, quote, confidence).
- **Who**: PM + Admin create / edit rules (`edit_settings`) and switch a rule on / off; Admin only:
  the Foundry connection (deployments + prices), the project's spend cap and its AI kill switch.
- **Display**: a small AI marker in the app only, a "Check" badge on low confidence, hover shows the
  quote; exports write plain values.
- **Spend**: default $10 / month per project (Admin changes it); at the cap filling pauses and setup
  says so; tokens and cost recorded per run.
- **Starters**: Reference detail, Drawing / sheet numbers, Spec section, Discipline.
- **Per kind**: rules are per document kind (RFI, submittal); submittals per revision row.
- **Data**: the firm's Foundry tenant only; every rule change and fill run audited; logs never carry
  item text.

## Non-goals

- Writing anything to ACC; reading attachments (names or content); OCR.
- Re-filling silently when the source changes; overwriting a manual value, ever.
- Free-text chat, summaries, or AI anywhere outside NYA columns.
- Learning from corrections (fine-tuning); a later plan may use the manual edits as examples.
- Any provider other than the firm's Foundry (the adapter is neutral so a later one is one class).
- Showing the AI marker, quote or confidence in exports (plain values only).

## Today (anchors in the code)

- NYA columns: `internal_columns` / `internal_values` (migration 18; `item_kind` widened to
  `rfi | submittal` in migration 22). One cell = `(project_id, column_id, item_id)`; submittal
  `item_id` is the revision row key `<sid>~<r>` (`submittal_revisions.row_key`).
- The only cell write path: `Store.set_internal_value` (compare-and-set on `version` via
  `internal_columns.plan_value`; cell locks of migration 24; `pg_notify('cadocmgr_live')` `cell`
  event; audit `internal_value_set`). Values are **not** a view input: `internal_overlay.overlay`
  puts them on rows per request after the group cache.
- After a sync run: `ProjectRegistry.after_sync(pid, kind=...)` (`backend/projects.py`), called by
  the coordinator's `on_finished`; never raises.
- Item versions: `Store.item_versions(pid, kind)` (row id / row key -> version; one cheap read) and
  `item_rows_versioned` (the rows for given ids).
- Leases across instances: the `firm_directory_sync` lease row pattern (`backend/firm_refresh.py`).
- Settings: `backend/settings.py` `Settings.from_env` (secrets as `field(repr=False)`); App Settings
  may be Key Vault references.
- Per-project settings: `app_config` via `get_config` / `set_config`; keys that must not move
  `view_generation` go into `VIEW_GENERATION_SKIP_CONFIG` (`backend/store.py`).
- Carry-forward (submittals): copies the previous revision row's NYA values into **empty** cells.
- Migrations: 29 is reserved by the Excel log import plan, 30 conditionally by the shared NYA
  parties plan. This plan takes **the next free number at build time (expected 31)**; expand only
  (new tables), and `test_store_contract.py`'s migration list changes in the same commit.

## Design

### D1. A rule is a column property (one rule per column, per kind)

The rule lives in its own table keyed by the column, so the column itself and its value path stay
unchanged; the column's `item_kind` is the rule's kind (an RFI rule and a submittal rule are two
columns, two rules). A rule has:

- `dependencies`: field keys of the kind (built-in keys from `acc/fields.py` / the submittal field
  list, catalog custom fields by id, `nya:<id>` for other NYA columns). Never attachments.
- `instruction`: plain English, 1-2,000 characters.
- `pattern` (optional): `{field keys, regex, group}`; matched first. A match = value with confidence
  1.0 and the match as quote, no model call. Rules with only a pattern need no deployment.
- `deployment` (optional when a pattern exists): a registered deployment name (D5).
- `checkBelow`: the confidence under which the cell shows "Check" (default 0.7).
- `enabled`, `version` (bumped on every edit; a cell records the version that filled it).

Answer shape per column type (built by `ai_schema.py`, pure):

| Column type | value in the schema | stored as |
| --- | --- | --- |
| text / notes | string (max 500 / 2,000) | the column's text |
| number | number | number |
| date | string `YYYY-MM-DD` | date |
| yesno | boolean | yes / no |
| choice | enum of the column's live option **labels** | option id (label -> id after the answer) |
| person | array (max 8) of enum labels "Name (INI)" of the project's active people | team of directory ids |

Each column's part: `{"found": bool, "value": <typed or null>, "quote": string <= 300,
"confidence": 0..1}`. The answer is re-checked with `internal_columns.validate_value`; a failure =
blank + "Check" (reason `invalid_answer`), other columns of the same call still fill. A quote that
does not occur in the item text (whitespace-folded) also = "Check" (`quote_not_found`).

### D2. Grouping and stages (automatic)

For one item: take the kind's enabled rules, drop those answered by their pattern, then:

1. **Stages**: topological order of the rules over `nya:` dependencies on other AI columns (Kahn,
   ties by column id). A save that makes a cycle is refused (409 `rule_cycle`, names the columns).
2. **Calls**: within a stage, one call per deployment holding every rule of that stage on it. Input
   = the union of their dependencies; output schema = the union of their parts, keyed by column id.
   Classifier deployments are never grouped: one call per column.
3. **Partial re-ask**: when only some columns of an item need filling (new rule, invalid answer,
   empty input changed), the call carries only those columns.
4. **Stable order for prompt caching**: system text, then the column parts sorted by column id,
   then the item text last. The same rules give byte-identical prefixes (a test pins it), so
   Foundry's prompt caching applies where the deployment supports it.

### D3. Provenance, "Source changed", never overwrite

Per cell a provenance row (`ai_cells`) beside `internal_values`:

- `state`: `auto` (written by a fill), `not_found` (asked, nothing found: cell stays empty),
  `check` (asked, answer refused: cell stays empty), `manual` (a person wrote after a fill).
  No provenance row and no value = empty; a value without a row = manual (as today).
- `value_version`: the `internal_values.version` the fill wrote. A cell counts as **auto and
  untouched** only while the stored version equals it. `set_internal_value` also sets `state =
  manual` in its transaction when a provenance row exists (belt and braces; both checked).
- `rule_version`, `deployment`, `run_id`, `quote`, `confidence`, `check` (bool), `input_hash`
  (sha256 of the dependency values sent), `prev_value` (for Undo), `filled_at`,
  `source_changed_at`.

Rules applied by every fill:

- A fill writes a cell only when it is empty (no value) or `not_found` / `check`. An `auto` cell is
  never re-written by a sync fill; a `manual` cell never by anything.
- After a sync, an `auto` cell whose new `input_hash` differs gets `source_changed_at` set (flag
  only). Dependencies on NYA columns: a dependency cell updated after `filled_at` flags too.
- An empty / `not_found` cell whose `input_hash` changed is asked again (filling an empty cell
  overwrites nobody).
- A person clears the flag with **Re-fill** (one-item fill of that column, writes only if the cell
  is still untouched auto) or **Keep** (cell becomes `manual`).
- A live cell lock (someone typing) = skipped, counted, retried at the next trigger.

### D4. Which items are filled; submittal revisions

- Items with the NYA mark that are not ignored (void / draft / private): what any view can list.
  A `view`-scope column: only items in its view's scope. Saves spend on items nobody sees.
- **Submittals**: one item = one revision row (`<sid>~<r>`), exactly as NYA values are keyed. Inputs
  are that revision's fields. The sync hook fills **current** rows only; superseded rows only by an
  explicit "Fill empty cells" with "Include superseded revisions" ticked (off by default). A new
  revision row gets its own fill. Carry-forward stays "empty cells only"; see open question 2 for
  untouched auto cells.

### D5. Foundry connection, deployments, adapter

- **Secrets**: App Settings `AI_FOUNDRY_ENDPOINT` and `AI_FOUNDRY_API_KEY` as Key Vault references
  (`@Microsoft.KeyVault(SecretUri=...)`), read by `Settings` as `ai_foundry_endpoint`,
  `ai_foundry_api_key` (`repr=False`). Never stored in the database, never returned by any route
  (the admin settings allow-list gets only `aiConfigured: true|false`). `AI_FILL` (`1` default,
  `0` / `false` / `off` / `no` = off): the firm kill switch: no worker, AI routes answer 503
  `ai_off`, rows carry no AI flags, existing values stay (plain NYA values).
- **Deployment registry** (`ai_deployments`, firm-wide, Admin): `name` (the Foundry deployment
  name), `kind` (`chat` | `classifier`), `price_in` / `price_out` / `price_cached_in` (USD per 1M
  tokens, typed by the Admin from the Azure price list), `batch` (bool: a Global Batch deployment),
  `tpm` / `rpm` limits (from the deployment's quota), `enabled`. Foundry deployments can't be listed
  with an API key, so an Admin registers them; **Check** sends one tiny call and records ok / the
  error code.
- **Adapter** (`backend/ai/adapter.py`, provider-neutral):

  ```python
  class FillModel(Protocol):
      def fill(self, req: FillRequest) -> FillResponse: ...
  # FillRequest: deployment, item_text (ordered labelled sections), columns (ColumnSpec: key,
  #   type, instruction, enum labels, max length), max_output_tokens
  # FillResponse: results {key: ColumnAnswer(found, value, quote, confidence)} | per-key error,
  #   usage (input, cached input, output tokens), ms, error code
  ```

  `FoundryChat` (httpx, `chat/completions` with `response_format: json_schema` strict, temperature 0,
  the deployment name as model), `FoundryClassifier` (label + score -> one Choice / Yes-No answer;
  quote = the strongest matching phrase or "", confidence = score), `FakeModel` (tests). Errors map to
  codes: `ai_unauthorized` (401/403: pauses every project, setup says "AI connection refused"),
  `ai_throttled` (429, honours `retry-after`), `ai_timeout`, `ai_unavailable` (5xx),
  `ai_bad_answer` (non-JSON / schema miss), `ai_content_filtered`. Response bodies are never logged
  (they echo item text).

### D6. Item text (inputs)

`ai_inputs.py` (pure): the dependency union of a call -> ordered labelled sections ("Title:",
"Question:", "Response:", "Spec section:", "<custom field name>:", "<NYA column name>:"), names from
the catalog (never ids), values formatted like the table. Caps: 6,000 characters per field, 20,000
per call (cut fields named in the run warnings). Attachments, people emails and ids never enter.
`input_hash` per column = sha256 of only that column's dependency sections.

### D7. Job runner

- **Where**: an `AiFillWorker` daemon thread in the API process, started by the lifespan when
  `AI_FILL` is on and the Foundry settings exist; skips until the database is ready (like
  `FirmRefreshLoop`). One worker works at a time across instances through a lease row
  (`ai_worker`, 120 s, renewed per batch; the `firm_directory_sync` pattern), so per-deployment rate
  limits hold firm-wide.
- **Queue** (`ai_queue`, primary key `(project_id, item_kind, item_id)`): an enqueue of an item
  already queued merges its columns (idempotent). The worker claims up to 16 due items
  (`FOR UPDATE SKIP LOCKED`, oldest first, projects round-robin), re-reads them
  (`item_rows_versioned`), recomputes each column's need (D3; a column already filled with the same
  `input_hash` and `rule_version` is skipped: a replayed queue does nothing), calls, writes.
- **Rate limit**: token bucket per deployment from `tpm` / `rpm`; at most 4 calls in flight.
- **Writes**: `Store.write_ai_cells(pid, cells, run_id)` (new, one transaction per item): per cell
  lock the column, then the cell; re-check "empty or not_found / check" and no live lock of someone
  else; write `internal_values` (version + 1, `updated_by = "ai-fill"`, `updated_by_name = "AI
  fill"`) and `ai_cells`; send the usual `cell` notify so open tables update live. No per-cell audit
  row (thousands per run): the run is audited once (D9) and each cell carries its run id.
- **Retries**: throttled / timeout / unavailable: back off (30 s, 2, 8, 30 min, 2 h), `attempts` on
  the queue row, then the item is dropped from the run with a warning (the next trigger re-queues it).
  `ai_bad_answer`: one retry with the same request, then the columns go `check`. Unauthorized: the
  worker pauses (rechecked every 15 min).
- **Spend cap**: `ai_spend` per project per Pacific month. Before a call, the worker estimates its
  cost (input characters / 3.5 + max output tokens at the deployment's prices) and reserves it in
  the same statement that checks `spent + reserved <= cap`; after the call it books the actual
  usage. Over the cap: the project's runs go `paused_cap`, queue rows stay, setup says "AI filling
  paused: this month's limit ($10) is reached" with the Admin's "Raise limit"; the 1st of the month
  (Pacific) or a raised cap resumes them.
- **Batch mode** (P7, only deployments with `batch`): a "Fill empty cells" run over 200+ items is
  sent as one Foundry batch job (JSONL, same requests), polled every 5 min; results applied with the
  same `write_ai_cells` checks at apply time (a cell a person filled meanwhile is skipped). Sync
  fills always go online.

### D8. Triggers

- **After a sync** (`after_sync`, both kinds, never raises): `ai.enqueue_changed(pid, kind,
  sync_run_id)` compares `item_versions` with `ai_seen` (last version handled per item), enqueues
  new / changed items of the kind with any enabled rule, flags changed auto cells (D3), updates
  `ai_seen`. Cheap when nothing changed (one versions read, one diff). Off when the project's AI
  switch is off or capped (versions still recorded, so nothing piles up).
- **Rule enabled / created**: `ai_seen` keeps the current versions; no automatic backfill. The setup
  offers **Fill empty cells** (a run over every eligible item, D4), with progress (done / total,
  spend so far) and Cancel.
- **Undo** a run: one action per run; reverts only cells still untouched (`state = auto` and
  `value_version` = stored version) to `prev_value`, through the same cell path (live notify, CAS);
  reports "N reverted, M kept (edited since)". A run can be undone while it is the newest run
  touching those cells; older runs' cells that a later run re-filled are kept and counted.
- **Preview**: before a save, the draft rule runs on ~10 sample items (newest 4, 3 whose pattern or
  dependencies look non-empty, 3 seeded-random) and shows value, quote, confidence, "Check" per item;
  nothing is written; cost counts against the cap; a preview is a `preview` run (not undoable).

### D9. Audit and logs

Audit actions (project-scoped, details by id + names, never item text): `ai_rule_created`,
`ai_rule_updated` (before / after of instruction, dependencies, pattern, deployment, threshold),
`ai_rule_enabled` / `ai_rule_disabled` / `ai_rule_removed`, `ai_fill_run` (once per run at its end:
trigger, columns, items, written, not_found, check, skipped_manual, skipped_locked, tokens, cost),
`ai_run_undone`, `ai_cell_kept` / `ai_cell_refilled`, `ai_settings_set` (switch, cap), firm
`ai_deployment_set`. Labels added to `admin_portal` (groups "AI fill"). Log lines: run id, project,
kind, counts, tokens, ms, error codes; never instructions, quotes, values or item text.

## Data model (migration 31 expected, expand only)

```sql
CREATE TABLE ai_deployments (           -- firm-wide registry (Admin)
  name text PRIMARY KEY, kind text NOT NULL CHECK (kind IN ('chat','classifier')),
  price_in numeric(10,4) NOT NULL, price_out numeric(10,4) NOT NULL,
  price_cached_in numeric(10,4) NULL, batch boolean NOT NULL DEFAULT false,
  tpm int NULL, rpm int NULL, enabled boolean NOT NULL DEFAULT true,
  last_check_at timestamptz NULL, last_check_code text NULL,
  version int NOT NULL DEFAULT 1, updated_at timestamptz NOT NULL, updated_by text NOT NULL);

CREATE TABLE ai_rules (
  project_id text NOT NULL, column_id text NOT NULL,
  item_kind text NOT NULL CHECK (item_kind IN ('rfi','submittal')),
  enabled boolean NOT NULL DEFAULT false, instruction text NOT NULL,
  dependencies jsonb NOT NULL, pattern jsonb NULL, deployment text NULL,
  check_below real NOT NULL DEFAULT 0.7, starter text NULL,
  include_superseded boolean NOT NULL DEFAULT false,
  removed_at timestamptz NULL, version int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL, created_by text NOT NULL,
  updated_at timestamptz NOT NULL, updated_by text NOT NULL,
  PRIMARY KEY (project_id, column_id),
  CHECK (pattern IS NOT NULL OR deployment IS NOT NULL));

CREATE TABLE ai_runs (
  id bigserial PRIMARY KEY, project_id text NOT NULL, item_kind text NOT NULL,
  trigger text NOT NULL CHECK (trigger IN ('sync','fill_empty','preview','refill','batch')),
  columns jsonb NOT NULL, status text NOT NULL CHECK (status IN
    ('queued','running','ok','warning','error','paused_cap','cancelled','undone')),
  total int NULL, done int NOT NULL DEFAULT 0, counts jsonb NOT NULL DEFAULT '{}',
  warnings jsonb NOT NULL DEFAULT '[]', error text NULL,
  tokens_in bigint NOT NULL DEFAULT 0, tokens_cached bigint NOT NULL DEFAULT 0,
  tokens_out bigint NOT NULL DEFAULT 0, cost_usd numeric(12,6) NOT NULL DEFAULT 0,
  sync_run_id bigint NULL, batch_job text NULL, preview jsonb NULL,
  started_at timestamptz NOT NULL, finished_at timestamptz NULL, by_user text NULL,
  undone_at timestamptz NULL, undone_by text NULL);
CREATE INDEX ai_runs_project ON ai_runs (project_id, id DESC);

CREATE TABLE ai_cells (                  -- provenance beside internal_values
  project_id text NOT NULL, column_id text NOT NULL, item_id text NOT NULL,
  state text NOT NULL CHECK (state IN ('auto','not_found','check','manual')),
  value_version int NULL, prev_value jsonb NULL, rule_version int NOT NULL,
  deployment text NULL, run_id bigint NOT NULL, quote text NULL, confidence real NULL,
  check_reason text NULL, input_hash text NOT NULL, filled_at timestamptz NOT NULL,
  source_changed_at timestamptz NULL,
  PRIMARY KEY (project_id, column_id, item_id));
CREATE INDEX ai_cells_run ON ai_cells (run_id);

CREATE TABLE ai_queue (
  project_id text NOT NULL, item_kind text NOT NULL, item_id text NOT NULL,
  columns jsonb NOT NULL, run_id bigint NOT NULL, enqueued_at timestamptz NOT NULL,
  next_at timestamptz NOT NULL, attempts int NOT NULL DEFAULT 0, last_error text NULL,
  PRIMARY KEY (project_id, item_kind, item_id));
CREATE INDEX ai_queue_due ON ai_queue (next_at);

CREATE TABLE ai_seen (project_id text, item_kind text, item_id text, version text NOT NULL,
  PRIMARY KEY (project_id, item_kind, item_id));

CREATE TABLE ai_spend (project_id text, month date, reserved_usd numeric(12,6) NOT NULL DEFAULT 0,
  spent_usd numeric(12,6) NOT NULL DEFAULT 0, tokens_in bigint NOT NULL DEFAULT 0,
  tokens_out bigint NOT NULL DEFAULT 0, PRIMARY KEY (project_id, month));

CREATE TABLE ai_worker (id int PRIMARY KEY CHECK (id = 1), holder text NULL,
  expires_at timestamptz NULL);
INSERT INTO ai_worker (id) VALUES (1) ON CONFLICT DO NOTHING;
```

- Project settings: `app_config` `ai_fill` = `{enabled: false, capUsd: 10, pausedReason, v}`
  (Admin), added to `VIEW_GENERATION_SKIP_CONFIG`. None of the new tables is a view input (no
  `view_generation` change; values reach rows through the overlay as today).
- `DATA_TABLES` gains the new tables (test wipe); `ai_runs` is kept by `unregister_existing` like
  `sync_runs`. A deleted project's rows stay (soft delete); the worker skips deleted projects.

## API

Per project (`/api/projects/{pid}/...`, `project_access`; 503 `ai_off` when `AI_FILL` is off):

| Route | Right | Does |
| --- | --- | --- |
| `GET ai/status?kind=` | `view` | on / off, configured, paused reason, month spend + cap, running runs, queue size |
| `PUT ai/settings` | `manage_project` (Admin) | `{enabled, capUsd, version}`; audited `ai_settings_set` |
| `GET ai/deployments` | `edit_settings` | enabled deployment names + kind only (no prices) for the rule form |
| `GET ai-rules?kind=` | `edit_settings` | rules with their column, stats (filled / check / changed) |
| `POST ai-rules` | `edit_settings` | rule on an existing column, or `{newColumn, rule}` in one transaction; `starter` fills defaults; 409 `rule_cycle`, `rule_exists`, `column_archived`, `deployment_unknown`; 400 `bad_dependency`, `bad_pattern` (regex compiled with a 50 ms match budget) |
| `PATCH ai-rules/{col}` | `edit_settings` | versioned (409 `stale_rule`); bumps `version` |
| `POST ai-rules/{col}/enable` / `disable` / `remove` | `edit_settings` | remove keeps values + provenance |
| `POST ai-rules/preview` | `edit_settings` | draft rule (+ optional `items`) -> 202 `{runId}`; results in the run |
| `POST ai-rules/{col}/fill-empty` | `edit_settings` | 202 `{runId}`; 409 `run_running` for that column, `ai_paused_cap` |
| `GET ai-runs?kind=&before=` / `GET ai-runs/{id}` | `edit_settings` | progress, counts, spend, preview results |
| `POST ai-runs/{id}/cancel` / `undo` | `edit_settings` | undo answers `{reverted, kept}`; 409 `run_not_undoable` |
| `GET views/{v}/ai-cell?item=&column=` | `view` | quote, confidence, check reason, model, rule version, filled at, source changed |
| `POST views/{v}/ai-cell/refill` / `keep` | `edit_internal` | D3; refill 409 `cell_edited` when no longer untouched auto |

Rows: the overlay adds `_ai: {"nya:<id>": {"s": "auto"|"check"|"not_found", "chk": true,
"chg": true}}` only for cells with provenance (compact; quote on hover via `ai-cell`). Exports
ignore `_ai`. Firm (`/api/admin/ai/...`, Admins): `GET|PUT deployments`, `POST deployments/{name}/check`,
`GET usage?days=` (per project spend and runs). Admin health gains `ai` (worker lease, queue
depth, last error code, paused projects).

## UI

- **Project setup -> AI-filled columns** (one section per enabled kind, `edit_settings`): list of
  rules (column, reads, model, on / off, filled / Check / Source changed counts, last run);
  "Add AI column" -> starters (Reference detail, Drawing / sheet numbers, Spec section,
  Discipline) or "Blank"; the form: column (new or existing NYA column of that kind), "Reads"
  (field picker, names only), "Instruction", optional "Pattern" (with a test box), "Model"
  (deployment names), "Show Check below" (confidence). **Preview** is required before the first
  save and after an instruction / pattern / model change: a table of ~10 items with value, quote,
  confidence, Check. After saving: "Fill empty cells (about N items, est. $X)" with progress,
  Cancel, and per run "Undo". Admins see the project switch and monthly limit at the top; paused
  states in words ("AI filling is off for this project", "paused: this month's limit is reached",
  "AI connection refused: ask an Admin").
- **Admin -> Settings -> AI models** (Admins): the deployment registry (name, type, prices, batch,
  limits, Check) and usage per project.
- **Cell**: a small sparkle marker on auto cells (not on manual ones); "Check" badge (amber) on
  low confidence / refused answers; "Source changed" dot with Re-fill / Keep in the cell menu and
  the detail panel. Hover (and keyboard focus) shows the quote, confidence and "Filled by AI on
  <date>". Typing in the cell makes it manual (marker goes). Words never say "LLM", "token" or a
  model id outside the Admin page.
- Frontend files: `components/setup/AiColumnsSection.jsx`, `components/setup/AiRuleDialog.jsx`,
  `components/internal/AiCellMarker.jsx`, `components/admin/AiModels.jsx`, words in
  `lib/aiColumns.js`; the grid reads `_ai` in `RFITable.jsx`. Impeccable + taste skills for the UI.

## Tests

Fast suite (in-memory, `FakeModel`):

- `ai_schema`: schema per column type; choice / person enums map back to ids; invalid answer ->
  `check`, the others fill; quote not in text -> `check`.
- `ai_plan`: stages (topological, cycle refused with names), grouping per deployment, classifier
  never grouped, partial re-ask; the prompt prefix is byte-identical for the same rules in any input
  order.
- `ai_inputs`: sections, caps, no attachments / emails / ids; `input_hash` per column.
- Pattern rules: starters' patterns on real titles ("Ref.: 5/A-501", "REF: 12/S-301", sheet lists);
  regex budget.
- Fill rules (D3): empty filled; manual never touched; auto not re-filled, flagged on change; empty
  re-asked on change; locked cell skipped; Undo reverts untouched only; replayed queue is a no-op.
- Worker: retries / backoff codes, unauthorized pause, spend reservation and cap pause, month
  rollover (Pacific), cancel, round-robin across projects; `AI_FILL=0` = no worker, 503 routes.
- Routes: rights per role (PM / Staff / Admin / Principal), audit rows, `_ai` on rows, exports
  plain, submittal row keys (current only, superseded with the option).
- Logs: a run's log lines contain no item text (caplog scan for the fixture's title / quote).

Postgres contract (`tests/test_store_contract.py` + new `tests/test_ai_store_contract.py`, local
database, no `-n`): migration list, `write_ai_cells` CAS against a concurrent manual write and a
live lock, `set_internal_value` turns provenance to `manual`, queue claim with `SKIP LOCKED` from
two connections, spend reservation under concurrency never exceeds the cap, undo, lease.

Live smoke (manual, `AI_FOUNDRY_LIVE_TEST=1`, never in CI): one call per registered deployment with
a fixed fake RFI; checks schema adherence and usage numbers.

## Rollout and kill switches

1. P0 done (Foundry, secrets, App Settings). Deploy with `AI_FILL=1`; every project's switch is off
   by default, so nothing is called until an Admin turns a project on (the switch is the feature,
   not a dormant push).
2. Admin registers the deployment(s) + prices, Check passes.
3. UCSF: Admin turns AI on (cap $10), a PM adds "Reference detail" (pattern only: free), previews,
   fills empty cells; then one model rule (Discipline) on a small deployment; watch spend per run.
4. Levers, smallest first: rule off (that column stops); project switch off (that project stops,
   queue kept); cap 0; `AI_FILL=0` + restart (firm-wide stop, values stay as plain NYA values, the
   markers disappear). Undo per run for bad fills. Rollback of a deploy: older builds ignore the new
   tables (expand only).
5. Runbook `docs/runbooks/ai-columns.md` (written in P8): secrets rotation (new key in Key Vault,
   restart), price updates, reading spend, the levers above.

## Decisions on the open questions (user, 2026-12-09)

1. Prices: the Admin types each deployment's USD per 1M tokens (input / output) when registering it.
2. Carry-forward on a new submittal revision: AI values copy forward like any other value; no
   re-fill from the new revision unless someone asks for it.
3. "Check" threshold: per rule, with a default (0.7); PM / Admin change it per column.
4. Person columns: AI may fill them (enum of active project people), but every AI-filled Person
   cell is always marked "Check" until a person confirms it.
5. Spend caps: $10 / month per project (default) **and** a firm-wide $100 / month ceiling (Admin);
   at either cap filling pauses and setup says which cap was reached.

## Worked example (user): the INC 3 log

INC 3's NYA columns "Reference detail", "Sequence" and "Engineer assigned" are the first target:
one RFI rule each on the INC 3 view's columns, all on one deployment, so one call per RFI fills
all three. Example (an RFI whose title is followed by a "Reference:" line listing sheets; real text kept out of this repo):

- **Reference detail**: the "Reference:" line lists sheets / details -> a plain pattern rule
  (free) gives `A2.01; A5.10-3; S3.02` (non-sheet words such as "vendor CAD
  and screenshot" dropped); the model only when the references sit inside the prose.
- **Reference detail, second example** (user, 2026-12-09): references appear as `11B-S5.400` in
  the title, a shop-drawing name and a bare sheet `S5.400` in the "Reference:" lines, and
  `11B/S5.400`, `18/S5.400` inside the question. Value = **details + sheets**: details normalised
  to `detail/sheet`, deduplicated, plus bare sheets as written (`11B/S5.400; 18/S5.400; S5.400`);
  shop drawings left out. So the rule is two steps: a free pattern pass collects candidates from
  title, reference lines and question in every form (`11B/S5.400`, `11B-S5.400`, bare sheets);
  the model is asked only to normalise / drop non-references when the pattern pass is unsure.
  Third example (user): "Reference: S5.162 and the attached sketch SK1", question cites the shop
  drawing sheet "21456A.2" and "SK#01" -> `S5.162` only. Design sheets have a discipline letter
  prefix (`S5.162`, `A2.08A`); fabricator / shop sheet numbers (`21456A.2`) and sketches (`SK1`,
  `SK#01`; sketches belong to the INC 3 log's SSK# column) are left out. The pattern pass accepts
  only letter-prefixed sheets, so this case needs no model.
  Starter "Reference detail" ships with this format and these patterns (example values made up).
- **Sequence**: filled only when the text states it explicitly; otherwise `not_found` (blank).
  Blank is a correct answer, never a guess (user: "completely fine to be left blank").
  Example (user): title "INC3 - Seq 41 ..." and "SEQ41" in the text -> `41`. Forms: "Seq 41",
  "SEQ41", "Sequence 41" (case and space folded) -> a free pattern rule, no model. Value = the
  number(s) only, several joined with "; " in ascending order ("40; 41"); a range such as
  "Seq 40-41" lists each number. A shop-drawing name ("Seq 41 Shop Drawing BB") counts as the
  same sequence, never as a Reference detail. (Example values made up.)
- **Engineer assigned**: not an extraction rule; see "Engineer suggestion" below.

## Engineer suggestion (user, 2026-12-09; later phase, after P0-P9)

A separate kind of rule for a Person column, running on its own for every new RFI and submittal:

1. **One-time backfill** of "Engineer assigned" (from the Excel log import / existing values), so
   there is history to learn from.
2. **Similar items**: find the 10-15 most similar earlier items by topic (embeddings of title +
   question from a Foundry embedding deployment, stored per item; similarity computed in the app
   or with pgvector, which needs the Azure extension allow-listed: Azure change, user's OK).
3. **Availability**: each candidate engineer's current load (open items "With NYA now" they hold,
   from the people tally) and active status on the project.
4. **Suggest**: the model (or a plain scoring rule) picks an engineer from active project people
   given who handled the similar items and current load, with a short reason ("handled 6 of 10
   similar; 4 open now"). Always "Check"; the user overrides.
5. **Learn from overrides**: manual corrections are kept as examples and weigh more in the next
   suggestions (no model training; the corrections feed the similar-items step).

Answers (user, 2026-12-09): experience first, load breaks ties between close candidates; the
suggestion shows beside the empty cell ("Suggested: ... (6 of 10 similar)") until a PM accepts it.
Reference detail: shop-drawing sheet numbers and sketches are left out (confirmed).

## Tasks (phased)

Hot-file rule: P1 and P3 both touch `pg_store.py` / `store.py` / `tests/fakes.py` /
`tests/test_store_contract.py`: one after the other, never in parallel. P2 is pure and runs beside
P1. Feature branch `feat/ai-columns`, one PR to `main` (minor bump) when complete.

- **P0 (operator, before build)**: Foundry resource in the firm tenant; one small chat deployment
  (and a classifier if wanted); secrets `ai-foundry-endpoint` / `ai-foundry-api-key` in
  `nya-cadocmgr-kv`; App Settings `AI_FOUNDRY_ENDPOINT` / `AI_FOUNDRY_API_KEY` as Key Vault
  references (check the API's managed identity can read these secrets; grant `get` if not); the
  deployment's quota noted.
- **P1 Data model + store**: migration (next free, expected 31), `DATA_TABLES`, store protocol +
  `pg_store` + `fakes` for rules, cells, runs, queue, seen, spend, deployments, lease;
  `set_internal_value` marks provenance manual; contract tests.
- **P2 Pure core** (parallel with P1): `backend/ai/schema.py`, `plan.py` (stages, grouping, prompt
  order), `inputs.py`, `patterns.py`, `rules.py` (D3 fill decisions), `starters.py`; fast tests.
- **P3 Writes**: `write_ai_cells`, undo, refill / keep in the store (live notify, CAS, locks);
  contract tests.
- **P4 Adapter + settings**: `Settings` fields, `AI_FILL`, `backend/ai/adapter.py` (`FoundryChat`,
  `FoundryClassifier`, `FakeModel`), error codes, admin settings allow-list, live smoke script.
- **P5 Worker + triggers**: `backend/ai/worker.py` (lease, queue claim, rate limits, retries, spend,
  runs, audit), lifespan start, `after_sync` hook (`ai.enqueue_changed`), admin health `ai`.
- **P6 Routes**: `backend/app_ai.py` (project + firm routes), overlay `_ai`, audit labels in
  `admin_portal`; route tests.
- **P7 Frontend**: setup section, rule dialog with preview, fill / progress / undo, cell marker,
  Check badge, hover quote, Re-fill / Keep, Admin AI models; frontend tests.
- **P8 Batch mode + runbook**: Global Batch path for large "Fill empty cells" runs; runbook; CLAUDE.md
  sections (env vars, architecture, key concept "AI-filled NYA columns").
- **P9 Release**: Codex + Claude review in parallel, full Postgres suite in the background, PR to
  `main` with a minor `backend/VERSION` bump, tag after merge, rollout steps 2-3 on UCSF.
