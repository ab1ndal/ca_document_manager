# Command-line tools

Short index. The full options, exit codes and caveats are in
[`CLAUDE.md`, "Projects, setup and CLIs"](../CLAUDE.md#projects-setup-and-clis); that section is
the source of truth.

Run every command from the repo root (`poetry run python -m ...`). Most read or write the database
named in `.env` (by default the live `cadocmgr`) and migrate it on open: run them from a worktree
of the **deployed** `v2` code unless a runbook says otherwise.

| Command | What it does | Touches |
|---|---|---|
| `backend.sync --project <id> --mode incremental\|full` | manual sync | DB + ACC |
| `backend.sync --project <id> --backfill-attachments` | re-read attachment folders/records; rerun until exit 0 | DB + ACC |
| `backend.sync --project <id> --backfill-history` | read activity logs + comments not yet current; rerun until exit 0 | DB + ACC |
| `backend.snapshot_cli take / compare / prove / gate / moves / reconcile-log` | per-view snapshots and rollout gates (before/after proofs) | DB only |
| `backend.conditions_cli migrate-legacy / received-check / mode` | condition builder migration and mode switch | DB (+ ACC with `--live`) |
| `backend.conditions_cli rules save / template / switch` | save, template and switch scope + received rule (writes only with `--confirm`) | DB only |
| `backend.conditions_cli inc-rule --project <id> [--confirm]` | bring INC views to the current increment rule | DB only |
| `backend.catalog_cli seed-legacy / discover / names-from-history` | field catalog names | DB (+ ACC for `names-from-history`) |
| `backend.tokens_cli genkey / reseal [--dry-run]` | new `TOKEN_ENC_KEYS` key; re-encrypt stored ACC tokens | DB only |
| `backend.projects_cli register-existing / unregister-existing` | register the pre-projects project | DB only |
| `backend.people_cli firm-refresh [--csv] / graph-check / firm-review-export / firm-review / firm-list / firm-status / import / reserve-from-audit` | the NYA list (Entra or users CSV, offline prune, statuses) and a project's people from a file (writes only with `--confirm`) | DB (+ Microsoft Graph for `firm-refresh` without `--csv` and `graph-check`) |

Exit codes, in general: 0 = done, 1 = run again or a check failed, 2 = refused (unknown project,
wrong mode, invalid input).

Runbooks that use them: [restore](runbooks/restore.md), [rollback](runbooks/rollback.md),
[closed-RFIs rollout](runbooks/2026-12-02-closed-rfis-rollout.md),
[NYA list](runbooks/firm-directory.md), key rotation in
[deploy/azure.md](deploy/azure.md#rotating-token_enc_keys).
