import React, { useRef } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { AlertCircle, CopyPlus, Loader2, Pencil, X } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import ConditionEditor from "@/components/conditions/ConditionEditor";
import TryItPanel from "@/components/conditions/TryItPanel";
import { INCREMENTS, toIncrement } from "@/lib/increments";
import { EMPTY_FILTER_TEXT } from "@/lib/views";
import { cn } from "@/lib/utils";

/*
 * The sidebar's filters. Without `views` it is today's panel (Increment select + search). With
 * `views` (conditions mode) the Increment select becomes the View picker and a Filters summary
 * with Edit / Save / Discard / Save as view… sits under it. Every word comes from lib/views.js.
 *
 *   views       pickerGroups(listing): [{label, views: [{id, name}]}]
 *   viewId      the open view's id (a Select value only, never shown)
 *   summary     viewSummary(...): {lines, search, dirty}
 *   canSave     the view is editable and its filter has unsaved edits
 *   saveErrors  lines from the last failed Save, or null
 */
// The Search button never stays disabled: a new search simply replaces the one in flight.
function FiltersPanel({
  filters,
  setFilters,
  onIncrementChange,
  search,
  loadingResults,
  views,
  viewId,
  onViewChange,
  summary,
  canSave = false,
  saving = false,
  saveErrors = null,
  onEdit,
  onSave,
  onDiscard,
  onSaveAs,
}) {
  const conditions = Array.isArray(views);
  return (
    <div className="flex flex-col gap-6">
      <form
        className="flex flex-col gap-5"
        onSubmit={(e) => {
          e.preventDefault();
          search();
        }}
      >
        {conditions ? (
          <ViewPicker groups={views} viewId={viewId} onChange={onViewChange} />
        ) : (
          <div className="space-y-2">
            <Label htmlFor="filter-increment" className="text-xs font-semibold text-slate-600">
              Increment
            </Label>
            <Select value={toIncrement(filters.increment)} onValueChange={(v) => onIncrementChange(v)}>
              <SelectTrigger id="filter-increment" className="bg-white/90">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {INCREMENTS.map((inc) => (
                  <SelectItem key={inc} value={inc}>
                    {inc}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}

        <div className="space-y-2">
          <Label htmlFor="filter-search" className="text-xs font-semibold text-slate-600">
            Search
          </Label>
          <Input
            id="filter-search"
            type="search"
            placeholder={conditions ? "Search within this view" : "Search RFIs"}
            className="bg-white/90"
            aria-describedby="filter-search-hint"
            value={filters.searchText}
            onChange={(e) => setFilters((p) => ({ ...p, searchText: e.target.value }))}
          />
          <p id="filter-search-hint" className="text-xs text-slate-500">
            Matches title, question and RFI#. Use OR between terms; quote phrases.
          </p>
        </div>

        <Button type="submit" className="w-full shadow-sm">
          {loadingResults ? "Searching…" : "Search RFIs"}
        </Button>
      </form>

      {conditions && viewId ? (
        <FiltersSummary
          summary={summary}
          canSave={canSave}
          saving={saving}
          saveErrors={saveErrors}
          onEdit={onEdit}
          onSave={onSave}
          onDiscard={onDiscard}
          onSaveAs={onSaveAs}
        />
      ) : null}
    </div>
  );
}

function ViewPicker({ groups, viewId, onChange }) {
  const known = groups.some((g) => g.views.some((v) => v.id === viewId));
  return (
    <div className="space-y-2">
      <Label htmlFor="filter-view" className="text-xs font-semibold text-slate-600">
        View
      </Label>
      <Select value={known ? viewId : undefined} onValueChange={onChange} disabled={!groups.length}>
        <SelectTrigger id="filter-view" className="bg-white/90">
          <SelectValue placeholder={groups.length ? "Pick a view" : "No views yet"} />
        </SelectTrigger>
        <SelectContent>
          {groups.map((g, i) => (
            <React.Fragment key={g.label}>
              {i > 0 ? <SelectSeparator /> : null}
              <SelectGroup>
                <SelectLabel className="text-xs font-semibold text-slate-500">{g.label}</SelectLabel>
                {g.views.map((v) => (
                  <SelectItem key={v.id} value={v.id}>
                    {v.name}
                  </SelectItem>
                ))}
              </SelectGroup>
            </React.Fragment>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

function SummaryLines({ lines }) {
  return (
    <ul className="flex flex-col gap-1 text-sm text-slate-800">
      {(lines?.length ? lines : [{ depth: 0, text: EMPTY_FILTER_TEXT }]).map((l, i) => (
        <li
          key={i}
          style={{ paddingLeft: `${l.depth * 0.75}rem` }}
          className={cn("text-pretty break-words", l.group && "text-xs font-semibold text-slate-500")}
        >
          {l.text}
        </li>
      ))}
    </ul>
  );
}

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

function FiltersSummary({ summary, canSave, saving, saveErrors, onEdit, onSave, onDiscard, onSaveAs }) {
  const dirty = !!summary?.dirty;
  return (
    <section aria-labelledby="filters-summary-heading" className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <h3 id="filters-summary-heading" className="text-xs font-semibold text-slate-600">
          Filters
        </h3>
        <Button type="button" variant="ghost" size="sm" className="h-7 gap-1.5 px-2 text-sky-800 hover:bg-sky-50" onClick={onEdit}>
          <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
          Edit
        </Button>
      </div>

      <div
        className={cn(
          "flex flex-col gap-2 rounded-xl border px-3 py-2.5",
          dirty ? "border-amber-300 bg-amber-50/70" : "border-slate-200 bg-slate-50/70"
        )}
      >
        <SummaryLines lines={summary?.lines} />
        {summary?.search ? <p className="break-words text-xs text-slate-600">{summary.search}</p> : null}
        {dirty ? (
          <p className="text-xs text-pretty text-amber-900" role="status">
            Not saved yet — the list still shows the saved filters.
          </p>
        ) : null}
      </div>

      <ErrorLines lines={saveErrors} />

      {dirty ? (
        <div className="flex gap-2">
          {canSave ? (
            <Button type="button" size="sm" className="flex-1" onClick={onSave} disabled={saving}>
              {saving ? "Saving…" : "Save"}
            </Button>
          ) : null}
          <Button type="button" size="sm" variant="outline" className="flex-1" onClick={onDiscard} disabled={saving}>
            Discard
          </Button>
        </div>
      ) : null}
      <Button type="button" size="sm" variant="outline" className="w-full gap-1.5" onClick={onSaveAs} disabled={saving}>
        <CopyPlus className="h-3.5 w-3.5" aria-hidden="true" />
        Save as view…
      </Button>
    </section>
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
export function FiltersSheet({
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

export default FiltersPanel;
