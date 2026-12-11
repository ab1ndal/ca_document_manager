import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { internalValuesFor } from "@/lib/api";
import { LIMITS, displayInternal, sameInternalValue } from "@/lib/internalColumns";
import { mergePeopleMaps } from "@/lib/people";
import { CONFLICT_MARK, NOT_SAVED, backSentence, changeTime, heldLine } from "@/lib/internalEditing";
import { lockOnCell, panelChangedLine } from "@/lib/cellLocks";
import { formatDate } from "@/lib/dates";
import { useItemKind } from "@/hooks/useItemKind";
import LockChip from "@/components/internal/LockChip.jsx";
import TakeOverDialog from "@/components/internal/TakeOverDialog.jsx";
import IdleCountdown from "@/components/internal/IdleCountdown.jsx";
import { PersonPopover } from "@/components/internal/PersonPicker.jsx";
import { DISMISS_FAILED, dismissValue, remainingSuggestions, suggestionLabel, withSuggestions } from "@/lib/autofill";

const FETCH_TIMEOUT_MS = 8000;
const inputClass =
  "w-full rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600 disabled:bg-slate-50 disabled:text-slate-500 read-only:bg-slate-50 read-only:text-slate-600";

// Stored value <-> form control value.
const toDraft = (column, v) => {
  if (v === null || v === undefined) return "";
  if (column.type === "yesno") return v ? "yes" : "no";
  return String(v);
};
const fromDraft = (column, d) => {
  if (column.type === "yesno") return d === "" ? null : d === "yes";
  if ((column.type === "choice" || column.type === "date") && d === "") return null;
  return d;
};

const isTrunc = (row, key) => Array.isArray(row?._internalTrunc) && row._internalTrunc.includes(key);

function Editor({ column, id, value, onChange, disabled, readOnly, describedBy }) {
  const common = {
    id,
    disabled,
    readOnly,
    "aria-readonly": readOnly ? "true" : undefined,
    "aria-describedby": describedBy,
    className: inputClass,
    value,
    onChange: (e) => onChange(e.target.value),
  };
  if (column.type === "notes") return <textarea rows={4} maxLength={LIMITS.notes} {...common} />;
  if (column.type === "date") return <input type="date" {...common} />;
  if (column.type === "number") return <input type="text" inputMode="decimal" {...common} />;
  if (column.type === "yesno") {
    return (
      <select {...common}>
        <option value="">—</option>
        <option value="yes">Yes</option>
        <option value="no">No</option>
      </select>
    );
  }
  if (column.type === "choice") {
    const options = (column.options || []).filter((o) => !o.retired || o.id === value);
    return (
      <select {...common}>
        <option value="">— None —</option>
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {displayInternal(column, o.id)}
          </option>
        ))}
      </select>
    );
  }
  return <input type="text" maxLength={LIMITS.text} {...common} />;
}

/** "Copy my text": the kept text of an edit that wasn't saved, to paste elsewhere. */
function CopyMine({ column, value }) {
  return (
    <Button type="button" size="sm" variant="ghost" onClick={() => navigator.clipboard?.writeText(displayInternal(column, value) ?? "")}>
      Copy my text
    </Button>
  );
}

/**
 * One NYA field. The input is always open, so the cell is reserved when the draft first
 * becomes dirty (never on focus: tabbing through must not reserve cells) and freed on Save (the
 * save carries the reservation), on a revert to clean and on leaving a clean field. The draft
 * keeps the value it started from (`pinned`): a teammate's newer value replaces a clean field
 * but never a dirty draft, which says so and is saved against its own base (the conflict review
 * then shows both). A field someone else edits is read-only with the reason (never disabled).
 */
/**
 * What the column's auto-fill rule found that this person-written field lacks (`suggest` of the
 * values read): each with Add (a normal save of the value plus it) and Dismiss (never suggested
 * again on this cell), plus Add all.
 */
