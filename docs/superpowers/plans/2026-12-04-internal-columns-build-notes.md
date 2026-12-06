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
