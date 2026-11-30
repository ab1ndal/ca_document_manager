# Projects, Roles and Admin Setup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the single-project app into a multi-project one: projects with per-project ACC connections, per-project PM/Staff roles, firm-wide Admin/Principal from settings, an admin setup page, and UCSF adopted as the first project.

**Architecture:** New tables (`projects`, `project_connections`, `project_members`, `audit_log`) behind the existing `Store` protocol (Postgres + in-memory fake, one contract suite). Connection/OAuth store methods gain a `project_id`. A `ProjectRegistry` builds the ACC client, `ViewService` and `RefreshCoordinator` per project; one `Scheduler` loops over syncable projects. All data routes move under `/api/projects/{project_id}/…`, guarded by a pure access policy. Frontend gets a project-scoped API wrapper, a header switcher (`?project=` in the URL) and a setup page (`?page=setup`).

**Tech Stack:** Python 3.11, FastAPI, psycopg 3 / Postgres, pytest; React 19, Vite, Tailwind 4, shadcn/ui, vitest.

**Spec:** `docs/superpowers/specs/2026-11-30-projects-roles-setup-design.md` (parent: `2026-11-30-multi-project-platform-overview.md`)

## Global Constraints

- No project-specific data in code: no project names, ACC ids, people or emails in source. UCSF is created by a CLI command whose id/name are arguments.
- Platform usernames/passwords are never stored; only OAuth tokens + the platform account's id/name.
- Firm-wide roles: settings `FIRM_ADMINS`, `FIRM_PRINCIPALS` — comma-separated emails, matched case-insensitively against the Entra `email`, `preferred_username`, `upn` claims. No UI for them.
- Entra app roles are no longer required or read; any token from the NYA tenant with scope `access_as_user` signs in.
- Project roles stored in DB: `pm`, `staff`. Project statuses: `setup`, `active`, `archived`. Connector values: `acc`.
- Project id format: `^[a-z0-9][a-z0-9-]{1,39}$` (internal, opaque, separate from the ACC project id kept in `connector_settings.project_id`).
- Access matrix (actions): Admin → all. Principal on own project and PM → `view, export, decide, edit_rules, manage_members, edit_settings`. Principal not assigned → `view, export`. Staff → `view, export, decide, edit_rules`. Nobody else → none. `connect`, `manage_project`, `create_project` → Admin only.
- Every project-scoped endpoint checks access server-side: unknown project → 404; known but not allowed → 403.
- A project syncs when status ∈ {setup, active}, `connector_settings.project_id` is set and its connection is `connected`. One project's sync failure never stops another's.
- Once a project has any stored RFI, its platform project is locked (changing it → 409 `platform_project_locked`).
- Every member, connection and project change writes an `audit_log` row (`by` = acting user's upn).
- v2 is not deployed: old `/api/views/…`, `/api/acc/status|connect|disconnect`, `/api/config/…`, `/api/lookups`, `/api/rfis/attributes`, `/api/sync`, `/api/acc/download-zip` routes are **removed**, not aliased. `/api/me`, `/api/health`, `/api/acc/connect/start`, `/callback` stay global.
- `ACC_PROJECT_ID` is only read by the adopt-legacy CLI; the app starts without it.
- Copy: no raw ids in UI; empty-project page text exactly: "You're not on any projects yet — ask an Admin or your PM."
- Token encryption at rest: deferred (builder decision recorded): tokens stay in Postgres, which only accepts Entra-authenticated connections; revisit at Azure deployment.
- Commit after every task (user asked for frequent commits); conventional-commit subjects.

## Review Focus

1. A user whose UPN differs from the email an Admin typed (alias) — still matched via `email`/`preferred_username`/`upn`; pinned in Task 2 and Task 4.
2. A Staff member calling an admin endpoint directly (e.g. `POST /api/projects/{id}/members`) — 403; pinned in Task 9.
3. Guessing another project's id — 404 for unknown, 403 for known-but-not-member, never data; pinned in Task 8.
4. OAuth callback whose state belongs to project A completing while the admin is looking at project B — tokens land on A only; pinned in Task 9.
5. One project's ACC connection expired during a scheduler tick — other projects still sync, failing one is logged; pinned in Task 7.

---

## File Structure

| File | Responsibility |
|---|---|
| `backend/settings.py` (modify) | `firm_admins`, `firm_principals`; `project_id` optional (legacy, CLI only) |
| `backend/auth.py` (modify) | `User` with `emails`, `is_admin`, `is_principal` from firm lists; no Entra roles |
| `backend/access.py` (create) | Pure access policy: actions, `Access`, `resolve_access`, `allowed`, `permissions` |
| `backend/db.py` (modify) | Migration 4 (new tables, `oauth_states.project_id`) |
| `backend/store.py` (modify) | Protocol: project/member/audit methods; connection methods take `project_id` |
| `backend/pg_store.py` (modify) | Postgres implementation |
| `tests/fakes.py` (modify) | In-memory implementation |
| `backend/projects.py` (create) | `ProjectRuntime`, `ProjectRegistry` |
| `backend/acc/client.py` (modify) | Per-project client; `list_hubs`, `list_projects` |
| `backend/app.py` (modify) | Scheduler over registry; project routes; admin routes; callback by state |
| `backend/projects_cli.py` (create) | `adopt-legacy` command |
| `frontend/src/lib/api.js` (modify) | `forProject(projectId)` wrapper; `viewPath` without `/api` prefix |
| `frontend/src/lib/projects.js` (create) | Pure: `pickProjectId`, `can`, URL helpers |
| `frontend/src/App.jsx` (modify) | Loads `/api/me` + `/api/projects`; chooses page |
| `frontend/src/components/ProjectSwitcher.jsx` (create) | Header switcher |
| `frontend/src/pages/NoProjectsPage.jsx` (create) | Empty state |
| `frontend/src/pages/ProjectSetupPage.jsx` (create) + `frontend/src/components/setup/*.jsx` | Setup page sections |
| `frontend/src/pages/MainPage.jsx`, `components/*.jsx`, `hooks/useView.js` (modify) | Project-relative API paths |

---

### Task 1: Firm-wide roles in settings and auth

**Files:**
- Modify: `backend/settings.py`, `backend/auth.py`, `backend/app.py` (validator construction only)
- Test: `tests/test_auth.py`

**Interfaces:**
- Produces: `Settings.firm_admins: frozenset[str]`, `Settings.firm_principals: frozenset[str]` (lower-cased); `Settings.project_id: str | None`.
- Produces: `User(oid: str, upn: str, name: str, emails: frozenset[str], is_admin: bool, is_principal: bool)`.
- Produces: `TokenValidator(tenant_id, audience, jwks_client=None, *, firm_admins=frozenset(), firm_principals=frozenset())`.
- Produces: `user_emails(claims: dict) -> frozenset[str]` in `auth.py` (lower-cased, stripped values of `email`, `preferred_username`, `upn`; blanks dropped).

- [ ] **Step 1: Write failing tests** in `tests/test_auth.py`:
  - `test_any_tenant_user_signs_in_without_app_roles` — token with no `roles` claim → `User`, not `Forbidden`.
  - `test_firm_admin_matched_by_any_email_claim` — `FIRM_ADMINS={"a.b@nyase.com"}`, claims `preferred_username="AB@nyase.com"`, `email="A.B@nyase.com"` → `is_admin is True`.
  - `test_firm_principal` — principal list match → `is_principal is True`, `is_admin is False`.
  - `test_user_emails_lowercases_and_drops_blanks` — `user_emails({"email": " X@Y.com ", "upn": ""}) == frozenset({"x@y.com"})`.
  - `test_settings_parse_firm_lists` — env `FIRM_ADMINS=" A@x.com, b@x.com ,"` → `frozenset({"a@x.com","b@x.com"})`; missing → empty.
  - `test_settings_project_id_optional` — no `ACC_PROJECT_ID` → `Settings.from_env(...)` succeeds, `project_id is None`.
  - Update existing tests that asserted `Forbidden` for missing roles / read `is_admin` from `roles`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_auth.py -q` — expect the new tests to FAIL.
- [ ] **Step 3: Implement.** Remove `USER_ROLES` check; build `User` with `emails=user_emails(claims)`, `is_admin = bool(emails & firm_admins)`, `is_principal = bool(emails & firm_principals)`. Dev-mode user: `User("dev", "dev@localhost", "Dev", frozenset({"dev@localhost"}), True, False)`. Remove `ACC_PROJECT_ID` from the required-env list in `settings.py`. `create_app` passes the firm lists to `TokenValidator`.
- [ ] **Step 4: Run** `poetry run pytest -q` — all pass.
- [ ] **Step 5: Commit** `feat(auth): firm-wide Admin/Principal from settings; Entra app roles no longer required`

### Task 2: Access policy

**Files:**
- Create: `backend/access.py`
- Test: `tests/test_access.py`

**Interfaces:**
- Consumes: `User` (Task 1).
- Produces: `ACTIONS = ("view","export","decide","edit_rules","manage_members","edit_settings","connect","manage_project","create_project")`; `@dataclass(frozen=True) class Access: role: str | None; assigned: bool`; `resolve_access(user: User, member_role: str | None) -> Access` (role ∈ `"admin"|"principal"|"pm"|"staff"|None`; admin wins, then member role pm/staff — a principal who is a member gets `"principal"` with `assigned=True`); `allowed(access: Access, action: str) -> bool` (unknown action → `ValueError`); `permissions(access: Access) -> list[str]` (in `ACTIONS` order).

- [ ] **Step 1: Write failing tests** — one parametrized `test_matrix` over every (role, assigned, action) from the Global Constraints matrix; `test_unknown_action_raises`; `test_permissions_order`; `test_principal_member_is_assigned`; `test_no_role_no_membership_has_nothing` (`permissions(...) == []`).
- [ ] **Step 2: Run** `poetry run pytest tests/test_access.py -q` — FAIL (module missing).
- [ ] **Step 3: Implement** the module (a dict of role/assigned → frozenset of actions).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(access): project access policy (admin/principal/pm/staff)`

### Task 3: Migration 4 and project/member/audit store methods

**Files:**
- Modify: `backend/db.py`, `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`
- Test: `tests/test_store_contract.py`

**Interfaces:**
- Produces (Store protocol, both implementations; `by` = acting user's upn; timestamps from the store clock):
  - `create_project(project_id: str, name: str, connector: str, by: str) -> dict` — status `setup`, `connector_settings={}`, `item_kinds=["rfi"]`, `scope={"kind": "assigned_to_connection"}`; invalid id/connector or existing id → `ValueError`; writes audit `project_created`.
  - `get_project(project_id: str) -> dict | None`; `list_projects() -> list[dict]` (by name).
  - `update_project(project_id: str, changes: dict, by: str) -> dict` — allowed keys `name`, `status`, `connector_settings`, `scope`; others → `ValueError`; unknown project → `KeyError`; audit `project_updated` with changed keys.
  - `list_members(project_id) -> list[dict]` (`user_key, entra_oid, display_name, role, added_at, added_by`).
  - `upsert_member(project_id, email: str, role: str, by: str) -> dict` — `user_key = email.strip().lower()`; role ∉ {pm, staff} or bad email (no `@`) → `ValueError`; audit `member_added` or `role_changed`.
  - `remove_member(project_id, email: str, by: str) -> bool`; audit `member_removed` when removed.
  - `member_role(project_id, oid: str, emails: frozenset[str], display_name: str = "") -> str | None` — match by `entra_oid == oid`, else `user_key ∈ emails`; on an email match fill `entra_oid` and `display_name` if empty.
  - `memberships(oid: str, emails: frozenset[str]) -> dict[str, str]` — project id → role.
  - `add_audit(project_id: str | None, by: str, action: str, detail: dict) -> None`; `list_audit(project_id: str, limit: int = 100) -> list[dict]` (newest first).
  - `has_rfis(project_id: str) -> bool` (any row in `rfis`, deleted or not).
- Migration 4 SQL (append to `MIGRATIONS`; add new tables to `DATA_TABLES`):

```sql
CREATE TABLE projects (
    id text PRIMARY KEY CHECK (id ~ '^[a-z0-9][a-z0-9-]{1,39}$'),
    name text NOT NULL,
    connector text NOT NULL CHECK (connector IN ('acc')),
    connector_settings jsonb NOT NULL DEFAULT '{}',
    item_kinds jsonb NOT NULL DEFAULT '["rfi"]',
    scope jsonb NOT NULL DEFAULT '{"kind": "assigned_to_connection"}',
    status text NOT NULL CHECK (status IN ('setup', 'active', 'archived')),
    created_at timestamptz NOT NULL, created_by text NOT NULL,
    updated_at timestamptz NOT NULL, updated_by text NOT NULL
);
CREATE TABLE project_connections (
    project_id text PRIMARY KEY REFERENCES projects(id),
    access_token text, refresh_token text, expires_at timestamptz,
    version bigint NOT NULL DEFAULT 0,
    credentials_version bigint NOT NULL DEFAULT 0,
    user_id text, name text, email text,
    connected boolean NOT NULL DEFAULT false,
    connected_at timestamptz, connected_by text
);
CREATE TABLE project_members (
    project_id text NOT NULL REFERENCES projects(id),
    user_key text NOT NULL,
    entra_oid text, display_name text,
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
ALTER TABLE oauth_states ADD COLUMN project_id text;
```

- [ ] **Step 1: Write failing contract tests** (run against both stores via the existing fixture): `test_create_and_get_project`, `test_create_project_rejects_bad_id` (`"UCSF"`, `"a"`, `"-x"`), `test_create_project_duplicate`, `test_update_project_allowed_keys`, `test_upsert_member_add_then_role_change_audited`, `test_member_role_matches_alias_email_and_links_oid` (member added as `"A.B@nyase.com"`, lookup with emails `{"a.b@nyase.com","ab@nyase.com"}` → `"pm"`, second lookup by oid only → `"pm"`), `test_memberships`, `test_remove_member`, `test_list_audit_newest_first`, `test_has_rfis`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_store_contract.py -q` — FAIL.
- [ ] **Step 3: Implement** migration + both stores.
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS (Postgres variants run when the live DB env is set; run once with it set before committing).
- [ ] **Step 5: Commit** `feat(store): projects, members and audit log (migration 4)`

### Task 4: Per-project connections and OAuth state

**Files:**
- Modify: `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`, `backend/sync.py`, `backend/views.py`
- Test: `tests/test_store_contract.py`, `tests/test_sync.py`, `tests/test_views.py`

**Interfaces:**
- Changes (Store protocol) — same semantics as today, now per project and backed by `project_connections`:
  - `get_credentials(project_id) -> Credentials | None`
  - `replace_connection(project_id, access_token, refresh_token, expires_in, user_id, name, *, email: str = "", by: str = "") -> int`
  - `clear_connection(project_id) -> int`
  - `refresh_locked(project_id, stale_version, do_refresh) -> Credentials`
  - `get_acc_identity(project_id) -> dict | None` (`{user_id, name, email, connected, version, connected_at, connected_by}`)
  - `create_oauth_state(project_id: str, admin_oid: str) -> tuple[str, str]`
  - `consume_oauth_state(state, browser_nonce) -> tuple[str, str] | None` — `(project_id, admin_oid)`.
- `replace_connection`/`clear_connection` write audit `connected` / `disconnected`.
- `sync.py` and `views.py` call `get_acc_identity(self.pid)`.

- [ ] **Step 1: Update/add contract tests**: existing credential/identity/oauth tests take a project (create one first); add `test_connections_are_isolated_per_project` (connect A, B stays disconnected, clearing A leaves B), `test_oauth_state_returns_project`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** in both stores; update callers in `sync.py`, `views.py`; tests in `test_sync.py`/`test_views.py` set up a project + connection via the new methods.
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS (app routes may fail until Task 8; mark those tests `xfail(reason="routes move in Task 8")` only if needed and remove the marks in Task 8).
- [ ] **Step 5: Commit** `feat(store): per-project ACC connections and OAuth state`

### Task 5: Per-project ACC client + hubs/projects listing

**Files:**
- Modify: `backend/acc/client.py`
- Test: `tests/test_acc_client.py`

**Interfaces:**
- Produces: `AccClient(settings, store, project_id: str, platform_project_id: str | None, http=None, sleep=time.sleep)`; all store calls pass `project_id`; RFI/location/data paths use `platform_project_id` (raise `AccError(status=0)` with message `"platform project not set"` when `None`).
- Produces: `list_hubs() -> list[dict]` (`[{id, name, region}]` from `GET project/v1/hubs`), `list_projects(hub_id: str) -> list[dict]` (`[{id, name}]` from `GET project/v1/hubs/{hub_id}/projects`, all pages via `links.next`; the `b.` prefix is stripped from `id`).
- `connect_with_code(code, *, by: str = "")` stores `email` from the Autodesk userinfo response when present.

- [ ] **Step 1: Write failing tests** with the existing fake HTTP: `test_client_uses_platform_project_id_in_paths`, `test_client_without_platform_project_raises`, `test_list_hubs`, `test_list_projects_pages_and_strips_b_prefix`, `test_refresh_uses_project_connection`.
- [ ] **Step 2: Run** `poetry run pytest tests/test_acc_client.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(acc): per-project client; list hubs and projects`

### Task 6: Project registry

**Files:**
- Create: `backend/projects.py`
- Modify: `backend/app.py` (`_wire` builds a registry instead of single services)
- Test: `tests/test_projects_registry.py`

**Interfaces:**
- Consumes: `AccClient` (Task 5), `ViewService(store, project_id, now)`, `RefreshCoordinator(sync_store, client, project_id, now=…)`.
- Produces: `@dataclass class ProjectRuntime: project: dict; client; views: ViewService; sync: RefreshCoordinator`.
- Produces: `ProjectRegistry(settings, store, sync_store, *, now=None, client_factory=None)` with `get(project_id) -> ProjectRuntime` (unknown → `NotFound`; cached; rebuilt when the project's `updated_at` changed), `invalidate(project_id) -> None`, `syncable() -> list[ProjectRuntime]` (status ∈ setup/active, `connector_settings.project_id` set, identity `connected`). `client_factory(settings, store, project_id, platform_project_id)` defaults to `AccClient`.
- `app.state.registry` replaces `app.state.views`, `app.state.sync`, `app.state.client`.

- [ ] **Step 1: Write failing tests**: `test_get_unknown_raises_not_found`, `test_get_caches_runtime`, `test_get_rebuilds_after_update`, `test_syncable_filters_status_platform_and_connection` (four projects: archived; no platform id; disconnected; good → only the good one).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**; update `_wire`.
- [ ] **Step 4: Run** `poetry run pytest -q` — registry tests PASS.
- [ ] **Step 5: Commit** `feat: per-project runtime registry`

### Task 7: Scheduler over all syncable projects

**Files:**
- Modify: `backend/app.py` (`Scheduler`)
- Test: `tests/test_app.py` (scheduler tests)

**Interfaces:**
- Changes: `Scheduler(registry: ProjectRegistry, sync_store, *, every, full_every, now=None, full_hours=…, wait=None, on_tick=None)`; `full_due(project_id: str) -> bool`; `tick() -> dict[str, dict | None]` (project id → result) runs each `registry.syncable()` project in turn, catching and logging each project's exception separately.

- [ ] **Step 1: Write failing tests**: `test_tick_syncs_each_syncable_project`, `test_tick_one_project_failure_does_not_stop_others` (first runtime's `sync.run` raises `AccAuthExpired` → second still runs; result for first is `None`), `test_full_due_is_per_project`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**; `create_app` builds the scheduler from the registry.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(sync): scheduler loops over syncable projects`

### Task 8: Project-scoped data routes

**Files:**
- Modify: `backend/app.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: registry (Task 6), access (Task 2), `member_role`/`memberships` (Task 3).
- Produces dependency `project_access(action: str)` → `ProjectCtx(runtime: ProjectRuntime, access: Access, user: User)`; unknown project → 404, not allowed → 403.
- Routes (each with its action):
  - `GET /api/projects` (signed in) → `{"projects": [{id, name, status, role, permissions}]}` — Admin/Principal see all, others only memberships; archived hidden unless Admin.
  - `GET /api/projects/{pid}` (`view`) → project + `role` + `permissions` + `connection` summary (`connected`, `accountName`).
  - `GET /api/projects/{pid}/views/{view}` (`view`), `POST …/views/refresh` (`view`), `POST …/views/{view}/decisions` (`decide`), `POST …/views/{view}/seen` (`view`), `POST …/sync` (`view`; mode `full` needs `connect`), `GET …/lookups` (`view`), `GET …/rfis/attributes` (`view`), `GET …/config/increments` (`view`), `POST …/config/increments` (`edit_settings`), `POST …/download-zip` (`export`).
  - `GET /api/me` adds `isPrincipal`.
  - `GET /api/health` → `{version, db, projects: {pid: sync_health}}` for syncable projects.
- Remove the old routes listed in Global Constraints.

- [ ] **Step 1: Write failing tests**: `test_projects_list_member_sees_only_own`, `test_projects_list_principal_sees_all_with_view_export_only`, `test_unknown_project_404`, `test_non_member_403`, `test_staff_can_decide`, `test_staff_cannot_save_increments`, `test_pm_can_save_increments`, `test_full_sync_requires_admin`, `test_old_routes_gone` (`GET /api/views/INC%203` → 404); move existing view/decision/lookups/config tests onto the new paths with a seeded project.
- [ ] **Step 2: Run** `poetry run pytest tests/test_app.py -q` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS; remove any Task 4 `xfail` marks.
- [ ] **Step 5: Commit** `feat(api): project-scoped routes with access checks`

### Task 9: Admin routes — projects, connection, platform project, members, audit

**Files:**
- Modify: `backend/app.py`
- Test: `tests/test_app.py`

**Interfaces:**
- `POST /api/projects` (`create_project`) body `{id, name}` → project (connector `acc`); bad id → 400 with message.
- `PATCH /api/projects/{pid}` (`manage_project`) body subset of `{name, status}`.
- `GET /api/projects/{pid}/connection` (`view`) → `{connected, accountName, accountEmail, connectedAt, connectedBy}`.
- `POST /api/projects/{pid}/connection/connect` (`connect`) → `{startUrl}`; state carries the project.
- `POST /api/projects/{pid}/connection/disconnect` (`connect`).
- `/callback`: project from `consume_oauth_state`; connect via that project's runtime client; on identity change start that project's full sync; redirect to `{FRONTEND_URL}/?project={pid}&page=setup&acc=connected|denied|error`.
- `GET /api/projects/{pid}/platform/hubs` and `GET …/platform/hubs/{hub_id}/projects` (`connect`) → lists from Task 5; ACC 403 → 409 `{"error": "integration_required"}`.
- `PUT /api/projects/{pid}/platform-project` (`connect`) body `{hubId, projectId, name}` → saves `connector_settings`; if `has_rfis` and `projectId` differs from stored → 409 `{"error": "platform_project_locked"}`; registry invalidated.
- `GET/POST /api/projects/{pid}/members` (`view` / `manage_members`), body `{email, role}`; `DELETE /api/projects/{pid}/members/{email}` (`manage_members`).
- `GET /api/projects/{pid}/audit` (`manage_members`).

- [ ] **Step 1: Write failing tests**: `test_admin_creates_project`, `test_non_admin_cannot_create_project`, `test_staff_cannot_add_member` (403), `test_pm_adds_member_and_audit_records_it`, `test_callback_connects_project_from_state` (state created for A while B exists → A connected, B not), `test_platform_project_locked_after_rfis`, `test_platform_hubs_integration_required_on_acc_403`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(api): project setup routes — create, connect, platform project, members, audit`

### Task 10: Adopt-legacy CLI (UCSF becomes a project)

**Files:**
- Create: `backend/projects_cli.py`
- Modify: `backend/store.py`, `backend/pg_store.py`, `tests/fakes.py`
- Test: `tests/test_store_contract.py`, `tests/test_projects_cli.py`

**Interfaces:**
- Store: `adopt_legacy(project_id: str, name: str, legacy_project_id: str, by: str) -> dict` — in one transaction: create the project (status `active`, `connector_settings={"project_id": legacy_project_id}`), copy `acc_credentials`/`acc_identity` (id `global`) into `project_connections`, rewrite `project_id` from `legacy_project_id` to `project_id` in `app_config, review_decisions, rfis, sync_state, user_visits, people, attachment_crawl, rfi_derived, attribute_labels`; returns `{table: rows_changed}`; project already exists → `ValueError`.
- CLI: `python -m backend.projects_cli adopt-legacy --id <id> --name "<name>" [--dry-run]` — reads `ACC_PROJECT_ID` from env; `--dry-run` prints row counts per table that would move, changes nothing; prints JSON summary.

- [ ] **Step 1: Write failing tests**: `test_adopt_legacy_moves_rows_and_connection` (seed rows under `"acc-123"`, adopt as `"ucsf-test"` → rows now under `"ucsf-test"`, identity connected on the project), `test_adopt_legacy_twice_raises`, `test_cli_dry_run_changes_nothing`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `poetry run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: adopt-legacy CLI moves the single-project data into a project`

### Task 11: Frontend — project-scoped API, switcher, empty state

**Files:**
- Modify: `frontend/src/lib/api.js`, `frontend/src/App.jsx`, `frontend/src/pages/MainPage.jsx`, `frontend/src/hooks/useView.js`, `frontend/src/components/ConfigTab.jsx`, `frontend/src/components/RFITable.jsx`, `frontend/src/components/AccConnection.jsx` (delete; replaced by setup page)
- Create: `frontend/src/lib/projects.js`, `frontend/src/components/ProjectSwitcher.jsx`, `frontend/src/pages/NoProjectsPage.jsx`
- Test: `frontend/src/lib/__tests__/projects.test.js`, `frontend/src/lib/__tests__/api.test.js`

**Interfaces:**
- `api.forProject(projectId) -> {get, post, put, del, blob}` — same signatures as `api.get/post/blob`, paths relative to `/api/projects/{encodeURIComponent(projectId)}`; base api gains `put` and `del`.
- `viewPath(view)` → `/views/{view}` (project-relative); `viewUrl` unchanged otherwise.
- `projects.js`: `pickProjectId(projects, urlId, storedId) -> string | null` (url if visible, else stored if visible, else first, else null); `can(project, action) -> boolean` (from `project.permissions`); `readLocation() -> {projectId, page}` and `writeLocation({projectId, page})` using `?project=` / `?page=` (history.replaceState); localStorage key `ca.lastProject`.
- App flow: after sign-in load `/api/me` and `/api/projects`; none → `NoProjectsPage`; `page === "setup"` and `can(project,"manage_members") || me.isAdmin` → `ProjectSetupPage` (Task 12; placeholder until then); else `MainPage` with `api={api.forProject(id)}` and the switcher in its header. Switching project resets view state. A project with status `setup` shows, instead of the table: "Setup incomplete — an Admin is still setting up this project." (plus a "Project setup" link when allowed).

- [ ] **Step 1: Write failing tests**: `pickProjectId` cases (url visible, url not visible → stored, neither → first, empty → null); `can`; `forProject` prefixes and encodes (`"a b"` → `/api/projects/a%20b/views/x`).
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib/__tests__` — FAIL.
- [ ] **Step 3: Implement**; replace `/api/…` literals in components with project-relative paths (`/config/increments`, `/rfis/attributes`, `/lookups`, `/sync`, `/views/refresh`, `/download-zip`); `/api/me` uses the base api.
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` — PASS.
- [ ] **Step 5: Commit** `feat(ui): project switcher and project-scoped API`

### Task 12: Frontend — project setup page

**Files:**
- Create: `frontend/src/pages/ProjectSetupPage.jsx`, `frontend/src/components/setup/ProjectDetails.jsx`, `ConnectionSection.jsx`, `PlatformProjectSection.jsx`, `PeopleSection.jsx`, `NewProjectDialog.jsx`
- Modify: `frontend/src/App.jsx`, `frontend/src/components/ProjectSwitcher.jsx` ("Project setup" link when allowed; "New project" for Admin)
- Test: `frontend/src/lib/__tests__/setup.test.js` (pure helpers only)

**Interfaces:**
- Consumes the Task 9 routes. Pure helpers in `frontend/src/lib/setup.js`: `validateProjectId(id) -> string | null` (error text or null; same regex as backend), `validateEmail(email) -> string | null`, `memberStatus(member) -> "Active" | "Invited"` (`entra_oid` set → Active).
- Sections and copy:
  - Details: name (Admin edits), status select (Admin).
  - Connection: account name/email, connected by/at, buttons Connect / Reconnect / Disconnect (Admin); reminder text: "Before connecting, ask the owner's ACC account admin to add our app under Account Admin → Custom Integrations." Reconnect with a different account shows: "This project's scope uses the connected account. Signing in as a different account changes which RFIs are included."
  - Platform project: hub select → project select → Save (Admin); locked state shows the name and "Locked — this project already has synced RFIs."; `integration_required` shows the Custom Integrations text.
  - People: table (name, email, role, status, added by/when), add form (email + role), change role, remove with confirm (PM/Principal-own/Admin).
  - Placeholders: "Fields", "Scope & base filters", "Highlight rules" — "Not set up yet".
- `?acc=connected|denied|error` notice shown on the setup page after the callback.

- [ ] **Step 1: Write failing tests** for `validateProjectId` (`"ucsf-hdh"` ok, `"UCSF"`/`"a"`/`"-x"` error), `validateEmail`, `memberStatus`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** helpers and components.
- [ ] **Step 4: Run** `npx vitest run && npm run lint && npm run build` — PASS. Then run the app (backend `poetry run python -m backend.main` with `AUTH_MODE=dev`, `npm run dev`) and check: create project, open setup, add/remove a member, switch projects.
- [ ] **Step 5: Commit** `feat(ui): project setup page (details, connection, platform project, people)`

### Task 13: Adopt UCSF locally, docs

**Files:**
- Modify: `CLAUDE.md` (env vars, run commands), `docs/superpowers/plans/remaining-tasks.md`

- [ ] **Step 1:** Ask the user for the UCSF project id/name to use, then run `poetry run python -m backend.projects_cli adopt-legacy --id <id> --name "<name>" --dry-run`, show the counts, and on the user's go run it for real.
- [ ] **Step 2:** Start the API and frontend; verify UCSF appears in the switcher, INC 3 loads with the same counts as before adoption, and the setup page shows the connection as connected.
- [ ] **Step 3:** Update `CLAUDE.md`: `FIRM_ADMINS`, `FIRM_PRINCIPALS`, `ACC_PROJECT_ID` (adopt-legacy only), the CLI command; `remaining-tasks.md`: piece 1 done, pieces 2–4 next.
- [ ] **Step 4: Commit** `docs: multi-project setup, firm role settings, adopt-legacy`
