# View efficiency: classify only what changed (2026-12-03)

## Problem (measured on live data, read-only)

Project `b473ef72…` (6,551 stored RFIs, 5,571 in scope), view `inc-3`, B1 App Service (1 vCPU, 1.75 GB, memory 90-96%).

- Cold group builds in production: "With NYA now" (73 RFIs) 2-12 s; Closed / All (5,571) 9-25 s. Frontend view timeout is 8 s, so users get "taking too long" and canceled loads.
- `views?kind=rfi` 3.8 s (needs the same condition context).
- Postgres is idle (CPU <= 27 %, credits full, IOPS < 10 %): the time is in the API process.
- Profile of one cold Closed build (pure CPU, local, ~3x faster than B1): 3.5 s =
  condition engine evaluated per RFI 1.9 s; `engine.explain` for every row 1.4 s;
  `engine.signature` 0.9 s; option-label lookups + title tag regex ~1 s (overlapping).
  Reading all RFIs with full JSON: ~8 s from a PC (network-bound), seconds on Azure.
- Every view-input change (`Store.view_generation`) drops every built group and the live rows,
  and the next build reclassifies **every** RFI. Each 10-min sync changes the generation, often
  2+ times (RFI upsert, then the history crawl ~30 s later).
- `rfis` is already written only when changed (`IS DISTINCT FROM`; 1-6 rows per sync).
  But each sync rewrites ~12/22 `catalog_fields`, ~26/113 `catalog_options`, ~20 `people`
  rows and `app_config.rfi_types` - apparently with identical data - each bumping the generation.

## Goal

A sync that changes k RFIs costs O(k) classification work, not O(all). Cold view loads after a
sync < 1 s on B1; true first build after restart ~3x faster than today. **Results byte-identical**
to today's (buckets, groups, counts, rows, signatures, explanations shown).

## Work items

### C. No no-op writes (backend; hot files: `sync.py`, `pg_store.py`, `store.py`, `tests/fakes.py`)
1. Find why catalog fields/options, people and `rfi_types` are rewritten every sync; write a row
   only when its stored content differs (`WHERE ... IS DISTINCT FROM ...` on the update, or skip in
   Python). Timestamps-only columns (`row_updated_at`, seen-at) must not change on a no-op.
2. `rfi_types`: skip the write when the value is unchanged (still stamp `rfi_types_at`, which is
   in `VIEW_GENERATION_SKIP_CONFIG`). Same for `locations` and `catalog:history_names` (already
   guarded by `merged != prev`; verify).
3. Contract tests (fake + Postgres): a repeated identical write leaves `view_generation` unchanged.

### A. Incremental classification (backend; `views.py`, `pg_store.py` read side)
1. Live rows: instead of re-reading every RFI on a generation change, keep the cached rows and
   re-read only RFIs whose row version changed (e.g. `SELECT id, xmin FROM rfis/rfi_derived` is
   cheap; fetch full rows only for changed/new ids; drop deleted). Fall back to a full read when
   anything doubtful (store id changed, too many changes).
2. Per-RFI result memo: the per-RFI evaluation (scope, group, base bucket, signature, built row
   before per-user state, search text) keyed by (rfi id, its row versions, context key). Context
   key = hash of everything else a result depends on (view definition, rules, catalog, people,
   highlight rules, received definition, scope, decisions applied separately). Only RFIs whose
   key changed are re-evaluated; a context change re-evaluates all (rare after C).
   Shared decisions stay applied after the memoized base result (cheap), as today.
3. Equivalence: tests that build incrementally after random edits (RFI add/change/delete,
   decision, rule change, catalog rename, people rename) and compare with a from-scratch build -
   identical payloads.

### B. Less work per RFI (backend; `conditions/engine.py`, `conditions/fields.py`, `views.py`)
1. `explain` only where its output is used (check the payload: if only review rows / detail use
   it, compute lazily there). Output must stay identical where shown.
2. Memoize option labels per (field, option) for a build and tag normalization per text.
3. Keep `signature` values identical (decision freshness depends on them).

### D. Smaller responses (backend; `app.py`)
1. `GZipMiddleware(minimum_size=1024)`.
2. Classification reads only the needed columns where the full payload is not shown (optional;
   only if measurable after A).

### E. Frontend (`frontend/src`)
1. Sort by the shown value: one comparator in `RFITable.jsx` using the column's display text
   (names, not ids), case-insensitive, natural numbers, blanks last; dates by time; numbers numeric.
2. View cache: move from localStorage (5 MB quota; large views silently not cached; `saveView`
   parses every cached entry on each save) to IndexedDB, async, same keys and eviction (10 entries).
3. Fix "Select is changing from uncontrolled to controlled" (a Select whose value starts undefined).

## Order and ownership (repo working rules)
- Branch `perf/view-efficiency` from `v2` (after `cdc278a`).
- E runs in parallel (frontend only). C, then A+B, then D run one after another (shared hot files).
- Gates: fast suite green per commit; Postgres variants of touched test files; frontend tests +
  lint + build; a read-only before/after proof on live data (same DB read, old vs new build
  identical); then one Codex + one Claude review. Deploy only after the increment-rule rollout
  in progress (release 4) is finished.
