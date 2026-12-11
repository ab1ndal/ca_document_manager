# Overdue reporting in the "Engineer assigned" strip — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The strip says how many RFIs are overdue (each once), against which date, how late the
oldest is, and filters to them with days late per row.

**Architecture:** `people_tally.counts` adds one deduplicated `overdue` summary to the Person part
(the route passes it through unchanged). The frontend strip renders a headline from it, folds
lateness into person chips, and its overdue filters carry `daysLate`; `MainPage` puts `_daysLate`
on the filtered rows and orders them worst first; `RfiNumberCell` shows "N days late".

**Tech Stack:** Python 3.13 / FastAPI / pytest; React + Vite + vitest + Testing Library, AG Grid.

**Spec:** `docs/superpowers/specs/2026-12-11-overdue-strip-design.md`

## Global Constraints

- Overdue rule unchanged: `nya_ball.overdue_day` + `nya_ball.is_overdue` with the project's "Overdue by"; due today is not overdue.
- Days late = calendar days from the overdue day to today (PT), always >= 1 for an overdue RFI.
- Each RFI (row id; review rounds: row key, `people_tally.row_id`) counted once in the summary, whatever its team.
- Payload: RFI row ids and numbers only; never a person id, never a due date.
- Words: headline `With NYA now: {total} · {awaiting} awaiting · {n} overdue (past {Due (ACC)|NYA due (calculated)}, oldest {d} day(s))`; chip `{awaiting} ({n} late)`; row tag `{d} day(s) late`; pill `Filtered: overdue ({n})`; link `change`.
- The date name comes from `lib/dashboard.js` `dueColumnName(overdueBy)` (no second copy).
- Commit only on a green fast suite (`poetry run pytest -n auto`, `PG_TEST_DB` unset) and green `npm test` for touched frontend files.
- `backend/VERSION` 2.13.0 -> 2.13.1 (patch).

## Review Focus

1. A team RFI that is also late shows once in the headline count while each member's chip still counts it — test in Task 1 (`test_tally_overdue_summary_team_rfi_once`).
2. Review round rows: summary keyed by row key, not bare RFI id — test in Task 1 (`test_tally_overdue_summary_uses_row_key`).
3. "Overdue by" = review time and no "Received by NYA": no overdue day, so not in the summary — test in Task 1 (`test_tally_overdue_summary_review_time_without_received`).
4. Counts refresh to 0 overdue while "Show overdue" is on: filter drops (no empty table stuck) — test in Task 2 (`filterIds overdue returns null at 0`).
5. Overdue filter on but the user re-sorted the grid: rows still carry the "N days late" tag — test in Task 4 (tag rendered from row data, not from order).

---

### Task 1: Backend overdue summary

**Files:**
- Modify: `backend/people_tally.py` (`counts`, its docstring)
- Test: `tests/test_people_tally.py`, `tests/test_app_internal.py` (route)

**Interfaces:**
- Produces: `counts(...)["overdue"] == {"count": int, "rfiIds": list[str], "daysLate": dict[str, int], "oldestDays": int | None}`; `rfiIds` ordered most late first, ties by row id; `daysLate` keys = `rfiIds`.

- [ ] **Step 1: Write failing tests in `tests/test_people_tally.py`** (helpers `item`, `PEOPLE`, `TODAY` = 2026-11-20 exist)

