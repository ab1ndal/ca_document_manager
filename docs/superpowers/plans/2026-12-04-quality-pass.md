# Quality pass 1: assessment and implementation plan (2026-12-04)

Owner: chief-of-staff session. Branch `quality/pass-1` (worktree `.claude/worktrees/quality`), from
`v2` @ 934c997. Raw findings (ids used below): `2026-12-04-quality-findings.md`.
Angles (11 read-only assessors): latency (L), low-level design (D), high-level design (H), UI/UX
(U, impeccable + taste), reliability/security (R), tests (T), operations/cost (O), functional
correctness (F), ACC compatibility (C), data protection/DR (P), DX/supply chain (X).
Angle sources: ISO/IEC 25010:2023 characteristics; Azure Well-Architected pillars.

## 1. What the findings say (reasoning across angles)

**Overall:** the codebase is in good health. Security basics hold (authz on every route, no IDOR,
OAuth state/nonce, secrets out of logs, CSP, no Excel formula injection). The tests are strong (route
auth sweep, sync fencing, contract tests). The weak spots cluster in five themes. Several assessors
found the same problems from different angles, which raises confidence in those findings:

1. **Latent crashes and silent wrong answers on paths UCSF does not hit today but the next
   project will.**
   - U1 (independently found by U and L): missing `Badge` import plus no error boundary means a blank app.
   - F1: an unknown Increment field sends every RFI to Needs review.
   - F3: the INC 3 log has hardcoded field ids.
   - H1: new projects start in legacy mode.
   - C1: the same ACC login on two projects kills one project's token.
   - All five come from the same root: the app was built around one project. The multi-project goal
     (memory `project-multi-project-platform`) makes them the top risk class.
2. **Loud failures, not silent ones** (user rule).
   - C3: unparseable activity entries are dropped silently.
   - C4: page caps truncate lists silently.
   - D5: the involvement error is swallowed.
   - U7: a raw error code is shown to users.
   - O1: health reports 200 with db:false, so neither the deploy nor the alert notices a DB outage.
   - R5: a JWKS outage shows as "signed out".
   - C5: a lost token refresh is not logged clearly.
3. **Memory pressure on B1** (memory 86-96%). Three assessors converge here: R, O and L all point
   to memory, not CPU.
   - R1: the tags cache holds long texts.
   - R2: XLSX import expands without limit.
   - R3: concurrent zip downloads are not capped.
   - R4: the metrics dict grows without bound.
   - O3: no memory alert.
   - L4: cold build after a deploy.
   - Fix the unbounded growth first: it is cheap and removes OOM risk. Upgrading the plan (B2) is
     the user's cost decision.
4. **Test reliability and the release pipeline.**
   - T1 is the likely cause of the unexplained flake.
   - T3: no hang guard (the GC deadlock would have hung a worker).
   - O6: CI runs serially, including the flaky timing tests, on the deploy path.
   - X3: tests run only at deploy time.
   - T9: the riskiest frontend hook (`useView`) has no tests.
   - X2: no Python linter, although ruff finds 3 real defects in `backend/` and 6 in tests.
   - X1/X4: known CVEs in dependencies.
5. **Ops and data protection gaps that are mostly the user's to decide** (P1 dumps plus keys on
   the laptop, P2/O7 no restore drill, O2 no rollback path, O4 3-day logs, O5 availability-test
   cost). Docs and runbooks can be written now; Azure, billing and file deletions wait for the user.

**Conflicts resolved:**
- **H4 (move runtime out of app.py) and D1 (break the app.py import cycle)** both restructure
  `app.py`. They become one agent, run last, after every other app.py change, so the other agents
  never have to rebase onto a moved file.
- **X2 (ruff fixes) touches files other agents own** (`fields.py`, `pg_store.py`, `import_acc_export.py`).
  Each fix goes to that file's owner. The tooling agent adds config only.
- **pyproject.toml has three writers** (T3 pytest-timeout, X2 ruff, L1 orjson). The tooling agent
  owns it in wave 1; L1 adds orjson in wave 2, after the merge.
- **The deploy workflow changes (O1 db:true, O6 `-n auto`) could break a deploy.** They are kept
  minimal and exclude `timing` tests, as the CLAUDE.md rules already require. SHA pinning (X8) and
  branch protection wait for the user.
- **D2/D4/D6/H8 (larger refactors) are deferred.** Each is medium risk with no current bug, and the
  refactoring skill says to refactor when you next touch the code.
- **L3 (AG Grid modules) and L5 (ETag) are deferred.** L3 can break silently and needs a browser
  check; L5 changes cache behavior.

**Ranking rule:** a latent crash or a wrong answer comes first, then a silent failure, then memory
or OOM risk, then test and pipeline reliability, then latency, then accessibility and UX, then
design hygiene. Within a tier, the cheapest fix goes first.

## 2. Implementation waves

Rules:
- Disjoint files within a wave.
- Hot files (`sync.py`, `pg_store.py`, `store.py`, `db.py`, `app.py`, `views.py`, `tests/fakes.py`,
  `tests/test_store_contract.py`) have one owner at a time.
