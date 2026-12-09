# View label presets: adopt, check, roll back

Operator notes for moving each project's setup-built increment views from the stored 73-leaf
condition rule to a label preset (plan `docs/superpowers/plans/2026-12-08-edit-views-simplify.md`,
feedback #19). Code: `backend/conditions/presets.py` (`LabelRule`, `compile_label`,
`expand_label`, `match_label`), `backend/conditions/engine.py` (`compile_base`, the shadow),
`backend/conditions_cli.py` (`presets adopt|expand`).

A preset changes no placement: the golden proof (plan task 3) showed 0 differences in bucket,
signature and decision state over 6,615 real RFIs. Shared Accept / Reject decisions keep their
signatures, so none goes stale.

## 0. Before you start

- The release that reads presets (2.4.0 or later) must be **live first**. An older build can't
  compile a preset: its views would empty. Adopt only after that deploy.
- Live database only with the user's OK, through `ENV_FILE=.env.production PG_ALLOW_REMOTE=1`,
  from a worktree of the deployed `main` (never a branch whose migrations live lacks).
- Practise on the local copy first (`cadocmgr_dev`, `scripts/local_db_refresh.py`).
- Pick a quiet time: adoption moves `view_generation` once, so every group rebuilds on the next
  request (one-off; the pre-warm catches up).

Below, `E="ENV_FILE=.env.production PG_ALLOW_REMOTE=1"` stands for that prefix on live.

## 1. Dry run (writes nothing)

```bash
$E poetry run python -m backend.conditions_cli presets adopt --project <id>
```

Lists each view: `-> preset` (its rule is exactly a setup-built one) or "stays custom (edited by
hand)". A view without a base rule ("All RFIs", "All submittals") is not listed as due. Check
the count matches the increment views you expect (UCSF: 6). A hand-edited view staying custom is
correct; it keeps working exactly as before.

## 2. Snapshot before

```bash
$E poetry run python -m backend.snapshot_cli take --project <id> --out backups/presets-<id>-before.json
```

## 3. Adopt (per project, with the user's OK)

```bash
$E poetry run python -m backend.conditions_cli presets adopt --project <id> --confirm --by <upn>
```

Runs under the project's sync lock (exit 1 if it never comes free: run again), writes all due
views in one transaction (`view_updated` per shared view + one `view_rules_to_presets` audit).
Exit 1 also when a view changed meanwhile: nothing written, run again.

## 4. Snapshot after, compare

```bash
$E poetry run python -m backend.snapshot_cli take --project <id> --out backups/presets-<id>-after.json
poetry run python -m backend.snapshot_cli compare backups/presets-<id>-before.json backups/presets-<id>-after.json
poetry run python -m backend.snapshot_cli moves backups/presets-<id>-before.json backups/presets-<id>-after.json
```

Expected: `compare` exit 0 (identical) and `moves` lists no RFI (even the default allowed `review->items` must be empty here). A sync that ran between the two
snapshots can move RFIs for real (ACC changed them): check those by number against ACC before
calling it a difference. Also check in the app: the INC views read "RFIs labelled INC n in ..."
under "What this view lists", and the Needs review counts are as before.

## 5. Watch the shadow (one release)

For one release the old expansion runs beside each preset. Any difference logs a WARNING
`label_rule_mismatch` (view id, RFI id, both buckets / signatures; ids only, at most 5 per view
per 5 minutes; results always come from the preset). Search the App Service logs (see
`docs/runbooks/observability.md`) for `label_rule_mismatch` daily.

- None for one full release: remove the shadow (the expansion path in `engine.compile_base`)
  in the next release. Keep `expand_label` itself: `presets expand` and "Edit as custom
  conditions" use it.
- Any line: stop adopting further projects, note the RFI numbers, and compare the RFI by hand
  (title, type, label field, question). Roll back the project (section 6) if a view lists
  something wrong.

## 6. Roll back

```bash
$E poetry run python -m backend.conditions_cli presets expand --project <id>            # dry run
$E poetry run python -m backend.conditions_cli presets expand --project <id> --confirm --by <upn>
```

Writes each preset back as condition data byte-identical to the old builders (audited
`view_rules_expanded`). **Rollback step 1 before deploying an older build**: run `expand` on
every project that adopted, then deploy. Take a snapshot after and `compare` it with the
before snapshot of section 2 (exit 0). Exit 1 on a preset that can't be expanded (e.g. a tag set
range too wide for one condition rule): that view must be fixed by hand (narrow the range or
make it custom) before an older build can serve it.

## 7. Tag set changes after adoption

A Tags save (range, word or misspellings) now previews first: when RFIs would move, the save
answers "N RFIs would move in M views" with the RFI numbers and saves only on confirm (audited
with the counts). Widening a range (e.g. INC 1-6 to 1-7) moves nothing for preset views.
