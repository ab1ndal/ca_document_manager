# Projects, Roles and Admin Setup Implementation Plan (rev 2 — hardened)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the single-project app into a multi-project one: projects with per-project ACC connections, per-project PM/Staff roles, firm-wide Admin/Principal from settings, an admin setup page — with UCSF registered in place as the first project and provably unchanged.

**Architecture:** New tables (`projects`, `project_members`, `audit_log`) behind the existing `Store` protocol (Postgres + in-memory fake, one contract suite). The existing connection tables (`acc_credentials`, `acc_identity`) are **ported in place** to one row per project; connection/OAuth store methods gain a `project_id`. UCSF is **registered, not moved**: its project id is its existing ACC project id (already the `project_id` of every stored row), and today's `global` connection row is relabeled to that id — zero data rows change, same tokens, no re-sign-in (Task 4). The app runs single-project against that project until the registry and project-scoped routes replace it (Task 8). A `ProjectRegistry` builds the ACC client, `ViewService` and `RefreshCoordinator` per project; one non-blocking `Scheduler` starts each syncable project's sync. Frontend: project-scoped API wrapper, project-keyed caches, header switcher (`?project=`), setup page (`?page=setup`).

**Tech Stack:** Python 3.11, FastAPI, psycopg 3 / Postgres, pytest; React 19, Vite, Tailwind 4, shadcn/ui, vitest.

**Spec:** `docs/superpowers/specs/2026-11-30-projects-roles-setup-design.md` (parent: `2026-11-30-multi-project-platform-overview.md`)

**Rev 2:** hardened after an independent plan review (8 blockers, 12 major, 12 minor — all addressed below) and the user's requirement "ensure UCSF remains functional".
**Rev 3 (user):** port from the current version instead of migrating data; reuse the existing connection. Adopt/move/backup/undo removed; UCSF registered in place.

## Global Constraints

