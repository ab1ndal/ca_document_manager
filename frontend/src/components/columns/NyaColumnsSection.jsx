import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { AlertCircle, Copy, FileSpreadsheet, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ConfirmDialog } from "@/components/setup/parts";
import ConvertToPersonDialog from "@/components/columns/ConvertToPersonDialog";
import InternalColumnDialog from "@/components/columns/InternalColumnDialog";
import ProblemNote from "@/components/columns/ProblemNote";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import {
  addPresetColumns, archiveInternalColumn, copyInternalColumns, createInternalColumn, updateInternalColumn, viewLogLayouts,
} from "@/lib/api";
import { sameNameTextColumns } from "@/lib/convertToPerson";
import { TYPE_WORDS } from "@/lib/internalColumns";
import {
  COPY_HELP, archiveText, copyNote, copySources, columnErrorText, layoutActionText, layoutGoneText, layoutHelpText, nyaRights,
  presetResultText, showsIn,
} from "@/lib/internalColumnsPanel";
import { cn } from "@/lib/utils";
import { useItemKind } from "@/hooks/useItemKind";
import { DEFAULT_KIND } from "@/lib/itemKinds";

const TIMEOUT_MS = 15000;

const optionsText = (column) =>
  column.type === "choice" && column.options?.length
    ? `Options: ${column.options.filter((o) => !o.retired).map((o) => o.label).join(", ")}`
    : null;

/**
 * Table columns -> "NYA columns": the actions that add columns to the open view (New NYA column,
 * Add from another view, one action per log layout the project uses), or the quiet line saying
 * who can; the edit / archive dialogs for a listed NYA column (`editColumn`, picked in the list).
 * Every add is one view write carrying the panel's whole draft (`draft`); the returned view is
 * adopted (`onAdopt`), so nothing is left unsaved. Returned columns go to `onInternal`.
 * `canConvert` (project settings rights and the right to manage people) offers "Convert to
 * Person column…" on a Text column; `onOpenArchived` opens Project setup's archived columns.
 */
