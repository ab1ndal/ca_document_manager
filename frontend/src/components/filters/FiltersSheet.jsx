import React, { useRef } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { AlertCircle, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import ConditionEditor from "@/components/conditions/ConditionEditor";
import TryItPanel from "@/components/conditions/TryItPanel";
import { cn } from "@/lib/utils";

// MainPage loads this file lazily (first Edit / Save as), so the first paint never downloads the
// condition editor.

function ErrorLines({ lines, className }) {
  if (!lines?.length) return null;
  return (
    <ul role="alert" className={cn("flex flex-col gap-1 text-sm text-rose-800", className)}>
      {lines.map((line, i) => (
        <li key={i} className="flex items-start gap-1.5">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span className="text-pretty">{line}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * The Edit sheet: the condition editor beside Try it. Closing it (Esc, ✕, Done) keeps the edit
 * as an unsaved draft; Cancel puts back what was there when it opened.
 *
 *   viewName       heading text
 *   schema         GET /conditions/schema JSON, or null while loading / failed
 *   schemaError    words for a failed schema load (with `onRetrySchema`)
 *   draft          the condition being edited; onDraftChange(next)
 *   tryBody        Try-it request body, or null
 *   canSave        Save is offered (view editable and draft differs)
 */
export default function FiltersSheet({
  open,
  onOpenChange,
  viewName,
  api,
  schema,
  schemaError,
  onRetrySchema,
  draft,
  onDraftChange,
  tryBody,
  canSave,
  saving,
  saveErrors,
  onSave,
  onSaveAs,
  onCancel,
}) {
  const contentRef = useRef(null);
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-slate-900/30 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 motion-reduce:animate-none" />
        <DialogPrimitive.Content
          ref={contentRef}
          tabIndex={-1}
          onOpenAutoFocus={(e) => {
            e.preventDefault();
            contentRef.current?.focus();
          }}
          className="fixed inset-y-0 right-0 z-50 flex w-full flex-col border-l border-slate-200 bg-white shadow-[-8px_0_32px_-12px_rgba(15,23,42,0.25)] duration-200 ease-out focus:outline-none data-[state=open]:animate-in data-[state=open]:slide-in-from-right data-[state=closed]:animate-out data-[state=closed]:slide-out-to-right motion-reduce:animate-none sm:w-[min(60rem,94vw)]"
        >
          <div className="flex items-start justify-between gap-4 border-b border-slate-100 px-6 py-4">
            <div className="min-w-0">
              <DialogPrimitive.Title className="text-lg font-semibold tracking-tight text-slate-900">
                Edit filters
              </DialogPrimitive.Title>
              <DialogPrimitive.Description className="mt-0.5 truncate text-sm text-slate-600">
                {viewName ? `${viewName} — ` : ""}RFIs in scope that match these conditions are listed.
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close asChild>
              <Button variant="ghost" size="icon" aria-label="Close" title="Close (keeps your edits)">
                <X className="h-4 w-4" aria-hidden="true" />
              </Button>
            </DialogPrimitive.Close>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
            {schema ? (
              <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_18rem] lg:items-start">
                <ConditionEditor value={draft} schema={schema} onChange={onDraftChange} label="Filters" emptyText="No conditions — every RFI in scope is listed." />
                <TryItPanel
                  api={api}
                  target="filter"
                  body={tryBody}
                  className="lg:sticky lg:top-0"
                  idleText="Fix the highlighted conditions to see which RFIs they match."
                />
              </div>
            ) : schemaError ? (
              <div className="flex flex-col items-start gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3" role="alert">
                <p className="text-sm text-rose-900">{schemaError}</p>
                <Button size="sm" variant="outline" onClick={onRetrySchema}>
                  Try again
                </Button>
              </div>
            ) : (
              <p className="inline-flex items-center gap-2 text-sm text-slate-500" role="status">
                <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                Loading fields…
              </p>
            )}
            <ErrorLines lines={saveErrors} className="mt-4" />
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-100 px-6 py-4">
            <Button variant="ghost" onClick={onCancel} disabled={saving} className="mr-auto">
              Cancel
            </Button>
            <Button variant="outline" onClick={onSaveAs} disabled={saving || !schema}>
              Save as view…
            </Button>
            {canSave ? (
              <Button onClick={onSave} disabled={saving}>
                {saving ? "Saving…" : "Save"}
              </Button>
            ) : (
              <DialogPrimitive.Close asChild>
                <Button>Done</Button>
              </DialogPrimitive.Close>
            )}
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