- Every agent works in this worktree only and commits per item, with the fast suite green
  (`pytest -n auto`, PG unset). The frontend runs vitest, lint and build.
- No Postgres, ACC, Azure or live changes; I run the Postgres variants.
- At most 4 agents per wave (memory: chief-of-staff caps).
- Behavior stays identical for UCSF unless an item says otherwise.

### Wave 1a (parallel)
- **FE-1 crash + shell** (`RFITable.jsx`, new `ErrorBoundary.jsx`, `App.jsx`/`main.jsx`, `MainPage.jsx`,
  `ConfigTab.jsx`, `vite.config.js`, eslint config, setup/highlights files for U9):
  - U1 fix + app-level error boundary with Reload + `react/jsx-no-undef`;
  - L2 manualChunks + lazy pages; L6 lookups compare-before-set; D7 background effect;
  - U10 "Table columns"; U9 contrast. Uses impeccable + taste.
- **FE-2 feedback + a11y + hook tests** (`Toaster.jsx`, `useView.js`, `ReviewPanel.jsx`, `SyncStatus.jsx`,
  `NoticeLine.jsx`, `lib/syncStatus.js`, `ExportButton.jsx`, `lib/viewCache.js`, vitest jsdom setup):
  - U2 persistent live region; U4 decision toast with Undo; U5 full-sync confirm; U6 aria-live
    scope; U7 generic text; U8 export menu a11y; U14 aria-hidden;
  - P7 cache key per user; T9 jsdom + renderHook tests for useView.
- **BE-1 conditions + memory** (`conditions/engine.py`, `conditions/tags.py`, `conditions/model.py`,
  `fields.py`, `import_acc_export.py`, `obs.py`, `auth.py`):
  - F1 + D8 + R1 + D9 + R2 (+ X2 `value != value`, `fields.py` unused `buf`) + R4 + R5 (+ `defusedxml`
    dep: NO, the pyproject owner is the tooling agent; BE-1 only notes it).
- **BE-2 ACC robustness** (`acc/client.py`, `acc/stats.py`, `history.py`): C2 Retry-After up to 60 s
  plus a process-wide pause and a 429 count; C4 truncation flag plus warning on the client side
  (sync-side surfacing in wave 2); C3 activity shape check plus an unparseable count (returned, and
  logged loud); C5 clear log of a lost refresh plus a shorter token read timeout.

### Wave 1b (parallel, after 1a merges cleanly)
- **TOOL tooling + tests** (`pyproject.toml`, `poetry.lock`, `tests/conftest.py`, the non-hot tests
  named in T, `.github/workflows/*`, `.gitignore`, `.python-version`, `.nvmrc`, `frontend/package.json`
  engines):
  - T1, T2, T3 pytest-timeout, T4 autouse cache reset, T6, T7, T11, T12;
  - X2 ruff config (dev dep, F-class fixes in tests only), X5, X7, X9 (drop `--passWithNoTests`
    only if safe), defusedxml dep;
  - X3 new `ci.yml` (no deploy), O6 `-n auto` excluding timing in `v2-api.yml`, O1 deploy health
    wait requires `"db":true`.
