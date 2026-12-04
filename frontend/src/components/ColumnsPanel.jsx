import React, { useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { ConfirmDialog } from "@/components/setup/parts";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import { ColumnsEditor } from "@/components/columns/ColumnList";
import { viewPath } from "@/lib/api";
import { sourcePickerFields } from "@/lib/fieldCatalog";
import { getDefaultIncrementConfig } from "@/lib/fieldDefaults";
import {
  columnsDirty,
  incrementConfigsToSave,
  incrementSaveError,
  lockedKeys,
  panelSubtitle,
  saveScopeText,
  savedToastText,
} from "@/lib/columnsPanel";
import { draftFromView, putBody, saveOutcome } from "@/lib/viewsConfig";
import { cn } from "@/lib/utils";

const TIMEOUT_MS = 10000;
const NOT_EDITABLE = "You can't change this view's columns. Save a view of your own from Filters to pick your own.";
const NO_VIEW = "Open a view first: the columns belong to the view shown in the table.";
const LOADING = "Loading the saved columns…";
const NEWER_FAILED = "Couldn't load the newer copy of this view. Close the panel and open it again before saving.";
const LOAD_FAILED = "Couldn't load the saved settings, so saving is paused to avoid overwriting other increments.";

const fieldsOf = (configs, inc) => (configs?.[inc] || getDefaultIncrementConfig()).fields || [];

/**
 * Legacy increment: the columns of `increment` (fixed when the panel mounts: the panel stays on
 * the increment it opened on). Shows the configs the page holds at once, but editing waits for
 * the server copy (read when the panel opens, not while it is closed): the save writes every
 * increment, so the draft is always built from that fresh copy, never from a cached one.
 */
function useIncrementTarget({ api, open, increment: openedOn, initialConfigs, fieldSource, onSaved }) {
  const [increment] = useState(openedOn);
  const [configs, setConfigs] = useState(() => initialConfigs || {});
  const [loaded, setLoaded] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [draft, setDraft] = useState(() => fieldsOf(initialConfigs, increment));

  const [attempt, setAttempt] = useState(0);
  const wanted = open && !loaded;
  useEffect(() => {
    if (!wanted) return undefined;
    let cancelled = false;
    api.get("/config/increments", { timeoutMs: TIMEOUT_MS }).then(
      (raw) => {
        if (cancelled) return;
        const fresh = raw || {};
        setConfigs(fresh);
        setDraft(fieldsOf(fresh, increment));
        setLoaded(true);
      },
      (err) => {
        if (cancelled) return;
        console.error("Failed to load configuration:", err);
        setLoadFailed(true);
      }
    );
    return () => {
      cancelled = true;
    };
  }, [api, increment, attempt, wanted]);

  const saved = fieldsOf(configs, increment);

  const save = async () => {
    const out = incrementConfigsToSave(configs, increment, draft, sourcePickerFields(fieldSource));
    try {
      await api.post("/config/increments", { configs: out }, { timeoutMs: TIMEOUT_MS });
    } catch (err) {
      console.error("Failed to save configuration:", err);
      return { ok: false, lines: [incrementSaveError(increment, err)] };
    }
    onSaved(out);
    return { ok: true };
  };

  return {
    scope: { name: increment, visibility: "shared" },
    draft,
    setDraft,
    saved,
    canEdit: true,
    ready: loaded,
    loading: !loaded && !loadFailed,
    loadingText: LOADING,
    loadError: loadFailed ? LOAD_FAILED : "",
    retry: () => {
      setLoadFailed(false);
      setAttempt((n) => n + 1);
    },
    save,
  };
}

/** Conditions mode: the open view's columns, PUT with only `columns` changed. */
function useViewTarget({ api, view, onSaved, onChanged }) {
  // The copy the panel opened on: its version goes with the save (a newer one = stale).
  const [base, setBase] = useState(view);
  const [draft, setDraft] = useState(() => (view ? draftFromView(view).columns : []));
  const saved = base ? draftFromView(base).columns : [];

  const adopt = (next) => {
    setBase(next);
    setDraft(draftFromView(next).columns);
    onChanged(next);
  };

  // A stale save without the newer copy in its answer: read the views again for it (else the
  // panel keeps the old version and every save would be refused).
  const newerCopy = async (id) => {
    try {
      const listing = await api.get("/views?kind=rfi", { timeoutMs: TIMEOUT_MS });
      return (listing?.views || []).find((v) => v?.id === id) || null;
    } catch (err) {
      console.error("Failed to reload the view:", err);
      return null;
    }
  };

  const save = async () => {
    const body = putBody({ ...draftFromView(base), columns: draft }, base);
    try {
      const out = await api.put(viewPath(base.id), body, { timeoutMs: TIMEOUT_MS });
      onSaved(out);
      return { ok: true };
    } catch (err) {
      const out = saveOutcome(err);
      if (out.kind === "stale") {
        const newer = out.view || (await newerCopy(base.id));
        if (newer) adopt(newer);
        return newer ? { ok: false, notice: out.text } : { ok: false, notice: out.text, lines: [NEWER_FAILED] };
      }
      return { ok: false, lines: out.lines };
    }
  };

  return {
    scope: base ? { name: base.name, visibility: base.visibility === "shared" ? "shared" : "private" } : null,
    draft,
    setDraft,
    saved,
    canEdit: base?.canEdit === true,
    ready: !!base,
    loading: false,
    loadError: "",
    retry: null,
    save,
  };
}

function IncrementColumnsPanel(props) {
  const target = useIncrementTarget(props);
  return <ColumnsSheet {...props} target={target} />;
}

function ViewColumnsPanel(props) {
  const target = useViewTarget(props);
  return <ColumnsSheet {...props} target={target} />;
}

/**
 * "Table columns": a right-side sheet over the table for the view / increment open in it.
 * One ordered list with Show switches, "Add column", and a save bar that says who the save
 * reaches. Closing with unsaved changes asks first. Mount it with a fresh `key` per open.
 *
 *   conditions       true: `view` (the open saved view), else `increment` + `initialConfigs`
 *   onSaved          legacy: (configs) after a save; conditions: (view) after a save
 *   onChanged        conditions: (view) a newer copy adopted after a stale save
 *   onToast          (message, kind)
 *   onMore           open the full editor (Increment settings / Edit views)
 *   onOpenSetupFields  open Project setup → Fields (null when the user may not)
 *   focusFallbacks   () => [elements] for focus on close when the opener is gone
 */
export default function ColumnsPanel({ conditions, ...props }) {
  return conditions ? <ViewColumnsPanel {...props} /> : <IncrementColumnsPanel {...props} />;
}

function ErrorLines({ lines }) {
  if (!lines?.length) return null;
  return (
    <ul role="alert" className="flex flex-col gap-1 text-sm text-rose-800">
      {lines.map((line) => (
        <li key={line} className="flex items-start gap-1.5">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span className="text-pretty">{line}</span>
        </li>
      ))}
    </ul>
  );
}

function ColumnsSheet({ open, onClose, target, fieldSource, fieldsFailed, onReloadFields, onToast, onMore, onOpenSetupFields, focusFallbacks }) {
  const { scope, draft, setDraft, saved, canEdit, ready, loading, loadingText, loadError, retry } = target;
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState([]);
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState(null); // the close action waiting on "Discard changes?"
  const contentRef = useRef(null);
  // No Radix trigger opens the sheet: give focus back to whatever opened it (Table columns).
  const returnFocus = useReturnFocus(focusFallbacks);

  // Fresh field catalog each time the panel opens (the main page holds it).
  const reloadRef = useRef(onReloadFields);
  useEffect(() => {
    reloadRef.current?.();
  }, []);

  // Locks follow the saved copy: a required column saved as hidden keeps its switch.
  const locked = useMemo(() => lockedKeys(saved), [saved]);
  const dirty = columnsDirty(draft, saved);
  const editable = canEdit && !!scope;
  // Editing waits for the saved copy and is locked while a save is in flight (a success closes
  // the panel, so an edit made meanwhile would be lost).
  const editing = editable && ready && !saving;

  const leave = (action) => {
    if (dirty && !saving) setPending(() => action);
    else action();
  };

  const save = async () => {
    if (!dirty || saving || !ready || !editable) return;
    setSaving(true);
    setProblem([]);
    setNotice("");
    const out = await target.save();
    setSaving(false);
    if (out.ok) {
      onToast?.(savedToastText(scope), "success");
      onClose();
      return;
    }
    if (out.notice) setNotice(out.notice);
    if (out.lines) setProblem(out.lines);
  };

  const status = saving
    ? "Saving…"
    : scope
      ? `${dirty ? "Unsaved changes · " : ""}${saveScopeText(scope)}`
      : "";

  return (
    <>
      <Sheet open={open} onOpenChange={(next) => !next && leave(onClose)}>
        <SheetContent
          ref={contentRef}
          tabIndex={-1}
          closeLabel="Close columns"
          onOpenAutoFocus={(e) => {
            returnFocus.onOpenAutoFocus();
            e.preventDefault();
            contentRef.current?.focus();
          }}
          onCloseAutoFocus={returnFocus.onCloseAutoFocus}
        >
          <SheetHeader>
            <SheetTitle>Columns</SheetTitle>
            <SheetDescription>{scope ? panelSubtitle(scope) : NO_VIEW}</SheetDescription>
          </SheetHeader>

          <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
            {loadError ? (
              <div role="alert" className="flex items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-900">
                <p className="flex-1 text-pretty">{loadError}</p>
                <Button size="sm" variant="outline" onClick={retry}>Retry</Button>
              </div>
            ) : null}
            {scope && !canEdit ? (
              <p className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-2 text-sm text-slate-700" role="status">
                {NOT_EDITABLE}
              </p>
            ) : null}

            {scope ? (
              <ColumnsEditor
                columns={draft}
                onChange={setDraft}
                fieldSource={fieldSource}
                fieldsFailed={fieldsFailed}
                locked={locked}
                onOpenSetupFields={onOpenSetupFields ? () => leave(onOpenSetupFields) : null}
                disabled={!editing}
                idPrefix="columns-panel"
              />
            ) : null}
          </div>

          <SheetFooter className="space-y-3">
            <div className="space-y-1.5 text-sm" aria-live="polite">
              {status ? (
                <p className={cn("text-pretty", dirty && !saving ? "text-amber-800" : "text-slate-600")}>
                  {saving ? <Loader2 className="mr-1.5 inline h-4 w-4 animate-spin align-[-3px] motion-reduce:animate-none" aria-hidden="true" /> : null}
                  {status}
                </p>
              ) : null}
              {loading ? (
                <p className="text-slate-500">
                  <Loader2 className="mr-1.5 inline h-4 w-4 animate-spin align-[-3px] motion-reduce:animate-none" aria-hidden="true" />
                  {loadingText}
                </p>
              ) : null}
              {notice ? <p role="alert" className="text-rose-800">{notice}</p> : null}
              <ErrorLines lines={problem} />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {onMore ? (
                <button
                  type="button"
                  onClick={() => leave(onMore)}
                  className="mr-auto rounded-sm text-sm font-medium text-sky-800 underline decoration-sky-800/30 underline-offset-2 hover:decoration-sky-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
                >
                  More view settings
                </button>
              ) : (
                <span className="mr-auto" />
              )}
              <Button variant="outline" onClick={() => leave(onClose)} disabled={saving}>
                Cancel
              </Button>
              <Button onClick={save} disabled={!dirty || saving || !ready || !editable}>
                {saving ? "Saving…" : "Save columns"}
              </Button>
            </div>
          </SheetFooter>
        </SheetContent>
      </Sheet>

      <ConfirmDialog
        open={!!pending}
        onOpenChange={(next) => {
          if (!next) setPending(null);
        }}
        title="Discard column changes?"
        confirmLabel="Discard changes"
        destructive
        onConfirm={() => {
          const action = pending;
          setPending(null);
          action?.();
        }}
      >
        <p>Your changes to the columns of {scope?.name ?? "this view"} are not saved yet.</p>
      </ConfirmDialog>
    </>
  );
}