function Suggestions({ column, items, busy, onAdd, onDismiss }) {
  const [failed, setFailed] = useState(false);
  const dismiss = async (item) => {
    setFailed(false);
    try {
      await onDismiss(column, [item]);
    } catch {
      setFailed(true);
    }
  };
  return (
    <div className="space-y-1 rounded-md border border-sky-200 bg-sky-50 p-2 text-xs text-slate-800">
      <ul aria-label="Found in ACC, not in this field" className="space-y-1">
        {items.map((item) => (
          <li key={dismissValue(item)} className="flex flex-wrap items-center gap-2">
            <span className="min-w-0 break-words">{suggestionLabel(item)}</span>
            <Button type="button" size="sm" variant="outline" disabled={busy} aria-label={`Add ${suggestionLabel(item)}`} onClick={() => onAdd([item])}>
              Add
            </Button>
            {onDismiss ? (
              <Button type="button" size="sm" variant="ghost" disabled={busy} aria-label={`Dismiss ${suggestionLabel(item)}`} onClick={() => dismiss(item)}>
                Dismiss
              </Button>
            ) : null}
          </li>
        ))}
      </ul>
      {items.length > 1 ? (
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => onAdd(items)}>
          Add all
        </Button>
      ) : null}
      {failed ? <p className="font-medium text-amber-800">{DISMISS_FAILED}</p> : null}
    </div>
  );
}

