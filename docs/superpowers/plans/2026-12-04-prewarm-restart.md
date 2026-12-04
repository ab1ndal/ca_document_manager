# Warm view groups after a restart (2026-12-04)

## Problem (live, after the 18:39Z deploy of e75a8ba)
- The startup pre-warm built only each project's entry point. The groups people used
  (recents) live only in memory, so a restart loses them.
- 18:43Z: inc-3 Closed (5,572 RFIs) was a full build of 10.05 s; the UI aborted at 8 s
  ("canceled"); its retry took 1.9 s. Every later Closed / All load: 0.8-1.0 s.

## Changes
1. `GroupPrewarmer` keeps its recents and landing group in the project's config
   (`view_prewarm_recent`, added to `VIEW_GENERATION_SKIP_CONFIG`: never a view input; guarded
   write, times in whole minutes so an unchanged list writes nothing). Written off the request
   path (background thread when a group is first remembered; end of each pass). Restored once
   per project and process before the first pass/write; age from the stored wall time
   (> 3 h dropped, landing kept); in-memory entries win; cap 12; damaged values ignored; an
   unreadable value is never overwritten. Read/written through the pre-warm store (its pool).
2. `useView`: a view load that times out (8 s) is retried once with 30 s
   (`VIEW_RETRY_TIMEOUT_MS`), shown as "Preparing ..."; aborts (newer load, leaving) and other
   errors are not retried; a second timeout is the error as before.

## Gates
Fast suite, Postgres variants of touched test files (after telling e9), vitest + lint + build;
one Codex review (small fix). Live check after deploy: log line
"view pre-warm restored N recent groups" at startup, then a Closed request as a hit.
