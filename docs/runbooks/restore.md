# Restore the database

Operator only. Two ways back: Azure point-in-time restore (PITR) of the whole server, or
`pg_restore` of a manual dump. Both restore into a **new** server or database first; the live
`cadocmgr` is replaced only in the switch-over (part 4), after the copy is checked.

Last drill: **never**. Run the drill (part 5) once and record the date here.

## What we have (check before relying on it)

| Item | Value |
|---|---|
| Server | `nya-codesearch-cus` (Azure Database for PostgreSQL flexible server, RG `projectfinder`), shared with codesearch |
| Database / owner role | `cadocmgr` / `cadocmgr_owner` |
| PITR retention | 7 days (check: an assessor saw 7 days; `az postgres flexible-server show -g projectfinder -n nya-codesearch-cus --query backup`) |
| Geo-redundant backup | off (check: same command). A region outage = restore from a manual dump only |
| Storage auto-grow | off, 32 GB (check: `--query storage`). A full disk stops writes on every database on the server |
| Key Vault purge protection | off (check: `az keyvault show -n nya-cadocmgr-kv --query properties.enablePurgeProtection`). A deleted vault or `token-enc-keys` secret can be purged for good; keep an offline copy of the keys (part 3) |

PITR restores the **whole server** (all databases, codesearch too) to a new server. It never
overwrites the source server.

## Rules

- A restored copy is a frozen past. **Never** start the API, a sync or any CLI that talks to ACC
  against it: it would refresh the stored ACC tokens, and APS rotates refresh tokens, so the
  live project would lose its connection. Only DB-only CLIs (`snapshot_cli take/compare`).
- Run CLIs from a worktree of the **deployed** `v2` code (`open_store` migrates the database it
  opens; branch code would apply migrations the live code does not have).
- Dumps hold personal data and sealed ACC tokens: see `docs/privacy.md` (Backups).
- Times are UTC.

Shell setup used below (Git Bash; prefix `az` calls that take resource ids with
`MSYS_NO_PATHCONV=1`):

```bash
RG=projectfinder
SRC=nya-codesearch-cus
export PGHOST=$SRC.postgres.database.azure.com PGSSLMODE=require PGUSER="<your upn>"
export PGPASSWORD=$(az account get-access-token --resource-type oss-rdbms --query accessToken -o tsv)
```

The token lasts about an hour; re-export `PGPASSWORD` when `psql` / `pg_dump` say
"password authentication failed".

## 1. Take a manual dump (before risky work, and for the drill)

```bash
pg_dump -Fc -d cadocmgr -f "<secure folder>/cadocmgr-$(date -u +%Y%m%dT%H%MZ).dump"
pg_restore -l "<file>.dump" | head      # readable = good
```

Use the same `pg_dump` major version as the server or newer (check: server version,
`az postgres flexible-server show -g $RG -n $SRC --query version`).

## 2a. Restore from PITR (to a new server)

1. Pick the restore time (UTC), just before the damage. `audit_log.at` and the App Service log
   stream help.
2. Restore:
   ```bash
   az postgres flexible-server restore -g $RG -n cadocmgr-restore-<yyyymmdd> \
     --source-server $SRC --restore-time "2026-12-03T13:10:00Z"
   ```
   Takes minutes to an hour (check: time it in the drill).
3. On the new server: set yourself as Entra admin if it is not carried over (check), and open its
   firewall to your IP (`az postgres flexible-server firewall-rule create ...`).
4. Point the shell at it: `export PGHOST=cadocmgr-restore-<yyyymmdd>.postgres.database.azure.com`.
   The restored database is still called `cadocmgr`.
5. Go to part 3 (verify).

## 2b. Restore a manual dump into a scratch database

Scratch database on the live server (or on a restored / test server):

```bash
psql -d postgres -c "CREATE DATABASE cadocmgr_restore"
pg_restore --no-owner --role=cadocmgr_owner -d cadocmgr_restore "<file>.dump"
psql -d cadocmgr_restore -c "SELECT max(version) FROM schema_migrations"
```

