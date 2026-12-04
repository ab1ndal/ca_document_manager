# Roll back a deploy

Operator only. The API runs on one B1 instance with no deployment slots: every deploy, and every
rollback, restarts it (a minute or two of errors, then cold caches). The database is never rolled
back by a code rollback; for data see `docs/runbooks/restore.md`.

## When NOT to roll back

- **A rollout gate failed** (snapshot `gate`, `moves`, `prove`, `reconcile-log`, a runbook check):
  do not roll back on your own. Find the root cause and fix forward, unless the user asks for a
  rollback.
- **Stored rules or modes were switched** (e.g. `conditions_cli rules switch`, `mode`): older code
  may misread them. Undo the data change first, with the new code still deployed, as the feature's
  runbook says (for closed RFIs: `docs/runbooks/2026-12-02-closed-rfis-rollout.md`, "Code
  rollback rule" and step 6). Then roll back the code.
- **The bug is small and the fix is clear**: a fix-forward push is the same restart as a rollback.

Roll back when production is broken for users (sign-in, views, syncs) and no quick fix exists.

## Why an older build can run on the newer schema

Migrations run at API startup and are **expand-only**: a release only adds tables, columns
(nullable or with a default) and indexes. It never drops, renames or retypes anything the
previous release reads. Old code applies only the migrations it knows and ignores newer
`schema_migrations` rows, so it starts fine on the newer schema.

Keep it that way: removing or renaming a column takes two releases (first stop reading it, ship;
then drop it in a later migration). A release that breaks this rule must say so in its plan, and
then it cannot be rolled back by redeploying code.

## API (App Service `nya-cadocmgr-api`, RG `projectfinder`)

Find the last good commit: `git log --oneline origin/v2`, or the GitHub Actions run history of
"v2 API". `/api/health` shows the running build as version `+<first 12 chars of the sha>`.

Pick one way (fastest first):

### A. Revert on `main` (preferred: history stays honest, CI tests it)

```bash
git switch -c revert-<bad sha> origin/main
git revert --no-edit <bad sha>        # or <bad sha>^..<last bad sha> for a range
git push -u origin HEAD && gh pr create --base main --fill   # merging it = test + deploy
```

About as slow as a normal deploy (tests + package + health wait).

### B. Re-run an older workflow run

GitHub > Actions > "v2 API" > the run of the last good commit > **Re-run all jobs**. A re-run
builds and tests that run's commit again and deploys it. Then the next merge to `main` deploys the
newest code again, so push the fix (or a revert) before anything else lands.
(check: whether the `production` environment's branch rule allows re-running an old run.)

### C. Deploy the old package by hand (artifact kept 7 days)

```bash
gh run list --workflow "v2 API" --branch main --limit 20      # find the good run id
gh run download <run id> -n api-package -D <empty folder>
az webapp deploy -g projectfinder -n nya-cadocmgr-api \
  --src-path <empty folder>/api.zip --type zip --clean true
```

Needs an `az login` with deploy rights on the web app. Older than 7 days: use A or B.

### Verify

1. `curl -s https://nya-cadocmgr-api.azurewebsites.net/api/health` -> HTTP 200, `"db": true`, version
   `+<good sha12>` (the old container answers until the new one is up; wait for the version).
2. App Service > Log stream: no settings or migration errors.
3. Open a project in the app: views load, "last sync" moves on the next scheduled sync.

## Frontend (Static Web App `nya-cadocmgr-web`)

The Free tier keeps no deployment history to switch back to (check: SWA portal "Deployment
history" / "Environments"). Ways back:

1. **Revert** the frontend commit on `main` (PR, merge) (the "v2 frontend" workflow builds and deploys).
2. **Re-run** the last good "v2 frontend" run (Actions > run > Re-run all jobs).

Users get the old build on their next page load (`index.html` is `no-cache`). If the API changed
its responses in the same release, roll back the API and the frontend together, API first.

## After a rollback

- Write what happened and the bad SHA in `docs/TODO.md`.
- Fix on a branch from the latest integration branch; deploy the fix as a normal release.
