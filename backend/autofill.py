"""Auto-filled NYA columns: the fill pass and the suggestions (spec
docs/superpowers/specs/2026-12-11-autofill-columns-design.md, decisions of 2026-12-11).

A project-scope RFI column with a rule (`internal_columns.check_autofill`) is computed per table
row of every RFI NYA took part in (marked, live, not ignored; review rounds as their own rows):
- `detail_refs` (Text): `detail_refs.scan` of title, question, the row's submitted responses
  (a round row: its window), the official response on the current row only;
- `attachments` (Files): the stored ACC attachments (`attachments.display_files`) whose shown
  name contains `contains` (case folded); a round row gets the files of its responses, files of
  no response go to round 1 (the RFI's plain row).

The pass (`run_pass`) is DB only: at the end of each sync run (after the rounds pass, under the
sync lock) and once after a rule is saved (`start_background`). It fills empty cells
(`set_internal_values_bulk`, never a cell a person cleared) and keeps the cells Auto-fill wrote
last current (`update_autofilled_values`); a cell a person wrote is theirs: what the rule finds
beyond it is offered as a suggestion on read (`suggestions`). Nothing here is a view input: the
pass state is config `autofill_pass` (in `VIEW_GENERATION_SKIP_CONFIG`)."""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

from backend import detail_refs
from backend import internal_columns as ic
from backend.attachments import display_files
from backend.rfi_columns import parse_ts

log = logging.getLogger(__name__)

AUTOFILL_BY = "autofill"
AUTOFILL_NAME = "Auto-fill"
STATE_KEY = "autofill_pass"
# the incremental read reaches back this far before the last pass's start (clock skew between
# instances writing `row_updated_at`)
SINCE_SLACK = timedelta(minutes=2)
LOCK_WAIT_SECONDS = 300.0  # a rule save's pass waits this long for the sync lock
LOCK_RETRY_SECONDS = 5.0
# cells a pass could not write (a live cell lock, a version moved under it) are tried again by
# the next passes even when their RFI did not change (`since` moves on); at most this many per
# column (a column read whole needs none: it reads every row anyway)
RETRY_MAX = 5_000


def rule_hash(rule) -> str:
    return hashlib.sha1(json.dumps(rule, sort_keys=True).encode()).hexdigest()[:16]


def rule_columns(store, project_id: str) -> list[dict]:
    """The project's live RFI columns carrying a rule."""
    return [c for c in store.list_internal_columns(project_id, kind="rfi")
            if c.get("autofill") and c.get("archivedAt") is None
            and c.get("scope") == "project"]


# ------------------------------------------------------------------ the rule's output (pure)

def _round_response_ids(data: dict, view) -> set[str] | None:
    """The response ids of a round row's window (None: the RFI's plain row = every file)."""
    if view is None:
        return None
    out = set()
    for r in (data or {}).get("responses") or []:
        if not isinstance(r, dict) or r.get("id") is None:
            continue
        try:
            at = parse_ts(r.get("createdAt"))
        except (TypeError, ValueError):
            at = None
        if at is not None and (view.start is None or at >= view.start) \
                and (view.end is None or at < view.end):
            out.add(str(r["id"]))
    return out


def _valid_file(f: dict) -> bool:
    """An ACC file a Files cell may hold (`ic.file_list`: a name with a zero-width character, a
    ref too long): one bad file must not make the bulk write refuse the whole column."""
    try:
        ic.file_list([f])
    except ic.InvalidValue:
        return False
    return True


def compute(rule: dict, data: dict, view, derived: dict | None, stats: dict | None = None):
    """The value the rule gives one table row (`view`: its `rfi_rounds.RoundView`, None for an
    RFI listed as one row), normalized as a cell value, None when nothing is found. `stats`:
    counts `files_dropped` (files a Files cell can't hold, left out)."""
    if rule.get("rule") == "detail_refs":
        refs = detail_refs.scan(data, start=view.start if view else None,
                                end=view.end if view else None,
                                official=view is None or view.is_current)
        return detail_refs.value(refs)
    if rule.get("rule") == "attachments":
        needle = str(rule.get("contains") or "").casefold()
        mine = _round_response_ids(data, view)
        out = []
        for f in display_files(derived) or []:
            if needle not in str(f.get("name") or "").casefold() or not f.get("ref"):
                continue
            if mine is not None:
                rid = f.get("responseId")
                if (rid is None and view.round_no != 1) or (rid is not None
                                                             and str(rid) not in mine):
                    continue
            item = {"src": "acc", "ref": f["ref"], "name": f["name"]}
            if _valid_file(item):
                out.append(item)
            elif stats is not None:
                stats["files_dropped"] = stats.get("files_dropped", 0) + 1
        return out[:ic.MAX_FILES] or None
    return None


