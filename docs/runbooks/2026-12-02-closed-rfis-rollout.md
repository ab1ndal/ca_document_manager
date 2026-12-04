# Closed RFIs in the views — rollout runbook (UCSF)

Operator only: builders never run these. Every command below except step 0 reads or writes the
live database (`.env` `PG_DB=cadocmgr`) and some read ACC. Any branch CLI run migrates the
database it opens (`pg_store.open_store` -> `db.migrate`, migrations 12-14), so every command
before the deploy (steps 1-2) runs the deployed `v2` code from a separate worktree; branch CLIs
run only after the deploy (step 3 on).

Schedule steps 4-5 off-hours: the switch re-derives every received date and re-marks/re-scopes
every RFI under the sync lock; views stay up (stale-scope warning) but are slower until it ends.

**Code rollback rule:** once step 4's `switch --confirm` has run, never redeploy pre-branch `v2`
code while the switched rules are stored. The old code has no NYA mark, so it reads the stored
scope `{all: []}` as "every RFI": every INC view lists the whole project and every sync pages all
of ACC and fetches details for thousands of closed RFIs. To roll back code: first step 6 (restore
the previous rules with the branch code still deployed), check `received-check` and a view, then
redeploy.

Plan: `docs/superpowers/plans/2026-12-02-closed-rfis-in-views.md` (Task 14).
Spec: `docs/superpowers/specs/2026-12-02-closed-rfis-in-views-design.md` (Revision 1, R7-R9).

Run from the repo root (Git Bash). Stop at the first failing gate and roll back (step 6).

```bash
PY="C:/Users/abindal/AppData/Local/pypoetry/Cache/virtualenvs/ca-document-manager-UreN34eP-py3.11/Scripts/python.exe"
PID="<ucsf project id>"
# 0. full suite on branch (one Postgres suite at a time)
export PG_TEST_DB=cadocmgr_test
"$PY" -m pytest -q && (cd frontend && npm test && npm run lint && npm run build)
# 1. deployed v2 code in a worktree (branch code would apply migrations 12-14 to the live DB);
#    coverage: history backfill to 0 pending with the v2 code (old-format logs left over are
#    re-read after the deploy by step 4's branch backfill)
ROOT="$PWD"; git worktree add ../cadoc-v2 v2 && cp "$ROOT/.env" ../cadoc-v2/
(cd ../cadoc-v2 && "$PY" -m backend.sync --project "$PID" --backfill-history)   # repeat until exit 0
# 2. baseline BEFORE deploy, same worktree
(cd ../cadoc-v2 && "$PY" -m backend.snapshot_cli take --project "$PID" --out "$ROOT/backups/closed-before.json"); rm ../cadoc-v2/.env
# 3. deploy (migration 12 at startup: pins LEGACY_RECEIVED where none stored, backfills marks); after first sync:
"$PY" -m backend.sync --project "$PID" --mode incremental
"$PY" -m backend.conditions_cli rules --project "$PID" save --out backups/rules-$PID-before.json
"$PY" -m backend.snapshot_cli take --project "$PID" --out backups/closed-dark.json
"$PY" -m backend.snapshot_cli compare backups/closed-before.json backups/closed-dark.json   # expect exit 0 (one-sided new keys = note: lines)
# 4. switch (gate inputs)
"$PY" -m backend.conditions_cli rules --project "$PID" template --out backups/rules-$PID-nya.json
"$PY" -m backend.conditions_cli rules --project "$PID" switch --from backups/rules-$PID-nya.json            # dry run
"$PY" -m backend.conditions_cli rules --project "$PID" switch --from backups/rules-$PID-nya.json --confirm --backup backups/rules-$PID-prev.json
"$PY" -m backend.conditions_cli received-check --project "$PID"
"$PY" -m backend.sync --project "$PID" --backfill-history   # until exit 0
"$PY" -m backend.snapshot_cli take --project "$PID" --out backups/closed-after.json
# 5. gates (all must exit 0; prove: feature differences = note: lines, unexplained = exit 1)
"$PY" -m backend.snapshot_cli gate backups/closed-dark.json backups/closed-after.json
"$PY" -m backend.snapshot_cli reconcile-log --project "$PID" --xlsx "backups/nya-logs/INC 3 - RFI & Submittal Log.xlsx" --sheet RFIs
"$PY" -m backend.snapshot_cli prove --project "$PID" --axis conditions
# 6. rollback (any gate fails; ALWAYS before any redeploy of pre-branch code, see above)
"$PY" -m backend.conditions_cli rules --project "$PID" switch --from backups/rules-$PID-prev.json --confirm
"$PY" -m backend.conditions_cli received-check --project "$PID"
```

Notes:
- Step 3 deploy = push to `v2` (Azure). Only after steps 0-2 pass; the dark deploy keeps every
  existing project's received rule (migration 12 pins `LEGACY_RECEIVED` where none is stored).
  Steps 1-2 run from the `../cadoc-v2` worktree so the live DB is not migrated before the
  deploy (the baseline is the unmigrated DB; old v2 keeps writing rows it understands).
- `rules switch` takes the project's sync lock (waits up to 30 min; exit 1 = lock never came free,
  nothing written; rerun). Exit 2 = unknown project, not in conditions mode, or invalid file.
- `gate` checks, per shared INC view, group 1 after = group 1 before + only the RFIs where NYA is a
  co-reviewer now (listed by number); a move explained by a changed "Received by NYA" date is a
  `note:` line, and so is an addition NYA first had (first sighting, else received date) after
  the before snapshot's `takenAt` ("arrived after the before-snapshot": a genuine arrival between
  the snapshots). A removal is a `note:` too when the after snapshot lists the RFI in another
  group of that view and ACC updated it after `takenAt` ("changed in ACC after the
  before-snapshot; now Open, with others / Closed", e.g. NYA answered it in between); an after
  snapshot without `accUpdated` (older code) excuses none. A before snapshot without `takenAt` (taken by older code) excuses no arrival:
  retake `closed-dark.json` with the current code. Coverage: unread history fails. Void and
  private RFIs (ACC 403 "no view permission on rfi", marked history-inaccessible by the
  sync/backfill) are ignored (spec Revision 2): in no group, never counted, never a failure; a
  before RFI that is now void or private is a `note:` ("void or private: ignored").
  Any other difference = exit 1 = roll back.
- `--backfill-history` also reads, by id, stored unread RFIs ACC's search omits (never void
  ones; up to 100 per run, the rest count as pending), and marks RFIs ACC refuses as not visible
  instead of failing on them, so it reaches exit 0 with such RFIs present.
- `reconcile-log`: every RFI number in NYA's Excel log is in the All group or explained (not in
  ACC / never with the NYA account / void or private); anything unexplained = exit 1 = roll
  back. "Never with the
  NYA account" needs proof: a current stored activity log where the received rule matches
  nothing, and the rule does not hold on current data. An unread or stale log, or an unmarked
  row the rule matches (a broken mark), is unexplained, so run step 4's backfill to exit 0
  first.
- Rollback restores the previous scope and received rule (versioned, audited). Code rollback:
  rules first (step 6), then redeploy; never the other way round. NYA marks stay
  (sticky by design); a narrower rule never removes RFIs NYA took part in.
- When done (passed or rolled back): `git worktree remove ../cadoc-v2`.
