import React, { useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { internalValuesFor } from "@/lib/api";
import { LIMITS, displayInternal } from "@/lib/internalColumns";
import { CONFLICT_MARK, NOT_SAVED, backSentence, changeTime } from "@/lib/internalEditing";
import { formatDate } from "@/lib/dates";
import { useItemKind } from "@/hooks/useItemKind";

const FETCH_TIMEOUT_MS = 8000;
const inputClass =
  "w-full rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600 disabled:bg-slate-50 disabled:text-slate-500";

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

function Editor({ column, id, value, onChange, disabled }) {
  const common = { id, disabled, className: inputClass, value, onChange: (e) => onChange(e.target.value) };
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

function FieldRow({ column, fetched, edit, canEdit, onSave, onRetry, onDiscard }) {
  const id = useId();
  const stored = fetched?.value ?? null;
  const shown = edit ? edit.value : stored;
  const [draft, setDraft] = useState(toDraft(column, shown));
  const [busy, setBusy] = useState(false);
  const type = column.type;
  useEffect(() => setDraft(toDraft({ type }, shown)), [type, shown]);
  const dirty = draft !== toDraft(column, shown);
  const save = async () => {
    setBusy(true);
    try {
      await onSave(column, fromDraft(column, draft), fetched?.version ?? null, stored);
    } finally {
      setBusy(false);
    }
  };
  const who = fetched?.updatedBy;
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="text-xs font-semibold text-slate-700">
        {column.name}
      </label>
      {canEdit ? (
        <form
          className="flex items-start gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (dirty && !busy) save();
          }}
        >
          <Editor column={column} id={id} value={draft} onChange={setDraft} disabled={busy} />
          {dirty ? (
            <Button type="submit" size="sm" disabled={busy}>
              {busy ? "Saving…" : "Save"}
            </Button>
          ) : null}
        </form>
      ) : (
        <p id={id} className="whitespace-pre-wrap text-sm text-slate-900">
          {displayInternal(column, shown) ?? <span className="text-slate-400">—</span>}
        </p>
      )}
      {who ? (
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
      {edit?.status === "conflict" ? (
        <div className="space-y-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
          <p className="font-medium">
            {CONFLICT_MARK}
            {edit.reason === "column_archived"
              ? ": this column was archived."
              : edit.theirs?.updatedBy
                ? `: ${edit.theirs.updatedBy} changed it${edit.theirs.updatedAt ? ` at ${changeTime(edit.theirs.updatedAt)}` : ""} to "${displayInternal(column, edit.theirs.value) ?? "—"}".`
                : "."}
          </p>
          <p className="whitespace-pre-wrap text-slate-800">Yours: {displayInternal(column, edit.value) ?? "—"}</p>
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
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => navigator.clipboard?.writeText(displayInternal(column, edit.value) ?? "")}
            >
              Copy my text
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/**
 * "NYA fields" of the detail panel: every NYA column the view lists (shown in the table or
 * not), read whole on open (`internal-values`, full Notes); edits go through the same save as
 * the table (with the fetched version as base), and the table's pending edits win over the
 * fetched values, so table and panel never disagree.
 */
export default function InternalFields({ api, viewId, rfiId, columns, edits, canEdit, notInView, onSave, onRetry, onDiscard, backSince = null }) {
  const ui = useItemKind();
  const [state, setState] = useState({ loading: true, error: null, fields: {} });
  // read on open (the parent keys this by view and RFI) and on Retry (`attempt`)
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (notInView || !api || !viewId || !rfiId) return undefined;
    let alive = true;
    internalValuesFor(api, viewId, rfiId, { timeoutMs: FETCH_TIMEOUT_MS }).then(
      (res) => {
        const fields = Object.fromEntries((res?.fields || []).map((f) => [f.key, f]));
        if (alive) setState({ loading: false, error: null, fields });
      },
      (e) => alive && setState({ loading: false, error: e, fields: {} })
    );
    return () => {
      alive = false;
    };
  }, [api, viewId, rfiId, notInView, attempt]);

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
  const save = async (column, value, baseVersion, baseValue) => {
    const res = await onSave(column, value, baseVersion, baseValue);
    if (res) {
      // keep the returned version: a second edit sends it
      setState((s) => ({
        ...s,
        fields: { ...s.fields, [column.key]: { ...(s.fields[column.key] || {}), value, ...res } },
      }));
    }
  };
  return (
    <div className="space-y-3">
      {backSince ? <p className="border-l-2 border-violet-300 pl-2 text-sm text-slate-700">{backSentence(formatDate(backSince))}</p> : null}
      {columns.map((c) => (
        <FieldRow
          key={c.key}
          column={c}
          fetched={state.fields[c.key]}
          edit={edits?.[`${rfiId}|${c.key}`]}
          canEdit={canEdit && !c.archivedAt}
          onSave={save}
          onRetry={onRetry}
          onDiscard={onDiscard}
        />
      ))}
    </div>
  );
}