function FieldRow({
  column, rfiId, row, fetched, edit, canEdit, onSave, onRetry, onDiscard, onDismiss,
  lock, cellLock, canTakeOver, onTakeOver, lockEditing, people = undefined, personPicker = null,
}) {
  const id = useId();
  const lockLineId = useId();
  const [pinned, setPinned] = useState(null); // the stored field the dirty draft started from
  const base = pinned ?? fetched;
  const stored = base?.value ?? null;
  const shown = edit ? edit.value : stored;
  const [draft, setDraft] = useState(toDraft(column, shown));
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const type = column.type;
  // a new shown value / type resets the draft (adjusted during render, not in an effect)
  const [draftFor, setDraftFor] = useState({ type, shown });
  if (draftFor.type !== type || !Object.is(draftFor.shown, shown)) {
    setDraftFor({ type, shown });
    setDraft(toDraft({ type }, shown));
  }
  const dirty = draft !== toDraft(column, shown);
  const lockedByOther = !!lock && !dirty;

  const formRef = useRef(null);
  const lockRef = useRef(null); // this field's reservation handle (another field's save never ends it)
  const latest = useRef({});
  useEffect(() => {
    latest.current = { draft, fetched };
  });

  // `entry` = {handle} of a reservation this field began (the hook's editor handle)
  const release = (entry = lockRef.current) => {
    if (entry === lockRef.current) {
      setPinned(null);
      lockRef.current = null;
    }
    if (entry) cellLock?.end?.(entry.handle ?? undefined);
  };
  const change = (v) => {
    if (lockedByOther) return; // a select ignores readOnly
    setDraft(v);
    latest.current.draft = v;
    const clean = v === toDraft(column, shown);
    if (!clean && !pinned) {
      const from = fetched ?? { value: null, version: null };
      setPinned(from);
      lockRef.current = !cellLock?.begin ? null : { handle: null };
      const handle = cellLock?.begin?.({
        row: row ?? { id: rfiId },
        column,
        original: from.value ?? null,
        readEditorValue: () => fromDraft(column, latest.current.draft),
        // refused / taken over: back to the stored value (the typed text becomes a held edit)
        cancelEditor: () => {
          lockRef.current = null;
          setPinned(null);
          setDraft(toDraft(column, latest.current.fetched?.value ?? null));
        },
        commitEditor: () => formRef.current?.requestSubmit?.(),
        editorEl: () => formRef.current,
      });
      if (lockRef.current) lockRef.current.handle = handle ?? null;
    } else if (clean && pinned) {
      release();
    }
  };
  const save = async () => {
    setBusy(true);
    const from = pinned ?? fetched;
    const entry = lockRef.current; // the reservation this save carries
    try {
      const opts = cellLock?.saveOptions?.(rfiId, column.id);
      const args = [column, fromDraft(column, draft), from?.version ?? null, from?.value ?? null];
      await onSave(...(opts ? [...args, opts] : args));
    } finally {
      setBusy(false);
      // only this save's own reservation: a field opened meanwhile keeps its own
      release(entry);
    }
  };
  // Add auto-fill suggestions: a normal save of the stored value plus them
  const addSuggested = async (items) => {
    setBusy(true);
    try {
      const opts = cellLock?.saveOptions?.(rfiId, column.id);
      const args = [column, withSuggestions(column, stored, items), base?.version ?? null, stored];
      await onSave(...(opts ? [...args, opts] : args));
    } finally {
      setBusy(false);
    }
  };
  const suggested = canEdit && !dirty && !lockedByOther && !edit && Array.isArray(fetched?.suggest) ? fetched.suggest : [];
  // A Person field: the picker opens in a popover; opening reserves the cell (as the grid's
  // editor does), a close without a save frees it, Done saves with the reservation.
  const [pickerOpen, setPickerOpen] = useState(false);
  const pickerTeam = useRef(null);
  const pickerFrom = useRef(null);
  const savePerson = async (value, allowInactive = false) => {
    const from = pickerFrom.current ?? fetched;
    const entry = lockRef.current;
    if (sameInternalValue(from?.value ?? null, value ?? null)) {
      setPickerOpen(false);
      pickerFrom.current = null;
      release(entry);
      return;
    }
    setBusy(true);
    try {
      const opts = { ...(cellLock?.saveOptions?.(rfiId, column.id) || {}), ...(allowInactive ? { allowInactive: true } : {}) };
      const args = [column, value ?? null, from?.version ?? null, from?.value ?? null];
      await onSave(...(Object.keys(opts).length ? [...args, opts] : args));
    } finally {
      setBusy(false);
      setPickerOpen(false);
      pickerFrom.current = null;
      release(entry);
    }
  };
  const openPicker = (open) => {
    if (!open) {
      setPickerOpen(false);
      if (!busy) {
        pickerFrom.current = null;
        release();
      }
      return;
    }
    if (lockedByOther || busy) return;
    const from = fetched ?? { value: null, version: null };
    pickerFrom.current = from;
    pickerTeam.current = from.value ?? null;
    setPinned(from);
    lockRef.current = !cellLock?.begin ? null : { handle: null };
    const handle = cellLock?.begin?.({
      row: row ?? { id: rfiId },
      column,
      original: from.value ?? null,
      readEditorValue: () => pickerTeam.current,
      // refused / taken over: the picker closes (the chosen team becomes a held edit)
      cancelEditor: () => {
        lockRef.current = null;
        pickerFrom.current = null;
        setPinned(null);
        setPickerOpen(false);
      },
      commitEditor: () => void savePerson(pickerTeam.current),
      editorEl: () => document.getElementById(id),
    });
    if (lockRef.current) lockRef.current.handle = handle ?? null;
    setPickerOpen(true);
  };
  const theirsNewer = !!pinned && (fetched?.version ?? 0) > (pinned.version ?? 0);
  const who = fetched?.updatedBy;
  const held = edit?.status === "held" ? heldLine(edit, !!lock) : null;
  const mine = lockEditing && lockEditing.itemId === rfiId && lockEditing.key === column.key ? lockEditing : null;
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="text-xs font-semibold text-slate-700">
        {column.name}
      </label>
      {canEdit && lock ? (
        <LockChip
          id={lockLineId}
          lock={lock}
          inGrid={false}
          canTakeOver={canTakeOver}
          onAction={
            lock.otherTab
              ? () => onTakeOver?.(row ?? { id: rfiId }, column).then((ok) => ok && document.getElementById(id)?.focus())
              : canTakeOver
                ? () => setAsking(true)
                : undefined
          }
        />
      ) : null}
      {canEdit && type === "person" ? (
        <PersonPopover
          id={id}
          columnName={column.name}
          value={shown}
          labels={people}
          people={personPicker?.people ?? null}
          canSeeInactive={!!personPicker?.canSeeInactive}
          canManage={!!personPicker?.canManage}
          loading={!!personPicker?.loading}
          error={personPicker?.error ?? null}
          onRetry={personPicker?.reload}
          onOpenSetup={personPicker?.onOpenSetup ?? undefined}
          open={pickerOpen}
          onOpenChange={openPicker}
          onChange={(team) => {
            pickerTeam.current = team.length ? team : null;
          }}
          onSave={(value, { allowInactive }) => savePerson(value, allowInactive)}
          readOnly={lockedByOther}
          describedBy={lockedByOther ? lockLineId : undefined}
          busy={busy}
        />
      ) : canEdit ? (
        <form
          ref={formRef}
          className="flex items-start gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (dirty && !busy) save();
          }}
          onBlur={(e) => {
            // leaving a clean field frees it
            if (!e.currentTarget.contains(e.relatedTarget) && pinned && !dirty) release();
          }}
        >
          <Editor
            column={column}
            id={id}
            value={draft}
            onChange={change}
            disabled={busy}
            readOnly={lockedByOther}
            describedBy={lockedByOther ? lockLineId : undefined}
          />
          {dirty ? (
            <Button type="submit" size="sm" disabled={busy}>
              {busy ? "Saving…" : "Save"}
            </Button>
          ) : null}
        </form>
      ) : (
        <p id={id} className="whitespace-pre-wrap text-sm text-slate-900">
          {displayInternal(column, shown, people) ?? <span className="text-slate-400">—</span>}
        </p>
      )}
      {mine ? <IdleCountdown editing={mine} anchor={() => formRef.current} /> : null}
      {suggested.length ? (
        <Suggestions column={column} items={suggested} busy={busy} onAdd={addSuggested} onDismiss={onDismiss} />
      ) : null}
      {theirsNewer && dirty ? (
        <p className="text-xs font-medium text-amber-800">{panelChangedLine(fetched?.updatedBy)}</p>
      ) : who ? (
        <p className="text-xs text-slate-500">
          Changed by {who}
          {fetched?.updatedAt ? `, ${changeTime(fetched.updatedAt)}` : ""}
        </p>
      ) : null}
      {edit?.status === "failed" ? (
        <p className="flex items-center gap-2 text-xs font-medium text-amber-800">
          {NOT_SAVED}
          <Button type="button" size="sm" variant="outline" onClick={() => onRetry(column)}>
            Retry
          </Button>
        </p>
      ) : null}
      {held ? (
        <div className="space-y-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
          <p className="font-medium">{held.text}</p>
          <p className="whitespace-pre-wrap text-slate-800">Yours: {displayInternal(column, edit.value, people) ?? "—"}</p>
          <div className="flex flex-wrap gap-2">
            <Button type="button" size="sm" variant="outline" onClick={() => onRetry(column)}>
              Retry
            </Button>
            <Button type="button" size="sm" variant="outline" onClick={() => onDiscard(column)}>
              Keep theirs
            </Button>
            <CopyMine column={column} value={edit.value} />
          </div>
        </div>
      ) : null}
      {edit?.status === "conflict" ? (
        <div className="space-y-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
          <p className="font-medium">
            {CONFLICT_MARK}
            {edit.reason === "column_archived"
              ? ": this column was archived."
              : edit.theirs?.updatedBy
                ? `: ${edit.theirs.updatedBy} changed it${edit.theirs.updatedAt ? ` at ${changeTime(edit.theirs.updatedAt)}` : ""} to "${displayInternal(column, edit.theirs.value, people) ?? "—"}".`
                : "."}
          </p>
          <p className="whitespace-pre-wrap text-slate-800">Yours: {displayInternal(column, edit.value, people) ?? "—"}</p>
          <div className="flex flex-wrap gap-2">
            {edit.reason !== "column_archived" ? (
              <>
                <Button type="button" size="sm" variant="outline" onClick={() => onDiscard(column)}>
                  Keep theirs
                </Button>
                <Button type="button" size="sm" variant="outline" onClick={() => onRetry(column)}>
                  Use mine
                </Button>
              </>
            ) : null}
            <CopyMine column={column} value={edit.value} />
          </div>
        </div>
      ) : null}
      {canTakeOver && lock && !lock.otherTab ? (
        <TakeOverDialog
          open={asking}
          name={lock.name}
          onCancel={() => setAsking(false)}
          onConfirm={() => {
            setAsking(false);
            void onTakeOver?.(row ?? { id: rfiId }, column);
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            document.getElementById(id)?.focus();
          }}
        />
      ) : null}
    </div>
  );
}