export default function NyaColumnsSection({
  api, view, draft, canSettings, fieldSource, views, disabled = false, editColumn = null, onEditDone,
  onAdopt, onReloadView, onInternal, idPrefix = "nya", canConvert = false, onOpenArchived = null,
}) {
  const kind = useItemKind().kind;
  const rights = useMemo(() => nyaRights({ view, canSettings }), [view, canSettings]);
  const [creating, setCreating] = useState(false);
  const [copying, setCopying] = useState(false);
  const [layout, setLayout] = useState(null); // the layout whose dialog is open (kept if a re-read drops it)
  const [archiving, setArchiving] = useState(null); // column
  const [converting, setConverting] = useState(null); // {name, sources}: the same-name Text columns
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [layouts, setLayouts] = useState(null);
  const [note, setNote] = useState("");
  const [problem, setProblem] = useState("");
  const staleView = useRef(null);
  const headingId = `${idPrefix}-heading`;

  const viewId = view?.id ?? null;
  const viewScopeAllowed = rights.view.allowed;
  // The project's log layouts for this view (none on a server without them: null -> []).
  const loadLayouts = useCallback(() => {
    if (!viewScopeAllowed || !viewId) return Promise.resolve();
    return viewLogLayouts(api, viewId, { timeoutMs: TIMEOUT_MS })
      .then((list) => setLayouts(Array.isArray(list) ? list : []))
      .catch((err) => {
        console.error("Failed to load log layouts:", err);
        setLayouts([]);
      });
  }, [api, viewId, viewScopeAllowed]);
  useEffect(() => {
    loadLayouts();
  }, [loadLayouts]);

  const sources = useMemo(() => copySources(views, fieldSource?.internal, viewId), [views, fieldSource, viewId]);

  const failure = (err, scope) => {
    const stale = err?.body?.error === "stale_view";
    staleView.current = stale ? err.body.view ?? null : null;
    return { text: columnErrorText(err, { scope, viewName: view?.name }), stale };
  };
  const reload = () => onReloadView?.(staleView.current);
  const done = (text) => {
    setProblem("");
    setNote(text);
  };

  const create = async (payload) => {
    const body = {
      ...payload,
      ...(payload.scope === "view" ? { viewId } : {}),
      // the page's kind (a view column takes its view's, which is the page's); RFIs: today's body
      ...(kind !== DEFAULT_KIND ? { itemKind: kind } : {}),
      addTo: { viewId, version: view.version, columns: draft },
    };
    try {
      const out = await createInternalColumn(api, body, { timeoutMs: TIMEOUT_MS });
      if (out?.column) onInternal?.([out.column]);
      if (out?.view) onAdopt?.(out.view);
      setCreating(false);
      done(`${out?.column?.name ?? payload.name} added to ${view.name}.`);
      return null;
    } catch (err) {
      return failure(err, payload.scope);
    }
  };

  const edit = async (payload) => {
    const column = editColumn;
    try {
      const out = await updateInternalColumn(api, column.id, { version: column.version, ...payload }, { timeoutMs: TIMEOUT_MS });
      onInternal?.([out]);
      onEditDone?.();
      done(`Changes to ${out?.name ?? column.name} saved.`);
      return null;
    } catch (err) {
      if (err?.body?.error === "stale_internal_column" && err.body.column) onInternal?.([err.body.column]);
      return { text: columnErrorText(err, { scope: column.scope, viewName: view?.name }), stale: false };
    }
  };

  const archive = async () => {
    const column = archiving;
    setArchiveBusy(true);
    try {
      const out = await archiveInternalColumn(api, column.id, column.version, { timeoutMs: TIMEOUT_MS });
      onInternal?.([out]);
      done(`${column.name} archived. Its values are kept.`);
    } catch (err) {
      if (err?.body?.error === "stale_internal_column" && err.body.column) onInternal?.([err.body.column]);
      setNote("");
      setProblem(`Couldn't archive ${column.name}. ${columnErrorText(err, { scope: column.scope, viewName: view?.name })}`);
    } finally {
      setArchiveBusy(false);
      setArchiving(null);
    }
  };

  const added = (out, extra = "") => {
    onInternal?.(out?.created || []);
    if (out?.view) onAdopt?.(out.view);
    done([presetResultText(out?.created, []), extra].filter(Boolean).join(" ") || "Nothing new to add.");
  };

  const copy = async (sourceIds) => {
    try {
      const out = await copyInternalColumns(api, viewId, { sourceIds, version: view.version, columns: draft }, { timeoutMs: TIMEOUT_MS });
      added(out, copyNote(out?.skipped));
      setCopying(false);
      return null;
    } catch (err) {
      return failure(err, "view");
    }
  };

  const preset = async () => {
    try {
      const out = await addPresetColumns(api, viewId, { layout: layout.id, version: view.version, columns: draft }, { timeoutMs: TIMEOUT_MS });
      added(out, out?.skipped?.length ? `Already on this view: ${out.skipped.join(", ")}.` : "");
      setLayout(null);
      loadLayouts();
      return null;
    } catch (err) {
      if (err?.body?.error === "layout_not_enabled") {
        loadLayouts();
        return { text: layoutGoneText(layout), stale: false };
      }
      return failure(err, "view");
    }
  };

  // The sources are archived and the open view lists the Person column: merge both, read the
  // view again (its saved columns changed on the server).
  const converted = ({ column, sources: done }) => {
    const at = new Date().toISOString();
    onInternal?.([...done.map((c) => ({ ...c, archivedAt: at })), column]);
    onReloadView?.(null);
    done.length && setNote(`${column?.name ?? "The column"} is now a Person column.`);
    setProblem("");
  };

  const archivingShownIn = archiving ? showsIn(archiving, views) : [];

  if (!view) return null;

  return (
    <section aria-labelledby={headingId} className="space-y-3 border-t border-slate-200 pt-5">
      <div className="space-y-0.5">
        <h3 id={headingId} className="text-sm font-semibold text-slate-800">NYA columns</h3>
        <p className="text-xs text-pretty text-slate-600">Columns your team fills in. They live in this app only and are never sent to ACC.</p>
      </div>

      {rights.any ? (
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" size="sm" onClick={() => setCreating(true)} disabled={disabled}>
            <Plus aria-hidden="true" />
            New NYA column
          </Button>
          {rights.view.allowed && sources.length ? (
            <Button type="button" variant="outline" size="sm" onClick={() => setCopying(true)} disabled={disabled}>
              <Copy aria-hidden="true" />
              Add from another view
            </Button>
          ) : null}
          {rights.view.allowed
            ? (layouts || []).map((l) => (
                <Button key={l.id} type="button" variant="outline" size="sm" onClick={() => setLayout(l)} disabled={disabled}>
                  <FileSpreadsheet aria-hidden="true" />
                  {layoutActionText(l)}
                </Button>
              ))
            : null}
        </div>
      ) : (
        <p className="text-sm text-pretty text-slate-600">{rights.line}</p>
      )}

      <div aria-live="polite">
        {note ? <p className="text-sm text-pretty text-slate-700">{note}</p> : null}
      </div>
      {problem ? (
        <p role="alert" className="flex items-start gap-1.5 text-sm text-rose-800">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span className="text-pretty">{problem}</span>
        </p>
      ) : null}

      <InternalColumnDialog
        open={creating}
        onOpenChange={setCreating}
        mode="create"
        view={view}
        rights={rights}
        fieldSource={fieldSource}
        onSubmit={create}
        onReload={reload}
      />
      <InternalColumnDialog
        open={!!editColumn}
        onOpenChange={(next) => !next && onEditDone?.()}
        mode="edit"
        column={editColumn}
        view={view}
        fieldSource={fieldSource}
        onSubmit={edit}
        onArchive={() => {
          const column = editColumn;
          onEditDone?.();
          setArchiving(column);
        }}
        onConvert={
          canConvert && kind === DEFAULT_KIND // RFI columns only (the server refuses others)
            ? () => {
                const column = editColumn;
                onEditDone?.();
                setConverting({ name: column.name, sources: sameNameTextColumns(fieldSource?.internal, column, views) });
              }
            : null
        }
      />
      {converting?.sources?.length ? (
        <ConvertToPersonDialog
          open
          onOpenChange={(next) => !next && setConverting(null)}
          api={api}
          name={converting.name}
          sources={converting.sources}
          onConverted={converted}
          onOpenArchived={onOpenArchived}
        />
      ) : null}
      <ConfirmDialog
        open={!!archiving}
        onOpenChange={(next) => !next && setArchiving(null)}
        title={`Archive ${archiving?.name ?? "this column"}?`}
        confirmLabel="Archive column"
        destructive
        busy={archiveBusy}
        onConfirm={archive}
      >
        <p>{archiveText(archiving)}</p>
        {archivingShownIn.length ? <p>Shown in: {archivingShownIn.join(", ")}.</p> : null}
      </ConfirmDialog>
      <CopyDialog open={copying} onOpenChange={setCopying} sources={sources} view={view} onSubmit={copy} onReload={reload} />
      {layout ? (
        <LayoutDialog open onOpenChange={(next) => !next && setLayout(null)} layout={layout} onSubmit={preset} onReload={reload} />
      ) : null}
    </section>
  );
}

