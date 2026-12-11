import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { ConfirmDialog } from "@/components/setup/parts";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import { ColumnsEditor } from "@/components/columns/ColumnList";
import NyaColumnsSection from "@/components/columns/NyaColumnsSection";
import { canManageColumn } from "@/lib/internalColumnsPanel";
import { viewPath } from "@/lib/api";
import { columnsDirty, lockedKeys, requiredKeys, panelSubtitle, saveScopeText, savedToastText } from "@/lib/columnsPanel";
import { WHAT_TITLE, draftFromView, putBody, ruleSentence, saveOutcome } from "@/lib/viewsConfig";
import { cn } from "@/lib/utils";
import { useItemKind } from "@/hooks/useItemKind";
import { kindParam } from "@/lib/itemKinds";

const TIMEOUT_MS = 10000;
const NOT_EDITABLE = "You can't change this view's columns. Save a view of your own from Filters to pick your own.";
const NO_VIEW = "Open a view first: the columns belong to the view shown in the table.";
const NEWER_FAILED = "Couldn't load the newer copy of this view. Close the panel and open it again before saving.";

/** The open view's columns, PUT with only `columns` changed. */
function useViewTarget({ api, view, onSaved, onChanged }) {
  const ui = useItemKind();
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
      const listing = await api.get(`/views?${kindParam(ui.kind)}`, { timeoutMs: TIMEOUT_MS });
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

  // "Reload view" after a stale NYA-column write: the newer copy it answered with, else a fresh
  // read. Adopting it replaces the draft (the user asked for it).
  const reload = async (newer) => {
    const next = newer || (base ? await newerCopy(base.id) : null);
    if (next) adopt(next);
  };

  return {
    scope: base ? { name: base.name, visibility: base.visibility === "shared" ? "shared" : "private" } : null,
    base,
    draft,
    setDraft,
    saved,
    canEdit: base?.canEdit === true,
    viewId: base?.id ?? null,
    ready: !!base,
    save,
    adopt,
    reload,
  };
}

/**
 * "Table columns": a right-side sheet over the table for the saved view open in it (saved
 * through the view PUT, nothing else). One ordered list with Show switches, "Add column", and a
 * save bar that says who the save reaches. Closing with unsaved changes asks first. Mount it
 * with a fresh `key` per open.
 *
 *   view             the open saved view (null: none open)
 *   onSaved          (view) after a save
 *   onChanged        (view) a newer copy adopted after a stale save
 *   onToast          (message, kind)
 *   onMore           open the full editor (Edit views)
 *   onOpenSetupFields  open Project setup → Fields (null when the user may not)
 *   focusFallbacks   () => [elements] for focus on close when the opener is gone
 *   canSettings      the user has project settings rights (project-wide NYA columns)
 *   canManageMembers the user manages the project's people (with canSettings: Text -> Person)
 *   onOpenArchived   open Project setup's archived NYA columns (null when the user may not)
 *   views            every listed view ("Add from another view", where a column shows)
 *   onInternalColumns (columns) NYA columns a write returned (merged into the field source)
 */
export default function ColumnsPanel(props) {
  const target = useViewTarget(props);
  return <ColumnsSheet {...props} target={target} />;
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

function ColumnsSheet({
  open, onClose, target, api, fieldSource, fieldsFailed, onReloadFields, onToast, onMore, onOpenSetupFields, focusFallbacks,
  canSettings = false, canManageMembers = false, views = [], onInternalColumns, onOpenArchived = null,
}) {
  const { scope, draft, setDraft, saved, canEdit, ready, viewId } = target;
  const [editNya, setEditNya] = useState(null); // the NYA column whose edit dialog is open
  const canEditNya = useCallback((column) => canManageColumn(column, { view: target.base, canSettings }), [target.base, canSettings]);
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
  const kindUi = useItemKind();
  const kindNow = kindUi.kind;
  const rule = target.base ? ruleSentence(target.base, kindUi) : "";
  const locked = useMemo(() => lockedKeys(saved, kindNow), [saved, kindNow]);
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
            {rule ? (
              <div className="mt-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2" data-testid="columns-rule">
                <p className="text-xs font-medium text-slate-500">{WHAT_TITLE}</p>
                <p className="mt-0.5 text-sm leading-snug text-slate-700">{rule}</p>
              </div>
            ) : null}
          </SheetHeader>

          <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-5">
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
                viewId={viewId}
                fieldsFailed={fieldsFailed}
                locked={locked}
                required={requiredKeys(kindNow)}
                onOpenSetupFields={onOpenSetupFields ? () => leave(onOpenSetupFields) : null}
                onEditNya={setEditNya}
                canEditNya={canEditNya}
                disabled={!editing}
                idPrefix="columns-panel"
              />
            ) : null}

            {scope && api ? (
              <NyaColumnsSection
                api={api}
                view={target.base}
                draft={draft}
                canSettings={canSettings}
                fieldSource={fieldSource}
                views={views}
                disabled={saving || !ready}
                editColumn={editNya}
                onEditDone={() => setEditNya(null)}
                onAdopt={target.adopt}
                onReloadView={target.reload}
                onInternal={onInternalColumns}
                canConvert={canSettings && canManageMembers}
                onOpenArchived={onOpenArchived ? () => leave(onOpenArchived) : null}
                idPrefix="columns-panel-nya"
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