def table_rows(stored) -> list[tuple[str, object]]:
    """(row key, RoundView or None) of one stored RFI's listed table rows."""
    from backend.views import expand_rounds

    out = []
    for x in expand_rounds(stored):
        if x.nya_first_seen_at is None:
            continue
        v = x.round_view
        out.append((v.key if v is not None else str(stored.data.get("id")), v))
    return out


# ------------------------------------------------------------------ the pass

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _candidates(store, project_id: str) -> set[str]:
    return {m["id"] for m in store.rfi_marks(project_id)
            if m["marked"] and not m["deleted"] and not m.get("ignored")}


def _rows(store, project_id: str, ids: set[str]) -> list[tuple[str, dict, object, dict]]:
    """(row key, RFI data, RoundView or None, derived row) of the listed rows of `ids`."""
    if not ids:
        return []
    got = store.rfi_rows_versioned(project_id, sorted(ids))
    derived = store.get_rfi_derived(project_id, list(got))
    out = []
    for rid, (_v, row, _scope) in got.items():
        for key, view in table_rows(row):
            out.append((key, row.data, view, derived.get(rid) or {}))
    return out


def _plan(rule: dict, rows, cells: dict[str, dict], stats: dict | None = None):
    """-> (fills [(key, value)], updates [(key, value or None, version)])."""
    fills, updates = [], []
    for key, data, view, derived in rows:
        value = compute(rule, data, view, derived, stats)
        cell = cells.get(key)
        mine = cell is not None and cell.get("updatedBy") == AUTOFILL_BY
        if cell is None or (cell.get("value") is None and mine):
            if value is not None:
                fills.append((key, value))
        elif mine and not (value is not None and ic.same_value(value, cell["value"])):
            updates.append((key, value, cell["version"]))
    return fills, updates


def _write(store, project_id: str, col: dict, fills, updates, run: dict, guard) -> dict:
    """-> counts {filled, updated, locked} and `retry`: the keys to try again next pass."""
    counts = {"filled": 0, "updated": 0, "locked": 0}
    retry: list[str] = []
    for i in range(0, len(fills), ic.BULK_MAX):
        guard()  # each batch is its own transaction: fence before every one
        got = store.set_internal_values_bulk(
            project_id, column_id=col["id"], items=fills[i:i + ic.BULK_MAX], by=AUTOFILL_BY,
            by_name=AUTOFILL_NAME, audit_run=run, refill_cleared_by=AUTOFILL_BY)
        counts["filled"] += len(got["written"])
        counts["locked"] += len(got["locked"])
        retry.extend(got["locked"])
    for i in range(0, len(updates), ic.BULK_MAX):
        guard()
        got = store.update_autofilled_values(
            project_id, column_id=col["id"], items=updates[i:i + ic.BULK_MAX], by=AUTOFILL_BY,
            by_name=AUTOFILL_NAME, audit_run=run)
        counts["updated"] += len(got["written"])
        counts["locked"] += len(got["locked"])
        # skipped = the cell moved under the pass (a person's write: the next plan leaves it)
        retry.extend(got["locked"])
        retry.extend(got["skipped"])
    return {**counts, "retry": retry}