/**
 * The fetched fields with teammates' newer values from the view's rows (live updates) laid
 * over them: a newer version replaces the fetched one, except a shortened Notes preview, which
 * is read in full first (`InternalFields` re-reads it).
 */
function withLive(fields, row, lastChange, rfiId, columns) {
  if (!row?._internal) return fields;
  let out = fields;
  for (const c of columns || []) {
    const version = row._internal[c.key];
    const cur = fields[c.key];
    if (!(version > (cur?.version ?? 0)) || isTrunc(row, c.key)) continue;
    const change = lastChange?.[`${rfiId}|${c.key}`];
    if (out === fields) out = { ...fields };
    out[c.key] = withoutHeld({
      ...(cur || { key: c.key }),
      value: row[c.key] ?? null,
      version,
      updatedBy: change?.updatedBy ?? cur?.updatedBy ?? null,
      updatedAt: change?.updatedAt ?? cur?.updatedAt ?? null,
    }, c);
  }
  return out;
}

/** A field without the auto-fill suggestions its (new) value already holds. */
function withoutHeld(field, column) {
  if (!Array.isArray(field.suggest)) return field;
  return { ...field, suggest: remainingSuggestions(column, field.value, field.suggest) };
}

/** A polite status line inside the panel (screen readers only); each announcement is said once. */
function PanelStatus({ announcement }) {
  const ref = useRef(null);
  const [since] = useState(() => Date.now()); // an announcement from before the panel opened is not said
  useEffect(() => {
    if (!ref.current || !announcement?.text) return;
    if (Number.isFinite(announcement.at) && announcement.at < since) return;
    ref.current.textContent = announcement.text;
  }, [announcement, since]);
  return <span ref={ref} role="status" data-panel-status="" className="sr-only" />;
}