- **UCSF stays functional.** v1 (Render/Vercel) is never touched. Local v2 UCSF: a baseline snapshot is taken first (Task 0) and compared — must be identical — after Task 4 (registration), Task 8 (routes/registry) and Task 12 (final). The full backend + frontend suites pass at every commit.
- **Port, don't migrate.** No stored RFI/decision/config/people/sync row is rewritten. UCSF's project id = its existing ACC project id (36-char lower-case UUID; satisfies the id rule). The existing connection (tokens + identity) is reused in place — never copied, never re-signed-in. All projects share the one APS app (`APS_CLIENT_ID`/`SECRET`/`REDIRECT_URI`).
- No project-specific data in code: no project names, ACC ids, people or emails in source. UCSF is registered by a CLI whose name is an argument (id comes from `ACC_PROJECT_ID`); `SEED_PEOPLE` becomes UCSF `people` rows (source `seed`) at registration and is deleted from code (Task 4).
- Platform usernames/passwords are never stored; only OAuth tokens + the platform account's id/name/email. ACC OAuth `SCOPES` stay exactly `"data:read account:read offline_access"` (changing them breaks refresh of the reused UCSF token with `invalid_scope`).
- Firm-wide roles: settings `FIRM_ADMINS`, `FIRM_PRINCIPALS` — comma-separated emails, lower-cased, matched against the Entra **`preferred_username` and `upn`** claims only (the `email` claim is mutable/unverified and is not used for authorization). Guest accounts are rejected (`acct == 1` or `#EXT#` in `upn`/`preferred_username`). No UI for firm roles.
- Entra app roles are no longer required or read; any member account of the NYA tenant with scope `access_as_user` signs in.
- Project roles in DB: `pm`, `staff`. Statuses: `setup`, `active`, `archived`. Connector: `acc`.
- Project id: `^[a-z0-9][a-z0-9-]{1,39}$` (internal, opaque; the ACC id lives in `connector_settings.project_id`).
- Access matrix: Admin → all actions. Principal-assigned and PM → `view, export, decide, edit_rules, manage_members, edit_settings`. Principal-unassigned → `view, export`. Staff → `view, export, decide, edit_rules`. Others → none. `connect`, `manage_project`, `create_project` → Admin only. **Archived project → only Admin passes; everyone else gets 404.**
- Every project-scoped endpoint checks access server-side: unknown (or archived for non-admin) → 404; known but not allowed → 403.
- A project syncs when status ∈ {setup, active}, `connector_settings.project_id` set, connection `connected` and `user_id` set. Syncs run concurrently up to `MAX_CONCURRENT_SYNCS = 2`; one project's failure or slowness never delays another's start; failing projects back off (1, 2, 4 … capped at 8 ticks).
- Platform project is locked once a project has any `rfis` row or any `sync_state` row (change → 409 `platform_project_locked`); check-and-set is one store call.
- Every member, connection, project and platform-project change writes `audit_log` (`by` = acting user's upn; callback uses the upn stored with the OAuth state; automatic disconnects use `"system"`).
- `/api/health` stays unauthenticated and **aggregate-only** (keeps today's top-level keys, computed across projects); per-project detail at Admin-only `GET /api/admin/health`.
- Download-zip only serves the `virtualFolderUrn` of an RFI stored in the requested project; anything else → 404.
- Browser caches (views, lookups, attribute catalog, increments) are keyed by project id; all `cadm:` keys are cleared on logout.
- CORS `allow_methods`: `GET, POST, PUT, PATCH, DELETE, OPTIONS`.
- v2 is not deployed: old single-project routes are removed in Task 8, not aliased. `/api/me`, `/api/health`, `/api/acc/connect/start`, `/callback` stay global.
- `ACC_PROJECT_ID` is read only by the `register-existing` CLI and by the interim single-project wiring (Tasks 4–7); Task 8 removes the interim read.
- Token encryption at rest: deferred (tokens in Postgres that only accepts Entra-authenticated connections); revisit at Azure deployment.
- UI copy: no raw ids. Empty state exactly: "You're not on any projects yet — ask an Admin or your PM." Setup-status project: "Setup incomplete — an Admin is still setting up this project."
- Commit after every task (user asked for frequent commits); conventional-commit subjects; new dataclass/settings fields go **last with defaults** so existing constructors keep working.

## Review Focus

1. Alias UPN vs typed email — matched on `preferred_username`/`upn`; guests rejected. Pinned in Tasks 1 and 3.
2. Staff calling admin endpoints directly — 403. Pinned in Task 9.
3. Guessing another project's id; archived projects — 404/403, never data. Pinned in Task 8.
4. OAuth state for project A completing while B is open — tokens land on A only; B's pending state survives. Pinned in Tasks 4 and 9.
5. One project's expired connection or long full sync during a scheduler tick — others start on time. Pinned in Task 7.

---

## File Structure

| File | Responsibility |
|---|---|
| `backend/snapshot_cli.py` (create) | Baseline/compare snapshot of all views (UCSF safety net) |
| `backend/settings.py`, `backend/auth.py` (modify) | Firm lists; `User.emails/is_principal`; guest rejection |
| `backend/access.py` (create) | Pure access policy |
| `backend/db.py` (modify) | Migration 4 (new tables; connection tables ported to per-project) |
| `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py` (modify) | Projects, members, audit, per-project connections, register-existing |
| `backend/projects_cli.py` (create) | `register-existing`, `unregister-existing` |
| `backend/acc/client.py` (modify) | Per-project client; connect without project; `identify`, hubs/projects |
| `backend/sync.py`, `backend/import_acc_export.py`, `backend/lookups.py` (modify) | `--project` for CLIs; no `SEED_PEOPLE` |
| `backend/projects.py` (create) | `ProjectRuntime`, `ProjectRegistry` |
| `backend/app.py` (modify) | Scheduler, routes, admin routes, callback, CORS, health |
| `frontend/src/lib/api.js`, `lib/projects.js`, `lib/setup.js`, caches (`viewCache.js`, `lookups.js`, `fieldTypes.js`) | API wrapper, pure helpers, project-keyed caches |
| `frontend/src/App.jsx`, `pages/*`, `components/ProjectSwitcher.jsx`, `components/setup/*` | Switcher, empty state, setup page |

---

### Task 0: Baseline snapshot of UCSF (safety net)

**Files:**
- Create: `backend/snapshot_cli.py`
- Test: `tests/test_snapshot_cli.py`

**Interfaces:**
- Produces: `snapshot(views_service, user) -> dict` — for each view in `("INC 1".."INC 6", "Custom Search")` with the saved increment search terms: `{view: {"items": sorted ids, "review": sorted ids, "rejected": sorted ids, "flags": {id: [keys]}, "counts": {...}}}` (excludes timestamps/durations).
- CLI: `python -m backend.snapshot_cli take --out backups/snapshot-<label>.json [--project <id>]` and `compare <a.json> <b.json>` (exit 0 identical, 1 with a per-view diff listing ids added/removed).
- Works against the current single-project app in this task; gains `--project` in Task 4.

- [ ] **Step 1: Write failing tests**: `test_snapshot_excludes_volatile_fields`, `test_compare_identical_exit_0`, `test_compare_reports_added_and_removed_ids` (using `InMemoryStore` + `ViewService`).
- [ ] **Step 2: Run** `poetry run pytest tests/test_snapshot_cli.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS. Then take the real baseline: `poetry run python -m backend.snapshot_cli take --out backups/snapshot-baseline.json` (backups/ is gitignored) and report the per-view counts to the user.
- [ ] **Step 5: Commit** `feat: view snapshot CLI (baseline/compare) to prove UCSF unchanged`

### Task 1: Firm-wide roles in settings and auth

**Files:**
- Modify: `backend/settings.py`, `backend/auth.py`, `backend/app.py` (validator construction)
- Test: `tests/test_auth.py`, `tests/test_contracts.py` (settings tests live here, lines ~84–113), update constructors in `tests/test_app.py`, `tests/test_views.py`, `tests/test_acc_client.py`, `tests/live/test_live.py`

**Interfaces:**
- Produces: `Settings.firm_admins: frozenset[str] = frozenset()`, `Settings.firm_principals: frozenset[str] = frozenset()` (last, defaulted); `Settings.project_id: str | None` (no longer required).
- Produces: `User(oid, upn, name, is_admin=False, emails: frozenset[str] = frozenset(), is_principal=False)` — field order keeps `is_admin` 4th so existing positional constructions still work.
- Produces: `user_emails(claims) -> frozenset[str]` (lower-cased, stripped `preferred_username`, `upn`; blanks dropped); `is_guest(claims) -> bool` (`acct == 1` or `#ext#` in either value, case-insensitive).
- `TokenValidator(tenant_id, audience, jwks_client=None, *, firm_admins=frozenset(), firm_principals=frozenset())`; guests → `Forbidden`.

- [ ] **Step 1: Write failing tests**: `test_any_tenant_member_signs_in_without_app_roles`, `test_firm_admin_matched_by_preferred_username_or_upn`, `test_email_claim_not_used_for_roles` (only `email` matches → not admin), `test_guest_rejected` (`acct=1`; and `upn="x_y.com#EXT#@nyase.onmicrosoft.com"`), `test_firm_principal`, `test_user_emails_lowercases_and_drops_blanks`; in `test_contracts.py`: `test_settings_parse_firm_lists` (`" A@x.com, b@x.com ,"` → `{"a@x.com","b@x.com"}`), `test_settings_project_id_optional`. Update tests asserting Forbidden-without-roles.
- [ ] **Step 2: Run** `poetry run pytest tests/test_auth.py tests/test_contracts.py -q` — new tests FAIL.
- [ ] **Step 3: Implement.** Dev-mode user: `User("dev", "dev@localhost", "Dev", True, frozenset({"dev@localhost"}), False)`.
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(auth): firm-wide Admin/Principal from settings; no Entra app roles; reject guests`

### Task 2: Access policy

**Files:**
- Create: `backend/access.py`
- Test: `tests/test_access.py`

**Interfaces:**
- Produces: `ACTIONS = ("view","export","decide","edit_rules","manage_members","edit_settings","connect","manage_project","create_project")`; `@dataclass(frozen=True) class Access: role: str | None; assigned: bool`; `resolve_access(user, member_role: str | None, project_status: str) -> Access | None` (`None` = treat as not found: archived and not admin); `allowed(access, action) -> bool` (unknown action → `ValueError`); `permissions(access) -> list[str]` (ACTIONS order).

- [ ] **Step 1: Write failing tests**: parametrized `test_matrix` over every role/assigned/action from Global Constraints; `test_archived_hidden_from_non_admin` (pm on archived → `None`; admin → full); `test_unknown_action_raises`; `test_principal_member_is_assigned`; `test_no_role_no_membership_has_nothing`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(access): project access policy (admin/principal/pm/staff, archived)`

### Task 3: Migration 4 and project/member/audit store methods

**Files:**
- Modify: `backend/db.py`, `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`
- Test: `tests/test_store_contract.py`

**Interfaces (Store protocol, both stores; `by` = upn; unknown project → `KeyError` in both stores, never a raw FK error):**
- `create_project(project_id, name, connector, by) -> dict` — status `setup`, `connector_settings={}`, `item_kinds=["rfi"]`, `scope={"kind": "assigned_to_connection", "statuses": list(OPEN_STATUSES)}`; bad id/connector or duplicate → `ValueError`; audit `project_created`.
- `get_project(project_id) -> dict | None`; `list_projects() -> list[dict]` (by name).
- `update_project(project_id, changes: dict, by) -> dict` — keys `name`, `status`, `scope` only (platform project has its own method in Task 9); else `ValueError`; audit `project_updated`.
- `list_members(project_id) -> list[dict]` (`email, name, role, status ("Active"|"Invited"), addedAt, addedBy`) — camelCase API shape, no oid.
- `upsert_member(project_id, email, role, by) -> dict`; `remove_member(project_id, email, by) -> bool` — audits `member_added` / `role_changed` / `member_removed`.
- `member_role(project_id, oid, emails, display_name="") -> str | None` — match `entra_oid == oid`, else `user_key ∈ emails`; on email match fill `entra_oid`/`display_name`.
- `memberships(oid, emails) -> dict[str, str]`.
- `add_audit(project_id | None, by, action, detail) -> None`; `list_audit(project_id, limit=100) -> list[dict]` (newest first).
- Migration 4 SQL (append to `MIGRATIONS`; new tables added to `DATA_TABLES`):

```sql
CREATE TABLE projects (
    id text PRIMARY KEY CHECK (id ~ '^[a-z0-9][a-z0-9-]{1,39}$'),
    name text NOT NULL,
    connector text NOT NULL CHECK (connector IN ('acc')),
    connector_settings jsonb NOT NULL DEFAULT '{}',
    item_kinds jsonb NOT NULL DEFAULT '["rfi"]',
    scope jsonb NOT NULL DEFAULT '{"kind": "assigned_to_connection", "statuses": ["open", "openRev1", "openRev2"]}',
    status text NOT NULL CHECK (status IN ('setup', 'active', 'archived')),
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL
);
CREATE TABLE project_members (
    project_id text NOT NULL REFERENCES projects(id),
    user_key text NOT NULL, entra_oid text, display_name text,
    role text NOT NULL CHECK (role IN ('pm', 'staff')),
    added_at timestamptz NOT NULL, added_by text NOT NULL,
    PRIMARY KEY (project_id, user_key)
);
CREATE INDEX project_members_oid ON project_members (entra_oid);
CREATE TABLE audit_log (
    id bigserial PRIMARY KEY, at timestamptz NOT NULL, by_user text NOT NULL,
    project_id text, action text NOT NULL, detail jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX audit_log_project_at ON audit_log (project_id, at DESC);
-- Port the connection tables in place: one row per project; the existing 'global' row is
-- kept as-is (same tokens) until register-existing relabels it (Task 4).
ALTER TABLE acc_credentials DROP CONSTRAINT acc_credentials_id_check;
ALTER TABLE acc_credentials ALTER COLUMN id DROP DEFAULT;
ALTER TABLE acc_identity DROP CONSTRAINT acc_identity_id_check;
ALTER TABLE acc_identity ALTER COLUMN id DROP DEFAULT;
ALTER TABLE acc_identity ADD COLUMN email text, ADD COLUMN connected_at timestamptz,
    ADD COLUMN connected_by text, ADD COLUMN last_error text;
ALTER TABLE oauth_states ADD COLUMN project_id text, ADD COLUMN admin_upn text;
DELETE FROM oauth_states;
```

  The constraint names above are Postgres defaults; Step 3 confirms them with `\d acc_credentials` / `\d acc_identity` on the live DB before writing the migration. The column stays named `id`; its value is now the project id (`'global'` only until registration).

- [ ] **Step 1: Write failing contract tests**: `test_create_and_get_project`, `test_create_project_rejects_bad_id` (`"UCSF"`, `"a"`, `"-x"`), `test_create_project_duplicate`, `test_update_project_allowed_keys`, `test_unknown_project_raises_keyerror` (upsert_member, update_project), `test_upsert_member_add_then_role_change_audited`, `test_member_role_matches_alias_and_links_oid` (added `"A.B@nyase.com"`; lookup emails `{"a.b@nyase.com","ab@nyase.com"}` → `"pm"`; then oid-only → `"pm"`), `test_list_members_shape_has_no_ids`, `test_memberships`, `test_remove_member`, `test_list_audit_newest_first`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` (once with the live Postgres env set) — PASS.
- [ ] **Step 5: Commit** `feat(store): projects, members and audit log (migration 4)`

### Task 4: Per-project connections (ported in place) + register UCSF

Reuses today's connection rows and data as they are: no row of RFI/decision/config/people/sync data changes.

**Files:**
- Modify: `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`, `backend/acc/client.py` (store calls only), `backend/app.py` (interim wiring), `backend/sync.py` (incl. `_build`/`main`), `backend/views.py`, `backend/lookups.py`, `backend/import_acc_export.py`, `backend/snapshot_cli.py`
- Create: `backend/projects_cli.py`
- Test: `tests/test_store_contract.py`, `tests/test_contracts.py` (~256–316), `tests/test_activity.py`, `tests/test_lookups.py`, `tests/test_acc_client.py`, `tests/test_app.py` (`make()` registers project `P` first), `tests/test_sync.py`, `tests/test_views.py`, `tests/live/test_live.py`, `tests/test_projects_cli.py`

**Interfaces:**
- Store (per project; rows of `acc_credentials`/`acc_identity` keyed by `id = project_id`):
  - `get_credentials(project_id)`, `replace_connection(project_id, access_token, refresh_token, expires_in, user_id, name, *, email="", by="system") -> int`, `clear_connection(project_id, *, by="system") -> int`, `refresh_locked(project_id, stale_version, do_refresh)`, `get_acc_identity(project_id) -> dict | None` (`{user_id, name, email, connected, version, connected_at, connected_by}`), `set_connection_user(project_id, user_id, name, email, by) -> int` (bumps generation). Semantics of the two counters unchanged.
  - `create_oauth_state(project_id, admin_oid, admin_upn) -> (state, nonce)`; `consume_oauth_state(state, nonce) -> tuple[str, str, str] | None` — `(project_id, admin_oid, admin_upn)`; `None` for a null project.
  - `replace_connection`/`clear_connection` delete oauth states **of that project only**; audit `connected`/`disconnected`.
  - RFI upserts compute "assigned to the connected user" from the row's own project: Postgres `_IDENTITY_USER` becomes `(SELECT user_id FROM acc_identity WHERE id = %(pid)s)`; fake keeps identity per project.
  - `register_existing(project_id, name, by, seed_people: dict[str, str]) -> dict` — one transaction: refuse (`ValueError`) if the project already exists or no `'global'` connection/identity row exists **and** no rows exist under `project_id`; create the project (status `active`, `connector_settings={"project_id": project_id}`); `UPDATE acc_credentials SET id = project_id WHERE id = 'global'` and the same for `acc_identity` (tokens untouched); `merge_people(project_id, seed_people, "seed")`; audit `project_registered`; return `{"connectionRelabeled": bool, "seedPeople": n, "rowsUnderProject": {table: count}}` (counts only — nothing rewritten).
  - `unregister_existing(project_id, by) -> None` — relabel the connection back to `'global'` and delete the project row; refuses if the project has members or a second project exists.
- `lookups.py`: `SEED_PEOPLE` and `SEED_VERSION` deleted; `sync.py`: `seed_people` deleted. The current seed names are passed once to `register-existing` from a file the user keeps outside the repo (see CLI).
- `AccClient(settings, store, project_id, platform_project_id)` — all store calls pass `project_id`; RFI/location/data paths use `platform_project_id`.
- Interim wiring (until Task 8): the app uses the project whose id equals `settings.project_id`; if not registered yet it falls back to the `'global'` connection row and today's behaviour, so the app works before and after registration.
- CLIs gain `--project <id>`: `python -m backend.sync --project <id> --mode …`, `python -m backend.import_acc_export --project <id> <file>`, `python -m backend.snapshot_cli take --project <id> …`; live test reads `LIVE_PROJECT`.
- `python -m backend.projects_cli register-existing --name "<name>" [--seed-people <file.json>] [--dry-run]` — id from `ACC_PROJECT_ID`; dry run prints what would happen and the per-table row counts already under that id. `unregister-existing` reverses it.

- [ ] **Step 1: Write failing tests**: `test_connections_isolated_per_project`, `test_oauth_state_per_project` (connecting A keeps B's pending state; null-project state → `None`), `test_candidate_stamp_uses_row_project_identity` (two projects, different connected users), `test_register_existing_relabels_connection_keeps_tokens` (same access/refresh token and versions after), `test_register_existing_changes_no_data_rows` (row counts and content of the 9 data tables identical before/after), `test_register_existing_seeds_people`, `test_register_existing_twice_raises`, `test_unregister_restores_global_row`, `test_interim_app_works_before_and_after_registration`, `test_cli_dry_run_changes_nothing`; update existing identity contract assertions for the new keys.
- [ ] **Step 2: Run** `poetry run pytest -q` — new tests FAIL.
- [ ] **Step 3: Implement.** Before deleting `SEED_PEOPLE`, write its current contents to `backups/seed-people.json` (gitignored) for the registration step.
- [ ] **Step 4: Run** `poetry run pytest -q` (and with the live Postgres env) — PASS.
- [ ] **Step 5: Register UCSF locally (needs the user's OK):** ask the user for the display name; stop the local API; `register-existing --name "<name>" --seed-people backups/seed-people.json --dry-run`, show the output; on the user's go run it; start the API; `snapshot_cli take --project <ACC_PROJECT_ID> --out backups/snapshot-after-register.json`; `compare` with the baseline — must exit 0. If not: `unregister-existing`, report, stop.
- [ ] **Step 6: Commit** `feat: per-project ACC connections ported in place; register existing UCSF project`

### Task 5: Connect without a project; identify after picking it

**Files:**
- Modify: `backend/acc/client.py`
- Test: `tests/test_acc_client.py`

**Interfaces:**
- `authorize_url(settings, state) -> str` — module function (no client needed).
- `connect_with_code(code, *, by)` — exchanges the code, stores tokens via `replace_connection(project_id, …, user_id=None, name="", by=by)`; makes **no** RFI-API calls.
- `identify() -> dict` — `users/me` + a 1-row `search:rfis` probe against `platform_project_id`; returns `{user_id, name, email}`; ACC 403 → `AccError(403)`.
- `list_hubs() -> list[dict]` (`[{id, name, region}]`, `GET project/v1/hubs`); `list_projects(hub_id) -> list[dict]` (`[{id, name}]`, all pages via `links.next`, `b.` stripped).
- RFI/location/data calls with `platform_project_id is None` → `AccError(0, "platform project not set")`.

- [ ] **Step 1: Write failing tests**: `test_connect_makes_no_rfi_calls`, `test_identify_returns_user_and_probes`, `test_identify_403_raises`, `test_list_hubs`, `test_list_projects_pages_and_strips_b_prefix`, `test_scopes_unchanged` (`SCOPES == "data:read account:read offline_access"`).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**; interim callback in `app.py` calls `identify()` right after connect for the registered project (its platform project is known), so UCSF reconnect keeps working.
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(acc): connect without a platform project; identify, list hubs/projects`

### Task 6: Project registry (module only)

**Files:**
- Create: `backend/projects.py`
- Test: `tests/test_projects_registry.py`

**Interfaces:**
- `@dataclass class ProjectRuntime: project: dict; client; views: ViewService; sync: RefreshCoordinator`.
- `ProjectRegistry(settings, store, sync_store, *, now=None, client_factory=None)`: `get(project_id) -> ProjectRuntime` (unknown → `NotFound`; cached; guarded by a lock; when `updated_at` changed, the new runtime **keeps the old coordinator** if its job is running), `invalidate(project_id)`, `syncable() -> list[ProjectRuntime]` (Global Constraints rule). `client_factory(settings, store, project_id, platform_project_id)` defaults to `AccClient`.

- [ ] **Step 1: Write failing tests**: `test_get_unknown_raises_not_found`, `test_get_caches_runtime`, `test_get_rebuilds_after_update_keeps_running_coordinator`, `test_syncable_filters` (archived / no platform id / disconnected / no user_id / good → only good), `test_concurrent_get_builds_once` (threads).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** (no `app.py` change in this task).
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: per-project runtime registry`

### Task 7: Non-blocking scheduler over projects; sync pool

**Files:**
- Modify: `backend/app.py` (`Scheduler`, `create_app` pool setup), `backend/db.py` (pool sizes)
- Test: `tests/test_app.py` (rewrite existing scheduler tests ~755–820, add new)

**Interfaces:**
- `Scheduler(projects: Callable[[], list[ProjectRuntime]], sync_store, *, every, full_every, now=None, full_hours=…, wait=None, on_tick=None, max_concurrent=2)`; `full_due(project_id) -> bool`; `tick() -> dict[str, str]` — project id → `"started" | "running" | "backoff" | "capped" | "error"`; starts syncs with `runtime.sync.start(mode)` (non-blocking); per-project consecutive-failure count from the last result, back-off 1,2,4…8 ticks.
- Until Task 8 the interim app passes `lambda: [the single interim runtime]`.
- Pools: requests keep the existing pool; syncs use a separate `sync` pool `max_size = 2 * max_concurrent + 1`.

- [ ] **Step 1: Write failing tests**: `test_tick_starts_each_syncable_project`, `test_slow_project_does_not_delay_others` (A's job still running → B started same tick), `test_failure_backs_off_per_project`, `test_cap_limits_concurrent_starts`, `test_full_due_is_per_project`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(sync): non-blocking per-project scheduler with back-off and concurrency cap`

### Task 8: Project-scoped routes; registry wiring; old routes removed

**Files:**
- Modify: `backend/app.py`, `backend/store.py` + stores (`rfi_folder_urns`), `backend/snapshot_cli.py` (uses the registry)
- Test: `tests/test_app.py`

**Interfaces:**
- `create_app(settings=None, store=None, client_factory=None, validator=None, *, sync_store=None, …)` — `client=` replaced by `client_factory=`; `app.state.registry`; interim wiring and its `ACC_PROJECT_ID` read removed.
- Dependency `project_access(action)` → `ProjectCtx(runtime, access, user)`; uses `resolve_access` (archived → 404).
- Routes (action): `GET /api/projects` (signed in; Admin/Principal all non-archived, Admin also archived; others memberships) → `{projects: [{id, name, status, role, permissions}]}`; `GET /api/projects/{pid}` (`view`) → project + role + permissions + `connection: {connected}` (+ account name/email only with `manage_members`); `GET …/views/{view}`, `POST …/views/refresh`, `POST …/views/{view}/seen` (`view`); `POST …/views/{view}/decisions` (`decide`); `POST …/sync` (`view`; `full` needs `connect`); `GET …/lookups`, `GET …/rfis/attributes`, `GET …/config/increments` (`view`); `POST …/config/increments` (`edit_settings`); `POST …/download-zip` (`export`; urn must be in `store.rfi_folder_urns(pid)` else 404).
- `GET /api/me` → adds `isPrincipal`. `GET /api/health` aggregate-only (today's keys, worst-of across syncable projects). `GET /api/admin/health` (Admin) → per project.
- CORS `allow_methods` per Global Constraints.

- [ ] **Step 1: Write failing tests**: `test_projects_list_member_sees_only_own`, `test_principal_unassigned_view_export_only`, `test_unknown_project_404`, `test_archived_project_404_for_pm_200_for_admin`, `test_non_member_403`, `test_staff_can_decide`, `test_staff_cannot_save_increments`, `test_pm_can_save_increments`, `test_full_sync_requires_admin`, `test_download_zip_rejects_foreign_urn`, `test_health_aggregate_has_no_project_ids`, `test_admin_health_requires_admin`, `test_cors_allows_put_patch_delete`, `test_old_routes_gone`; move existing route tests to project paths.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS. Then start the API and run `snapshot_cli take --project <ucsf id>`; `compare` with the baseline — must exit 0.
- [ ] **Step 5: Commit** `feat(api): project-scoped routes with access checks; registry wiring`

### Task 9: Admin routes — projects, connection, platform project, members, audit

**Files:**
- Modify: `backend/app.py`, stores (`set_platform_project`)
- Test: `tests/test_app.py`, `tests/test_store_contract.py`

**Interfaces:**
- Store: `set_platform_project(project_id, hub_id, platform_project_id, name, region, by) -> dict` — atomic: if the project has any `rfis` or `sync_state` row and the platform id differs → `ValueError("platform_project_locked")`; else clears the project's `app_config` lookups (`rfi_types*`, `locations*`), `people`, `attachment_crawl`, `rfi_derived`, `attribute_labels` rows and saves `connector_settings={hub_id, project_id, name, region}`; audit `platform_project_set`.
- `POST /api/projects` (`create_project`) `{id, name}`; bad id → 400 with message. `PATCH /api/projects/{pid}` (`manage_project`) `{name?, status?}`.
- `GET /api/projects/{pid}/connection` (`manage_members`) → `{connected, accountName, accountEmail, connectedAt, connectedBy, lastSyncAt, lastError}`.
- `POST …/connection/connect` (`connect`) → `{startUrl}` (state stores project + admin upn); `POST …/connection/disconnect` (`connect`).
- `/callback`: project + upn from the state; `connect_with_code(code, by=upn)`; if the project has a platform project, `identify()` → `set_connection_user`; identity changed → that project's full sync; redirect `{FRONTEND_URL}/?project={pid}&page=setup&acc=connected|denied|error`. Refresh `invalid_grant` disconnects audit with `by="system"`.
- `GET …/platform/hubs`, `GET …/platform/hubs/{hub_id}/projects` (`connect`) — ACC 403 **or an empty hub list** → 409 `{"error": "integration_required"}`.
- `PUT …/platform-project` (`connect`) `{hubId, projectId, name, region}` → `set_platform_project`, then `identify()` (403 → 409 `integration_required`, settings kept), `set_connection_user`, registry invalidate; locked → 409 `platform_project_locked`.
- `GET/POST …/members` (`manage_members`; GET was `view` until the final review - least privilege, only setup lists members) `{email, role}`; `DELETE …/members/{email}` (`manage_members`); `GET …/audit` (`manage_members`).

- [ ] **Step 1: Write failing tests**: `test_admin_creates_project`, `test_non_admin_cannot_create_project`, `test_staff_cannot_add_member`, `test_pm_adds_member_audited`, `test_callback_connects_project_from_state_only` (A connected, B untouched, B's pending state still valid), `test_callback_audit_by_is_state_upn`, `test_platform_project_locked_after_rfis_or_sync_state`, `test_platform_project_change_clears_lookups_when_unlocked`, `test_hubs_integration_required_on_403_or_empty`, `test_connection_detail_hidden_from_staff`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(api): project setup routes — create, connect, platform project, members, audit`

### Task 10: Frontend — project-scoped API, keyed caches, switcher, gating

**Files:**
- Modify: `frontend/src/lib/api.js`, `lib/viewCache.js`, `lib/lookups.js`, `lib/fieldTypes.js`, `App.jsx`, `pages/MainPage.jsx`, `hooks/useView.js`, `components/ConfigTab.jsx`, `components/RFITable.jsx`, `components/ExportButton.jsx`, `components/SyncStatus.jsx`, `components/ReviewPanel.jsx`; delete `components/AccConnection.jsx`
- Create: `lib/projects.js`, `components/ProjectSwitcher.jsx`, `pages/NoProjectsPage.jsx`
- Test: `lib/__tests__/projects.test.js`, `api.test.js`, `viewCache.test.js`, `lookups.test.js`

**Interfaces:**
- `api.forProject(projectId)` → `{get, post, put, patch, del, blob}` relative to `/api/projects/{encoded id}`; memoized per id (same object for the same id). Base api gains `put`, `patch`, `del`.
- `viewPath(view)` → `/views/{view}` (project-relative). Caches: `saveView(projectId, view, q, data)` / `readView(projectId, view, q)` key `cadm:{projectId}:view:{view}:{q}`; lookups `cadm:{projectId}:lookups`; field types `cadm:{projectId}:fieldTypes`; increments `cadm:{projectId}:increments`; `clearAllCaches()` removes every `cadm:` key (called on logout).
- `projects.js`: `pickProjectId(projects, urlId, storedId)`, `can(project, action)`, `readLocation()` / `writeLocation({projectId, page})` (`?project=`, `?page=`; replaceState), localStorage `cadm:lastProject`.
- App: loads `/api/me` + `/api/projects` once; passes `me` and the selected `project` (with `permissions`) down; `<MainPage key={projectId} api={api.forProject(projectId)} me={me} project={project} …/>`; MainPage no longer calls `/api/me`; ACC banner from `project.connection.connected`; gating: full sync → `can(project,"connect")`, Accept/Reject → `"decide"`, Config save → `"edit_settings"`, export → `"export"`. Status `setup` → "Setup incomplete…" text instead of the table. No projects → `NoProjectsPage`.

- [ ] **Step 1: Write failing tests**: `pickProjectId` (url visible / url hidden → stored / neither → first / empty → null), `can`, `forProject` prefix+encoding and memoization, `viewCache` isolation (project A entry not readable as B), `clearAllCaches`, lookups cache keyed by project.
- [ ] **Step 2: Run** `cd frontend && npx vitest run` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` — PASS.
- [ ] **Step 5: Commit** `feat(ui): project switcher, project-scoped API and caches, permission gating`

### Task 11: Frontend — project setup page

**Files:**
- Create: `pages/ProjectSetupPage.jsx`, `components/setup/ProjectDetails.jsx`, `ConnectionSection.jsx`, `PlatformProjectSection.jsx`, `PeopleSection.jsx`, `NewProjectDialog.jsx`, `lib/setup.js`
- Modify: `App.jsx`, `components/ProjectSwitcher.jsx` ("Project setup" when `manage_members`; "New project" for Admin)
- Test: `lib/__tests__/setup.test.js`

**Interfaces:**
- `setup.js`: `validateProjectId(id) -> string | null`, `validateEmail(email) -> string | null`.
- Sections and copy (exact):
  - Details: name and status (Admin edits).
  - Connection: account name/email, connected by/at, last sync, last error; Connect / Reconnect / Disconnect (Admin). Reminder: "Before connecting, ask the owner's ACC account admin to add our app under Account Admin → Custom Integrations." Reconnect warning: "This project's scope uses the connected account. Signing in as a different account changes which RFIs are included."
  - Platform project: hub select → project select → Save (Admin). Locked: shows name + "Locked — this project already has synced data." `integration_required`: the Custom Integrations reminder.
  - People: table (name, email, role, status Active/Invited, added by/when from the API shape), add (email + role), change role, remove with confirm.
  - Placeholders "Fields", "Scope & base filters", "Highlight rules" — "Not set up yet".
  - `?acc=connected|denied|error` notice on this page.

- [ ] **Step 1: Write failing tests** for `validateProjectId` (`"ucsf-hdh"` ok; `"UCSF"`, `"a"`, `"-x"` error) and `validateEmail`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` — PASS; then run the app (`AUTH_MODE=dev`) and check: create a test project, open setup, add/remove a member, switch between it and UCSF, UCSF INC 3 still loads.
- [ ] **Step 5: Commit** `feat(ui): project setup page (details, connection, platform project, people)`

### Task 12: Final UCSF proof and docs

**Files:**
- Modify: `CLAUDE.md`, `docs/superpowers/plans/remaining-tasks.md`

- [ ] **Step 1:** `snapshot_cli take --project <ACC_PROJECT_ID>` and `compare` with the baseline — exit 0; show the user the per-view counts.
- [ ] **Step 2:** Run `poetry run pytest -q` and `cd frontend && npx vitest run && npm run lint && npm run build` — PASS.
- [ ] **Step 3:** Docs: `CLAUDE.md` env vars (`FIRM_ADMINS`, `FIRM_PRINCIPALS`, `ACC_PROJECT_ID` → register-existing only), CLIs with `--project`, `projects_cli`, `snapshot_cli`, "a new project needs the owner's ACC admin to add our APS client id under Custom Integrations"; `remaining-tasks.md`: piece 1 done, pieces 2–4 next, known limits (`ACC_SEMAPHORE` and the token refresh lock are process-wide, shared by all projects; `unregister-existing` stays available until another project has data).
- [ ] **Step 4: Commit** `docs: multi-project setup, firm role settings, register-existing`
