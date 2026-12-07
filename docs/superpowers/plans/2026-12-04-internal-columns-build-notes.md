# Internal columns phase 1: build notes (overrides the plan where they differ)

Written by the orchestrator during the unattended build (2026-12-05/06). Frontend tasks read this first.

## Row contract after the overlay perf rework (commit 5e273a4)
1. **Missing means empty.** A row has a `nya:<id>` key only when a non-null value is stored. Never write
   `null` checks that treat a missing key as "not loaded".
2. **`row._internal`** = `{key: version}`, present only when the row has a stored cell for a requested key
   (cleared cells keep their version, so the editor's `expectedVersion` comes from here; absent -> `null`
   = "no row yet"). Read it as `row._internal?.[key]`.
3. **`row._internalTrunc`** = list of keys whose Notes value is a 200-character preview (absent when none).
   The cell shows that it is cut (e.g. trailing "…" + "Show all"). Before editing a cut cell, fetch the full
   text with `GET /views/{view}/internal-values?rfiId=` and never save the preview back.
4. **Export** must request rows with `&nyaFull=true` (whole Notes), else it would write the cut text.
5. `internalStamp` in rows / `views/refresh` responses: changes when any internal value/column changes.

## Measured latency (dev box, Windows collation; Azure expected lower)
- 20% fill, 6 columns, 6.5k RFIs: overlay "All" 22-38 ms, with 2 kB notes 34-40 ms; "With NYA now"
  (150 rows) 14-16 ms; rows route "All" +50-82 ms over no NYA columns. Payload gzip 243 kB vs 220 kB.
- Worst case (every cell filled): overlay 121-197 ms; rows route +200-280 ms. Budgets in
  `tests/test_internal_overlay.py` (`MEASURED`) were reset from these measurements.
- Option not built: cache the whole-column read by `internal_stamp` (~6 ms repeat requests).

## API as built (commit 59deda7, `backend/app_internal.py`)
- 409s are told apart by `body.error`: `conflict` (value CAS; body has `value, version, updatedAt,
  updatedBy`), `column_archived`, `not_in_view`, `stale_view`, `stale_internal_column`,
  `view_has_internal_columns {columns:[names]}`, `duplicate_name {name}`, `too_many_columns`, `view_missing`.
- `POST /internal-columns` accepts `addTo: {viewId, version, columns?}` to add the new column to the view in
  the same call (201 `{column, view?}`).
- `GET /views/{v}/internal-values?rfiId=` -> `{fields:[{key,name,type,options,value,version,updatedAt,
  updatedBy}]}` (full text); it does not check that the RFI is in the view: the detail panel decides when
  to say "outside this view".
- `updatedBy` / `createdBy` / `archivedBy` are display names (null when never written); no ids/UPNs.
- Retired option already stored: re-send = 200, no new version; as a new value = 400 `retired_option`.
- Save as (`fromViewId`) always answers `droppedInternalColumns`; `copyInternalColumns: true` adds
  `copiedInternalColumns` (needs `edit_internal`, shared view).
- Log layouts: `GET/PUT /log-layouts`, `GET /views/{v}/log-layouts` (headers, team, mapping, notInLayout,
  presetColumns); `POST /views/{v}/internal-columns/preset` and `/copy`. Existing projects with no setting
  have the INC 3 log enabled; new projects `[]`.
- INC 3 log rows: `_rounds` always, `_roundsNote` when more than one round.
