# Open questions for the user — multi-project build (feat/v2-sync)

Running list, newest at the bottom of each section. The build keeps going while these are open;
answers change later work, not what's already committed.

## Needs your go-ahead

1. ~~**Register UCSF on the real database**~~ — done 2026-11-30 (your go). Registered in
   `cadocmgr_dev` (the only v2 database until the Azure deployment creates `cadocmgr`); no data
   rows changed; snapshot identical except RFI 05937, a genuinely new RFI synced after the baseline.
   Original note: **Register UCSF on the real database** as project "19361 - UCSF HDH" (id = its existing ACC
   project id). Reversible (`unregister-existing`), changes no data rows, reuses the current ACC
   connection. Dry run first:
   `poetry run python -m backend.projects_cli register-existing --name "19361 - UCSF HDH" --seed-people backups/seed-people.json --by abindal@nyase.com --dry-run`
   Until you say go, the app keeps running UCSF through the old single-connection fallback, and the
   "UCSF unchanged" snapshot comparisons wait.

## Decisions I made that you may want to change

2. Sync, import and snapshot commands now need `--project <id>` (no more implicit project).
3. Before UCSF is registered, the OAuth callback (Reconnect ACC) always connects UCSF, whatever
   project started it. Fixed properly in Task 9.
4. `unregister-existing` leaves the seeded people names and audit entries in place (harmless;
   names only fill gaps).

## Questions

5. **Answered:** retire it (configs verified ported: UCSF has INC 2, INC 3, Custom Search in v2). Queued as a chore after Task 5. Original: `scripts/import_upstash_config.py` (the one-off v1 → v2 config import) still reads
   `ACC_PROJECT_ID`. Is it still needed, or can it be retired now that v2 config is imported?
6. **Answered:** fix the existing lint errors — queued as a chore after Task 5. Original: `npm run lint` fails on a pre-existing error in `frontend/tailwind.config.js` (`require` not
   defined). OK to fix it as a small separate commit?

7. **Answered:** both private and shared saved views; anyone can create either; increments are effectively shared views. Original: **Saved views from Custom Search (piece 3).** You said users can extend "Custom Search" into
   new saved views. Planned: "Save as view" turns the current search/conditions into a named view
   next to the project's base filters. Who should see a saved view — only the person who made it,
   everyone on the project, or the creator chooses (private / shared)? And may Staff create shared
   ones, or only PMs/Admins?