def run_pass(store, project_id: str, *, guard, columns: list[str] | None = None,
             full_columns=(), run: dict | None = None, now=_now) -> dict:
    """One fill pass (DB only; the caller holds the project's sync lock). `guard()` raises
    when the lock is lost (`sync.Fenced`); called before every write transaction and before
    the state is saved. `columns`: only those (a rule save; the stored `since` is kept); None =
    every rule column (a sync run). A column is read whole when its rule changed since the last
    pass, it is in `full_columns`, no pass ran yet, or its last write was refused; else only the
    RFIs written since the last pass plus the column's retry keys (cells not written then).
    -> counts {filled, updated, locked, columns} and `refused`: columns whose write a value
    was refused for (nothing stored as done: read whole next pass)."""
    cols = [c for c in rule_columns(store, project_id)
            if columns is None or c["id"] in columns]
    state = store.get_config(project_id, STATE_KEY) or {}
    hashes = dict(state.get("rules") or {})
    retry = {k: list(v) for k, v in (state.get("retry") or {}).items()}
    since = parse_ts(state["since"]) if state.get("since") else None
    start = now()
    total = {"filled": 0, "updated": 0, "locked": 0, "columns": len(cols), "refused": 0}
    if cols:
        candidates = _candidates(store, project_id)
        full = {c["id"] for c in cols if c["id"] in full_columns or since is None
                or hashes.get(c["id"]) != rule_hash(c["autofill"])}
        changed = (candidates if since is None else
                   candidates & set(store.rfi_ids_changed_since(project_id, since - SINCE_SLACK)))
        again = {c["id"]: set(retry.get(c["id"]) or ()) for c in cols if c["id"] not in full}
        reread = changed | (candidates & {k.split("~", 1)[0] for ks in again.values()
                                          for k in ks})
        rows = _rows(store, project_id, candidates if full else reread)
        audit_run = {"source": "autofill", **(run or {})}
        for col in cols:
            cid = col["id"]
            these = rows if cid in full else [
                r for r in rows if r[0].split("~", 1)[0] in changed or r[0] in again[cid]]
            stats: dict = {}
            fills, updates = _plan(col["autofill"], these,
                                   store.internal_cells_meta(project_id, cid), stats)
            if stats.get("files_dropped"):
                log.warning("autofill %s column %s: %d ACC file(s) left out (not valid in a"
                            " Files cell)", project_id, cid, stats["files_dropped"])
            try:
                got = _write(store, project_id, col, fills, updates, audit_run, guard)
            except ic.InvalidValue as e:  # a value the column refuses: the batch wrote nothing
                log.warning("autofill %s column %s: a value was refused (%s); read whole next"
                            " pass", project_id, cid, e.code)
                total["refused"] += 1
                hashes.pop(cid, None)
                retry.pop(cid, None)
                continue
            except (KeyError, ValueError) as e:  # the column archived / gone meanwhile
                log.info("autofill %s column %s skipped: %s", project_id, cid, e)
                continue
            for k in ("filled", "updated", "locked"):
                total[k] += got[k]
            hashes[cid] = rule_hash(col["autofill"])
            keys = sorted(set(got["retry"]))[:RETRY_MAX]
            if keys:
                retry[cid] = keys
            else:
                retry.pop(cid, None)
    live = {c["id"] for c in rule_columns(store, project_id)}
    # a rule save's pass keeps the sync's `since` (it read only its own column)
    new_since = start if columns is None else since
    new_state = {"rules": {k: v for k, v in hashes.items() if k in live},
                 **({"since": new_since.isoformat()} if new_since is not None else {})}
    kept = {k: v for k, v in retry.items() if k in live}
    if kept:
        new_state["retry"] = kept
    if new_state != state:
        guard()
        store.set_config(project_id, STATE_KEY, new_state)
    log.info("autofill %s: %d column(s), %d filled, %d updated, %d locked, %d refused",
             project_id, total["columns"], total["filled"], total["updated"], total["locked"],
             total["refused"])
    return total


def start_background(store, project_id: str, column_id: str) -> threading.Thread:
    """A rule saved: one pass of that column, whole, on a daemon thread under the project's
    sync lock (waits up to LOCK_WAIT_SECONDS; a sync running then runs the pass at its end)."""
    from backend import sync_core
    from backend.sync import Fenced

    def work():
        try:
            with sync_core.waiting_sync_lock(store, project_id, time.sleep, LOCK_WAIT_SECONDS,
                                             LOCK_RETRY_SECONDS) as held:
                if held is None:
                    log.warning("autofill %s: sync lock never free; the next sync fills %s",
                                project_id, column_id)
                    return
                def guard() -> None:
                    if not held.alive():
                        raise Fenced("sync lock lost")

                run_pass(store, project_id, guard=guard, columns=[column_id],
                         full_columns=[column_id], run={"trigger": "rule_saved"})
        except Fenced:
            log.warning("autofill %s: sync lock lost during the pass; the next sync fills %s",
                        project_id, column_id)
        except Exception:  # noqa: BLE001 - the next sync's pass retries
            log.exception("autofill %s: pass after the rule save failed", project_id)

    t = threading.Thread(target=work, name=f"autofill-{project_id}", daemon=True)
    t.start()
    return t


# ------------------------------------------------------------------ suggestions (on read)

_SUGGEST_CACHE: OrderedDict = OrderedDict()
_SUGGEST_MAX = 20_000
_SUGGEST_MU = threading.Lock()