/** Submit state shared by the copy and layout dialogs. */
function useSubmit(onSubmit, onReload) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);
  return {
    busy,
    problem,
    run: async (...args) => {
      if (busy) return;
      setBusy(true);
      setProblem(null);
      const out = await onSubmit(...args);
      if (out) setProblem(out);
      setBusy(false);
    },
    reload: async () => {
      setBusy(true);
      await onReload?.();
      setProblem(null);
      setBusy(false);
    },
  };
}

function ColumnFacts({ column }) {
  const opts = optionsText(column);
  return (
    <span className="block text-xs text-slate-500">
      {TYPE_WORDS[column.type] ?? "Unknown type"}
      {opts ? ` · ${opts}` : ""}
    </span>
  );
}

function CopyDialog({ open, onOpenChange, sources, view, onSubmit, onReload }) {
  const returnFocus = useReturnFocus();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open ? (
        <DialogContent className="max-h-[90dvh] max-w-lg gap-0 overflow-y-auto rounded-2xl border-slate-200 bg-white p-0" {...returnFocus}>
          <CopyForm sources={sources} view={view} onSubmit={onSubmit} onReload={onReload} onCancel={() => onOpenChange(false)} />
        </DialogContent>
      ) : null}
    </Dialog>
  );
}

function CopyForm({ sources, view, onSubmit, onReload, onCancel }) {
  const selectId = useId();
  const [sourceId, setSourceId] = useState(sources[0]?.view.id ?? "");
  const [picked, setPicked] = useState(() => new Set());
  const { busy, problem, run, reload } = useSubmit(onSubmit, onReload);
  const source = sources.find((s) => s.view.id === sourceId) ?? sources[0];
  const chosen = (source?.columns || []).filter((c) => !c.taken && picked.has(c.column.id)).map((c) => c.column.id);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (chosen.length) run(chosen);
      }}
      noValidate
    >
      <DialogHeader className="border-b border-slate-100 px-6 pb-4 pt-5 text-left">
        <DialogTitle className="text-base">Add NYA columns from another view</DialogTitle>
        <DialogDescription className="text-pretty text-slate-600">
          {COPY_HELP} They go on {view.name}.
        </DialogDescription>
      </DialogHeader>
      <div className="flex flex-col gap-4 px-6 py-5">
        <div className="space-y-1.5">
          <label htmlFor={selectId} className="text-xs font-semibold text-slate-600">From view</label>
          <select
            id={selectId}
            value={source?.view.id ?? ""}
            onChange={(e) => {
              setSourceId(e.target.value);
              setPicked(new Set());
            }}
            className="flex h-9 w-full rounded-md border border-input bg-white px-3 text-sm shadow-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
          >
            {sources.map((s) => (
              <option key={s.view.id} value={s.view.id}>{s.view.name}</option>
            ))}
          </select>
        </div>
        <fieldset className="space-y-1.5">
          <legend className="mb-1.5 text-xs font-semibold text-slate-600">Columns to copy</legend>
          {(source?.columns || []).map(({ column, taken }) => (
            <label
              key={column.id}
              className={cn(
                "flex items-start gap-3 rounded-lg border px-3 py-2 text-sm",
                taken ? "cursor-not-allowed border-slate-200 bg-slate-50 text-slate-500" : "cursor-pointer border-slate-200 bg-white text-slate-800 hover:border-slate-300"
              )}
            >
              <input
                type="checkbox"
                checked={!taken && picked.has(column.id)}
                disabled={taken}
                onChange={() =>
                  setPicked((p) => {
                    const next = new Set(p);
                    if (next.has(column.id)) next.delete(column.id);
                    else next.add(column.id);
                    return next;
                  })
                }
                className="mt-0.5 h-4 w-4 accent-sky-700"
              />
              <span className="min-w-0 flex-1">
                <span className="font-medium">{column.name}</span>
                <ColumnFacts column={column} />
              </span>
              {taken ? <span className="shrink-0 text-xs">Already on this view</span> : null}
            </label>
          ))}
        </fieldset>
        <ProblemNote problem={problem} onReload={reload} busy={busy} />
      </div>
      <DialogFooter className="gap-2 border-t border-slate-100 px-6 py-4">
        <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>Cancel</Button>
        <Button type="submit" disabled={busy || !chosen.length} aria-busy={busy || undefined}>
          {busy ? "Copying…" : chosen.length > 1 ? `Copy ${chosen.length} columns` : "Copy column"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function LayoutDialog({ open, onOpenChange, layout, onSubmit, onReload }) {
  const returnFocus = useReturnFocus();
  const { busy, problem, run, reload } = useSubmit(onSubmit, onReload);
  const columns = layout.presetColumns || [];
  const toAdd = columns.filter((c) => !c.onView).length;
  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="max-h-[90dvh] max-w-lg gap-0 overflow-y-auto rounded-2xl border-slate-200 bg-white p-0" {...returnFocus}>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (toAdd) run();
          }}
          noValidate
        >
          <DialogHeader className="border-b border-slate-100 px-6 pb-4 pt-5 text-left">
            <DialogTitle className="text-base">{layoutActionText(layout)}</DialogTitle>
            <DialogDescription className="text-pretty text-slate-600">
              {layout.description ? `${layout.description}. ` : ""}
              {layoutHelpText(layout)}
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-4 px-6 py-5">
            <ul className="space-y-1.5" aria-label="Columns this log uses">
              {columns.map((c) => (
                <li
                  key={c.name}
                  className={cn(
                    "flex items-start gap-3 rounded-lg border px-3 py-2 text-sm",
                    c.onView ? "border-dashed border-slate-200 bg-slate-50 text-slate-500" : "border-slate-200 bg-white text-slate-800"
                  )}
                >
                  <span className="min-w-0 flex-1">
                    <span className="font-medium">{c.name}</span>
                    <ColumnFacts column={{ ...c, options: (c.options || []).map((o) => (typeof o === "string" ? { label: o } : o)) }} />
                  </span>
                  {c.onView ? <span className="shrink-0 text-xs">Already on this view, skipped</span> : null}
                </li>
              ))}
            </ul>
            <ProblemNote problem={problem} onReload={reload} busy={busy} />
          </div>
          <DialogFooter className="gap-2 border-t border-slate-100 px-6 py-4">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Cancel</Button>
            <Button type="submit" disabled={busy || !toAdd} aria-busy={busy || undefined}>
              {busy ? "Adding…" : toAdd ? `Add ${toAdd} ${toAdd === 1 ? "column" : "columns"}` : "Nothing to add"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