The `GRANT CONNECT, TEMP ON DATABASE` / `ALTER ROLE ... IN DATABASE ... SET role` lines of
`docs/deploy/azure.md` (Postgres section) must be repeated for the new database name before the
API can use it.

## 3. Verify with snapshots

Snapshots read the DB only. Take one of the live DB and one of the copy, then compare.

```bash
cd <worktree of deployed v2>
PID=<project id>
python -m backend.snapshot_cli take --project $PID --out backups/live.json
PG_HOST=<copy host> PG_DB=<cadocmgr or cadocmgr_restore> \
  python -m backend.snapshot_cli take --project $PID --out backups/restored.json
python -m backend.snapshot_cli compare backups/live.json backups/restored.json
```

- Dump restore taken minutes after the dump: expect exit 0.
- PITR to an earlier time: differences are expected for RFIs changed after the restore time;
  check they are only those.
- The copy needs the same `TOKEN_ENC_KEYS` as production in the shell's `.env` (the snapshot
  opens the store; it does not decrypt tokens but settings refuse to start without keys).
- Repeat for every project (`psql -c "SELECT id FROM projects"`).

## 4. Switch-over (only when the live DB is lost or damaged)

1. Tell the users; the app will be down for a few minutes.
2. Stop the API so nothing writes: `az webapp stop -g $RG -n nya-cadocmgr-api`. Stop any local
   dev API too (it shares the database).
3. Take a dump of the damaged `cadocmgr` (part 1) for later analysis.
4. Choose one:
   - **Same server, new database** (PITR: dump `cadocmgr` from the restored server, then part 2b
     into the live server): set the app setting
     `az webapp config appsettings set -g $RG -n nya-cadocmgr-api --settings PG_DB=cadocmgr_restore`
     and the same `PG_DB` in your local `.env`. Or rename (no connections allowed):
     `ALTER DATABASE cadocmgr RENAME TO cadocmgr_broken; ALTER DATABASE cadocmgr_restore RENAME TO cadocmgr;`
   - **Restored server**: set `PG_HOST` to it. First repeat the Postgres steps of
     `docs/deploy/azure.md` there (managed identity principal `pgaadauth_create_principal`,
     firewall for the web app's outbound IPs, owner role grants; check which survive a PITR).
     Remember the restored server holds codesearch's databases too.
5. Tokens: keep the **same `TOKEN_ENC_KEYS`** (they decrypt the restored rows). Do not generate
   new keys for a restore.
6. Start: `az webapp start -g $RG -n nya-cadocmgr-api`. `/api/health` must say `"db": true`.
7. ACC connections: tokens in a past copy may already have been rotated by APS. If a project
   shows "disconnected" or sync errors with 401, an Admin reconnects ACC on the project's setup
   page. The next syncs catch up the RFIs changed since the restore time (run a full sync:
   `python -m backend.sync --project <id> --mode full`, from the deployed code).
8. Decisions, rules and member changes made after the restore time are lost. List them from the
   damaged copy's `audit_log` (`at > <restore time>`) and redo them by hand.
9. Drop the scratch server / database once all is well (a restored server costs money every day).

## 5. Drill checklist (once, then after big schema changes)

- [ ] Run the "What we have" checks; replace each "(check: ...)" with the answer.
- [ ] Manual dump of `cadocmgr` (part 1); note its size and time.
- [ ] Restore it into `cadocmgr_restore` (part 2b); note the time.
- [ ] Snapshot compare for each project (part 3): exit 0.
- [ ] PITR to a new server at a time 1 hour ago (part 2a); note the time it took.
- [ ] Snapshot compare against it: only RFIs changed in the last hour differ.
- [ ] Confirm nothing ran against the copies except psql and `snapshot_cli`.
- [ ] Drop `cadocmgr_restore` and the restored server.
- [ ] Store the dump per `docs/privacy.md` or delete it.
- [ ] Update "Last drill" at the top with the date and the measured times.