def _missing(rule: dict, found, cell_value) -> list:
    """What the rule found that the cell lacks: references compared loosely
    (`detail_refs.present`), files by ref."""
    if found is None:
        return []
    if rule.get("rule") == "detail_refs":
        have = detail_refs.present(cell_value)
        return [r for r in str(found).split(detail_refs.SEPARATOR)
                if detail_refs.fold(r) not in have]
    refs = {f.get("ref") for f in cell_value or [] if isinstance(f, dict)}
    return [f for f in found if f["ref"] not in refs]


_RULES_CACHE: dict = {}  # (store id, project) -> (internal_columns_stamp, rule columns)


def cached_rule_columns(store, project_id: str, stamp: str | None) -> list[dict]:
    """`rule_columns`, reused while the project's `internal_columns_stamp` is `stamp` (the rows
    request reads the stamp anyway: no extra read per request)."""
    if stamp is None:
        return rule_columns(store, project_id)
    key = (id(store), project_id)
    got = _RULES_CACHE.get(key)
    if got is not None and got[0] == stamp:
        return got[1]
    cols = rule_columns(store, project_id)
    _RULES_CACHE[key] = (stamp, cols)
    return cols


def suggestions(store, project_id: str, rows: list[dict], keys: list[str], stored, *,
                columns_stamp: str | None = None) -> None:
    """Adds `_suggest = {nya key: [values]}` to the rows (per-request copies, after the
    overlay) whose cell in a rule column was written by a person and lacks some of the rule's
    output (minus the values dismissed on that cell). `stored(rfi ids) -> {rfi id: (version,
    StoredRfi)}` reads the rows' RFIs (the view's row snapshot). One read of the columns, one of
    the dismissed values, one of the RFIs' derived rows (attachments rules only)."""
    by_key = {ic.KEY_PREFIX + c["id"]: c
              for c in cached_rule_columns(store, project_id, columns_stamp)}
    cols = [by_key[k] for k in keys if k in by_key]
    if not cols or not rows:
        return
    owned = [r for r in rows if any(r.get(ic.KEY_PREFIX + c["id"]) is not None for c in cols)]
    if not owned:
        return
    # the stored cells (the rows carry raw JSON fragments): Auto-fill's own get no suggestion
    owned_keys = [r.get("id") for r in owned]
    cells = {c["id"]: store.internal_cells_meta(project_id, c["id"], owned_keys) for c in cols}
    rids = {str(r.get("rfiId") or r.get("id")).split("~", 1)[0] for r in owned}
    got = stored(rids)
    files = (store.get_rfi_derived(project_id, list(got))
             if any(c["autofill"]["rule"] == "attachments" for c in cols) else {})
    dismissed = store.autofill_dismissed(project_id, [c["id"] for c in cols], owned_keys)
    for r in owned:
        key = r.get("id")
        rid = str(r.get("rfiId") or key).split("~", 1)[0]
        if rid not in got:
            continue
        version, stored_rfi = got[rid]
        views = dict(table_rows(stored_rfi))
        for c in cols:
            nk = ic.KEY_PREFIX + c["id"]
            cell = cells[c["id"]].get(key)
            if (r.get(nk) is None or cell is None or cell.get("value") is None
                    or cell.get("updatedBy") == AUTOFILL_BY):
                continue
            rule = c["autofill"]
            cache_key = (project_id, c["id"], key, version, rule_hash(rule))
            with _SUGGEST_MU:
                found = _SUGGEST_CACHE.get(cache_key, _SUGGEST_CACHE)
            if found is _SUGGEST_CACHE:
                found = compute(rule, stored_rfi.data, views.get(key), files.get(rid) or {})
                with _SUGGEST_MU:
                    _SUGGEST_CACHE[cache_key] = found
                    while len(_SUGGEST_CACHE) > _SUGGEST_MAX:
                        _SUGGEST_CACHE.popitem(last=False)
            gone = dismissed.get((c["id"], key), set())
            if rule.get("rule") == "detail_refs":  # folded, as `_missing` compares them
                gone = {detail_refs.fold(g) for g in gone}
                extra = [x for x in _missing(rule, found, cell["value"])
                         if detail_refs.fold(x) not in gone]
            else:
                extra = [x for x in _missing(rule, found, cell["value"]) if x["ref"] not in gone]
            if extra:
                r.setdefault("_suggest", {})[nk] = extra
