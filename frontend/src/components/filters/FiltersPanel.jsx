import React from "react";
import { AlertCircle, CopyPlus, Pencil } from "lucide-react";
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

export default FiltersPanel;