- **DOCS** (`docs/**`, `README.md`, `CLAUDE.md` single-line fixes only):
  - P6 `docs/privacy.md`; P2/O7 restore runbook; O2 rollback runbook; O8 key rotation section;
  - X6 README quick-start + `docs/cli.md` (CLI detail copied, CLAUDE.md untouched except F7);
  - F7 draft in the ignored list; C9 supported browsers + browserslist (frontend/package.json:
    coordinate, TOOL owns package.json, so C9's browserslist goes to TOOL).

### Wave 2 (serial; hot backend files)
1. **APP routes** (`app.py`, `attachments.py`, `app_conditions.py`, `pyproject.toml` for orjson, `test_app.py`):
   - L1 orjson with equality test; L8 json_response on lookups / views / detail;
   - R3 download semaphore → 503 busy; R6 POST /sync cooldown for non-connect; P4 audit downloads
     (+ export audit route used by ExportButton);
   - T5 role × route matrix.
   - Carry-overs from wave 1a:
     - R2: map `ExportTooLarge` -> 413 with its own code (not `unreadable_file`).
     - R5: an auth/JWKS `ServiceUnavailable` must not log or answer "db_unavailable" (give it its
       own code).
     - C2: a download request must not sit through a process-wide 429 pause of up to 60 s; answer
       503 busy with Retry-After.
     - P7: App.jsx wires the user into viewCache if FE-2 needs it.
2. **SYNC/STORE** (`sync.py`, `pg_store.py`, `store.py`, `fakes.py`, `test_store_contract.py`):
   - D3 `error_text`; D5 warn once; C4 sync surfaces truncation as a warning; C3 surfaces the
     unparseable count as a warning;
   - P3 decision audit row; T8 contract tests for `rfi_versions`; X2 unused import.
   - Postgres variants are run by me.

### Wave 3 (serial; structure, behavior-preserving)
- **H4 + D1** app.py split (`runtime.py`/`scheduler.py`, `api_deps.py`, `app_fields.py`, env reads via
  `Settings`), re-exports keep test patch targets working or tests are updated.
- **H3** `rfi_rules.py`; **H7** migration lint test.
- **L7** detail prefetch (frontend).

### Release gate
- Full Postgres suite (2,200+), frontend tests, lint and build.
- One Codex + one Claude review of the whole branch, with one fix round (blocker/major only).
- `snapshot_cli` is not needed: views stay identical for UCSF (F1 changes only projects without a
  known Increment field). This is checked by the existing equivalence tests.
- Then report and ask the user to deploy.

## 3. Needs the user (not started)
| id | decision |
|---|---|
| U1 | deploy the crash fix alone ahead of the pass? (latent for UCSF today) |
| C1 | same ACC login on two projects: refuse, warn, or share one token per account |
| F2 | which tag forms count ("INCs 3 and 4", "Increments 3 & 4", "INC 1 - 3", "INC2-INC4", "thru"); changes signatures |
| F3 | INC 3 log: find Trade Partner / CCD # by field name per project? |
| F4/F5/F6 | legacy type pattern; Returned before Rec'd; stale Reject back to review |
| H1/H2 | new projects in conditions mode; retire legacy axes (catalog first) |
| U3/U11-13, U8b | header layout; Mark-all-seen undo; row tints; collapsed filters; export vs highlight filter |
| status lists, H9 | merge status-group lists; move prototype files |
| X1/X4 | dependency upgrades (Python CVEs incl. fastapi/starlette; exceljs) |
| O3/O4/O5 | B2 + metric alerts; Log Analytics; availability-test locations/cost |
| O2b/O7b/O8b | P0v3 + staging slot; restore drill, auto-grow, alert group; Key Vault purge protection |
| P1/P5/P9 | laptop dumps + .env.bak; audit_log grants; separate dev DB |
| C6/C7/C8, X8, O9 | drop account:read; non-US hubs; APS developer hub; SHA pins + Dependabot; branch protection |
| deferred | D2, D4, D6, H5, H6, H8, L3, L4, L5 (refactors/infra with no current bug) |

## 4. Status
- [x] Wave 1a (FE-1, FE-2, BE-1, BE-2 merged; wiring for P7/U4 by CoS)
- [x] Wave 1b (TOOL, DOCS merged; fast suite 2058 passed in ~28 s; vitest 575; lint, build green;
  quality worktree has its own node_modules now)
- Remaining ruff F findings for wave 2: pg_store.py:34, tests/fakes.py:40 unused import; test_app.py:1224 F541.
- [x] Wave 2 (APP routes, SYNC/STORE)
- [x] Wave 3 (app.py split: api_deps, app_fields, runtime, scheduler; rfi_rules; migration lint; detail prefetch)
- [x] Release gate: full Postgres suite 2579 passed; Codex + Claude reviews, one fix round (blank-page
  cap, stale detail copy, Undo version guard, 429 pause re-check, download slot held through streaming,
  zip audit lists included files, zip deadline from before the listing). Accepted as-is: orjson writes
  NaN as null (no cheap raise; jsonb cannot hold NaN), float exponent formatting differs (same values),
  single-file downloads have no deadline, one project's 429 pause slows other projects' ACC calls
  (bounded 60 s per attempt), bulk view-decision copies not audited, env reads not moved into Settings.
- [x] Post-gate fixes from production evidence (other session's overnight watch of 934c997):
  - 5 open RFIs with draftResponses rewritten every incremental (search shape never equals the
    detail; ~15 ACC calls/run, view_generation moved every 10 min). Root cause from read-only live
    queries; fixed in sync.py (the detail read decides; equal = no write, remembered).
  - Cold first view after a quiet night (7.2 s vs 8 s timeout): each project's default entry group
    and its last requested with_nya group stay in the pre-warm set; one pre-warm at startup.
- [x] Full sync rewrote ~6,300 rows nightly: ACC changes the volatile `hash` key daily and the full sync
  wrote every search row (guard compared raw jsonb). Fixed: one write rule for incremental and full
  sync (write only on a real change, volatile keys and member order ignored; detail read decides
  open rows; stale marks for reassignments, responses, attachment counts; retried on failure). Two
  Codex rounds, 6 findings fixed with failing-first tests. Expected next full sync: changed ~0-20.
- [x] Startup pre-warm lists projects through the pre-warm pool (Codex).
- [x] Final gate: full Postgres suite green after all fixes; fast 2349; vitest 589; ruff/lint/build.
- [ ] Next pass: older race where the reconcile stores a new detail before the open refresh compares
  rows (no history re-read; fails at HEAD too).
- [ ] **(you)** deploy: merge quality/pass-1 into v2.  - [ ] Wave 3  - [ ] Release gate