```python
def test_tally_overdue_summary_team_rfi_once():
    out = counts([item("r1", due="2026-11-10"), item("r2", due="2026-11-18"), item("r3")],
                 {"r1": [ES, AZ], "r2": [ES]}, PEOPLE, today=TODAY, ball=BALL)
    assert out["overdue"] == {"count": 2, "rfiIds": ["r1", "r2"],
                              "daysLate": {"r1": 10, "r2": 2}, "oldestDays": 10}
    assert by_label(out)["Ana Zhou (AZ)"]["overdueIds"] == ["r1"]

def test_tally_overdue_summary_includes_unassigned_excludes_answered_and_closed():
    out = counts([item("r1", due="2026-11-10"), item("r2", due="2026-11-10", answered=True),
                  item("r3", due="2026-11-10", status="closed")], {}, PEOPLE, today=TODAY, ball=BALL)
    assert out["overdue"]["rfiIds"] == ["r1"]

def test_tally_overdue_summary_empty():
    out = counts([item("r1", due="2026-11-20")], {}, PEOPLE, today=TODAY, ball=BALL)
    assert out["overdue"] == {"count": 0, "rfiIds": [], "daysLate": {}, "oldestDays": None}

RT5 = review_time.ReviewTime(5, review_time.BUSINESS)
BALL_RT = Ball(user_id=NYA_USER_ID, overdue_by=review_time.REVIEW, review_time=RT5)

def test_tally_overdue_summary_review_time():
    # item() received = BASE_TIME + 1 day = 2026-11-02 (PT); ACC due ignored under review time
    out = counts([item("r1", due="2026-11-19")], {}, PEOPLE, today=TODAY, ball=BALL_RT)
    due = review_time.due_date(date(2026, 11, 2), RT5)
    assert out["overdue"]["daysLate"] == {"r1": (TODAY - due).days}

def test_tally_overdue_summary_review_time_without_received():
    it = item("r1", due="2026-11-01")
    out = counts([TallyItem(it.rfi, None)], {}, PEOPLE, today=TODAY, ball=BALL_RT)
    assert out["overdue"]["count"] == 0

def test_tally_overdue_summary_uses_row_key():
    it = item("r1", due="2026-11-10")
    out = counts([TallyItem(it.rfi, it.received_at, row_id="r1~2")], {}, PEOPLE,
                 today=TODAY, ball=BALL)
    assert out["overdue"]["rfiIds"] == ["r1~2"]
```

(`from backend import review_time` at the top of the test file; `BUSINESS` / `REVIEW` are its constants.)

- [ ] **Step 2: Run** `poetry run pytest tests/test_people_tally.py -v` — expected: the new tests FAIL with `KeyError: 'overdue'`.

- [ ] **Step 3: Implement in `counts`.** In the existing per-item loop, when `overdue` is true record `rid -> (today - due).days`; after the loop add `out["overdue"]` sorted by `(-days, rid)`. Update the docstring's payload line.