/**
 * "NYA fields" of the detail panel: every NYA column the view lists (shown in the table or
 * not), read whole on open (`internal-values`, full Notes); edits go through the same save as
 * the table (with the fetched version as base), and the table's pending edits win over the
 * fetched values, so table and panel never disagree.
 *
 * Live updates (plan 2026-12-06-cell-lock-live-updates.md): `row` = the item's current row in
 * the view (teammates' values arrive there), `lastChange` names who changed a cell, `locks` /
 * `cellLock` / `lockEditing` = the page's live stream and this tab's cell reservation;
 * `onTakeOver(row, column)` -> Promise<boolean>.
 */
export default function InternalFields({
  api, viewId, rfiId, columns, edits, canEdit, notInView, onSave, onRetry, onDiscard, backSince = null,
  row = null, lastChange = null, locks = null, cellLock = null, canTakeOver = false, onTakeOver, lockEditing = null,
  announcement = null, internalPeople = undefined, onPeople = undefined, personPicker = null, onDismiss = undefined,
}) {
  const ui = useItemKind();
  const [state, setState] = useState({ loading: true, error: null, fields: {} });
  // Person labels: the view's map, plus what this panel's own reads brought (handed to the
  // view too, so the table resolves the same ids)
  const [readPeople, setReadPeople] = useState(null);
  const people = useMemo(() => mergePeopleMaps(internalPeople, readPeople), [internalPeople, readPeople]);
  const onPeopleRef = useRef(onPeople);
  useEffect(() => {
    onPeopleRef.current = onPeople;
  });
  const gotPeople = useCallback((res) => {
    const map = res?.internalPeople;
    if (!map || typeof map !== "object" || !Object.keys(map).length) return;
    setReadPeople((prev) => mergePeopleMaps(prev, map));
    onPeopleRef.current?.(map);
  }, []);
  // read on open (the parent keys this by view and RFI) and on Retry (`attempt`)
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (notInView || !api || !viewId || !rfiId) return undefined;
    let alive = true;
    internalValuesFor(api, viewId, rfiId, { timeoutMs: FETCH_TIMEOUT_MS }).then(
      (res) => {
        const fields = Object.fromEntries((res?.fields || []).map((f) => [f.key, f]));
        if (!alive) return;
        gotPeople(res);
        setState({ loading: false, error: null, fields });
      },
      (e) => alive && setState({ loading: false, error: e, fields: {} })
    );
    return () => {
      alive = false;
    };
  }, [api, viewId, rfiId, notInView, attempt, gotPeople]);

  // A teammate's shortened Notes value: read the whole text again, quietly (no loading state,
  // so drafts stay), and take only fields newer than the ones shown.
  const wantFull = (columns || [])
    .filter((c) => isTrunc(row, c.key) && row?._internal?.[c.key] > (state.fields[c.key]?.version ?? 0))
    .map((c) => `${c.key}@${row._internal[c.key]}`)
    .join(",");
  useEffect(() => {
    if (!wantFull || state.loading || state.error || !api || !viewId || !rfiId) return undefined;
    let alive = true;
    internalValuesFor(api, viewId, rfiId, { timeoutMs: FETCH_TIMEOUT_MS }).then(
      (res) => {
        if (!alive) return;
        gotPeople(res);
        setState((s) => {
          const fields = { ...s.fields };
          for (const f of res?.fields || []) {
            if ((f.version ?? 0) > (fields[f.key]?.version ?? 0)) fields[f.key] = f;
          }
          return { ...s, fields };
        });
      },
      () => {} // the shortened value stays; the next change or a reopen reads it again
    );
    return () => {
      alive = false;
    };
  }, [wantFull, state.loading, state.error, api, viewId, rfiId, gotPeople]);

  const fields = useMemo(() => withLive(state.fields, row, lastChange, rfiId, columns), [state.fields, row, lastChange, rfiId, columns]);

  if (!columns?.length) return null;
  // the server refuses an RFI the view no longer lists (409 not_in_view) or no longer has (404)
  const refused = state.error && (state.error.status === 404 || state.error.body?.error === "not_in_view");
  if (notInView || refused) return <p className="text-sm text-slate-500">Open this {ui.countOne} from a view to see its NYA fields.</p>;
  if (state.loading) {
    return (
      <div className="space-y-2" aria-busy="true" aria-label="Loading NYA fields">
        {columns.map((c) => (
          <div key={c.key} className="h-9 animate-pulse rounded-md bg-slate-100 motion-reduce:animate-none" />
        ))}
      </div>
    );
  }
  if (state.error) {
    return (
      <div className="flex items-center gap-2 text-sm text-slate-700">
        NYA fields couldn&apos;t be loaded.
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => {
            setState({ loading: true, error: null, fields: {} });
            setAttempt((n) => n + 1);
          }}
        >
          Retry
        </Button>
      </div>
    );
  }
  const save = async (column, value, baseVersion, baseValue, lockOpts) => {
    const res = await (lockOpts ? onSave(column, value, baseVersion, baseValue, lockOpts) : onSave(column, value, baseVersion, baseValue));
    if (res) {
      // keep the returned version: a second edit sends it
      setState((s) => ({
        ...s,
        fields: { ...s.fields, [column.key]: withoutHeld({ ...(s.fields[column.key] || {}), value, ...res }, column) },
      }));
    }
  };
  // auto-fill suggestions dismissed on this cell: stored by the view's handler, then dropped here
  const dismiss = async (column, items) => {
    await onDismiss(column, items);
    const gone = new Set(items.map(dismissValue));
    setState((s) => {
      const f = s.fields[column.key];
      if (!f?.suggest) return s;
      return { ...s, fields: { ...s.fields, [column.key]: { ...f, suggest: f.suggest.filter((x) => !gone.has(dismissValue(x))) } } };
    });
  };
  return (
    <div className="space-y-3">
      {/* the edit countdown / idle save, said here: the modal hides the table's status line */}
      <PanelStatus announcement={announcement} />
      {backSince ? <p className="border-l-2 border-violet-300 pl-2 text-sm text-slate-700">{backSentence(formatDate(backSince))}</p> : null}
      {columns.map((c) => {
        const l = lockOnCell({ locks }, rfiId, c.key);
        return (
          <FieldRow
            key={c.key}
            column={c}
            rfiId={rfiId}
            row={row}
            fetched={fields[c.key]}
            edit={edits?.[`${rfiId}|${c.key}`]}
            canEdit={canEdit && !c.archivedAt}
            people={people}
            personPicker={personPicker}
            onSave={save}
            onRetry={onRetry}
            onDiscard={onDiscard}
            onDismiss={onDismiss ? dismiss : undefined}
            lock={l}
            cellLock={cellLock}
            canTakeOver={canTakeOver}
            onTakeOver={onTakeOver}
            lockEditing={lockEditing}
          />
        );
      })}
    </div>
  );
}
