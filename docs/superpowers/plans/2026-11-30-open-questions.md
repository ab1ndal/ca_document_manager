# Open questions for the user — multi-project build (feat/v2-sync)

Running list, newest at the bottom of each section. The build keeps going while these are open;
answers change later work, not what's already committed.

## Needs your go-ahead

1. **Register UCSF on the real database** as project "19361 - UCSF HDH" (id = its existing ACC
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

5. `scripts/import_upstash_config.py` (the one-off v1 → v2 config import) still reads
   `ACC_PROJECT_ID`. Is it still needed, or can it be retired now that v2 config is imported?
6. `npm run lint` fails on a pre-existing error in `frontend/tailwind.config.js` (`require` not
   defined). OK to fix it as a small separate commit?