- [ ] **Step 4: Route test** in `tests/test_app_internal.py`, next to `test_column_tally_counts_match_group`: `test_column_tally_overdue_summary` — one overdue RFI in group 1, response `person.overdue.count == 1`, its id in `rfiIds`, `daysLate[id] >= 1`, and the JSON contains no person id (reuse that file's id-leak pattern from `test_column_tally_no_ids_outside_rfi_lists`).

- [ ] **Step 5: Run** `poetry run pytest tests/test_people_tally.py tests/test_app_internal.py -k tally -v` — expected PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/people_tally.py tests/test_people_tally.py tests/test_app_internal.py
git commit -m "feat(tally): one overdue summary per strip, each RFI once, with days late"
```

### Task 2: Strip words and filter resolution

**Files:**
- Modify: `frontend/src/lib/personTally.js`
- Test: `frontend/src/lib/__tests__/personTally.test.js`

**Interfaces:**
- Consumes: Task 1's `person.overdue`.
- Produces:
  - `chipCount(entry) -> string`: `"26 (7 late)"`, `"9"` when no overdue.
  - `chipName(entry, noun)` unchanged in meaning ("AM: 26 awaiting, 7 overdue. Show these RFIs").
  - `headlineParts(data) -> {total, awaiting, overdue, oldestDays, dueName} | null` (`total` = `data.groupTotal`; `awaiting` = `groupTotal - person.answeredWaiting.count`; `dueName` = `dueColumnName(data.overdueBy)`; null without `person`).
  - `overdueWords(n, dueName, oldestDays) -> string`: `"17 overdue (past Due (ACC), oldest 36 days)"`; `"1 overdue (past Due (ACC), oldest 1 day)"`.
  - `daysLateWords(d) -> string`: `"1 day late"`, `"36 days late"`.
  - `OVERDUE_FILTER_KEY = "overdue"`; `filterIds(data, {key: "overdue"})` -> `person.overdue.rfiIds` or null when count 0.
  - `daysLateFor(data) -> Record<string, number>` = `person.overdue.daysLate` or `{}`.

- [ ] **Step 1: Write failing tests** for each function above with the exact strings listed, plus `filterIds overdue returns null at 0`, plus `filterPillText({short: "overdue", ids: [..17]})` -> `"Filtered: overdue (17)"` (existing function, new use).
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/lib/__tests__/personTally.test.js` — expected FAIL (missing exports / old chip text).
- [ ] **Step 3: Implement** the exports in `lib/personTally.js`; import `dueColumnName` from `@/lib/dashboard`. Update existing chip-text assertions that expected `"12 · 3 overdue"`.
- [ ] **Step 4: Run** the same command — expected PASS.
- [ ] **Step 5: Commit** `feat(tally): headline, late-in-chip and overdue filter words`.

### Task 3: Strip component — headline, chips, change link

**Files:**
- Modify: `frontend/src/components/internal/PersonTally.jsx` (has NUL bytes: edit with a shell command that keeps its encoding, or confirm with the user before converting), `frontend/src/pages/MainPage.jsx` (pass `canChangeOverdueBy`)
- Test: `frontend/src/components/__tests__/personTally.render.test.jsx`

**Interfaces:**
- Consumes: Task 2 exports.
- Produces: new prop `canChangeOverdueBy: boolean` (MainPage: `can(project, "edit_settings") && can(project, "manage_members")`, the setup page needs `manage_members`); filters it emits for overdue carry `daysLate`: `{key: "overdue", overdue: true, short: "overdue", ids, daysLate}` for the headline and `{...personFilter, overdue: true, daysLate: <subset of daysLateFor(data) for the chip's overdueIds>}` for a chip's late part.

- [ ] **Step 1: Write failing render tests:** headline text `With NYA now: 94 · 74 awaiting · 17 overdue (past Due (ACC), oldest 36 days)` from a fixture; overdue part absent at 0; "Show overdue" button calls `onFilter` with `key: "overdue"`, 17 ids and `daysLate`; chip shows `26 (7 late)` and its late button filters with `overdue: true` + `daysLate`; `change` link (href `?project=<id>&page=setup#document-types`) only with `canChangeOverdueBy`.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/components/__tests__/personTally.render.test.jsx` — expected FAIL.
- [ ] **Step 3: Implement** the headline row above the chips, the chip change (one chip, late part its own button inside, the red tone only on the late part), the link; pass the prop from `MainPage.jsx:1634`.
- [ ] **Step 4: Run** the same command — expected PASS.
- [ ] **Step 5: Commit** `feat(tally): overdue headline, late count inside chips, Overdue by link`.

### Task 4: Days late on filtered rows

**Files:**
- Modify: `frontend/src/pages/MainPage.jsx` (`tableRows` / `inTally`, ~line 947), `frontend/src/components/RFITable.jsx` (`RfiNumberCell`, line 122)
- Test: `frontend/src/components/__tests__/` — the existing `RfiNumberCell` test file (`grep -rl RfiNumberCell frontend/src/components/__tests__`), and `frontend/src/pages/__tests__/` for MainPage ordering if a MainPage tally test exists, else a pure helper test.

**Interfaces:**
- Consumes: filter `daysLate` from Task 3.
- Produces: `withDaysLate(rows, daysLate) -> rows` (pure, in `lib/personTally.js`): rows whose `String(id)` is in `daysLate` get `_daysLate: n`, returned ordered by `_daysLate` desc then original order; rows untouched when `daysLate` is null.

- [ ] **Step 1: Write failing tests:** `withDaysLate` orders `[a:2, b:10, c:none]` -> `b, a, c` and leaves rows without a map unchanged; `RfiNumberCell` with `data._daysLate = 36` renders `36 days late`, with none renders no tag (plain, revision and round rows).
- [ ] **Step 2: Run** the two test files — expected FAIL.
- [ ] **Step 3: Implement** `withDaysLate`; in MainPage apply it to `tableRows` only when `tallyFilter?.overdue`; in `RfiNumberCell` render the tag as a muted red second line under the number (`daysLateWords`) in every branch.
- [ ] **Step 4: Run** the tests — expected PASS. Then check by hand (`npm run dev`, local DB, UCSF INC 3): Show overdue lists 17-ish RFIs worst first with tags; re-sorting by a column keeps the tags.
- [ ] **Step 5: Commit** `feat(tally): days late on rows while filtered to overdue`.

### Task 5: Docs, version, full checks

**Files:**
- Modify: `CLAUDE.md` (the `GET /views/{v}/column-tally` sentence: add the `overdue` summary), `backend/VERSION` (2.13.1)

- [ ] **Step 1:** Edit the docs and version.
- [ ] **Step 2: Run** `poetry run pytest -n auto` — expected all pass; `cd frontend && npm test -- --run && npm run lint && npm run build` — expected pass.
- [ ] **Step 3: Commit** `docs(tally): overdue summary; 2.13.1`.
