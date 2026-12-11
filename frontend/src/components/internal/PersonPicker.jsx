import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { ArrowLeftToLine, Loader2, RotateCw, UserPlus, X } from "lucide-react";
import ComboList from "@/components/ui/ComboList.jsx";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { MAX_TEAM, teamIds } from "@/lib/people";
import {
  ADD_ON_SETUP, INACTIVE_GROUP, LEAD, LOADING_PEOPLE, NO_TEAM, PANEL_HINT, PEOPLE_FAILED, PICKER_HINT, RELOAD_PEOPLE,
  SHOW_INACTIVE, TEAM_FULL, chipLabels, chipOf, kindWords, makeLead, markerOf, needsAllowInactive, noMatch, pickerItems,
  said, sameTeam, statusTag, teamSrText, teamValue, toggleMember, unnamedCount, unnamedFootnote,
} from "@/lib/personPicker";
import { cn } from "@/lib/utils";

const LINK =
  "rounded-sm font-medium text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600";
const ICON_BTN =
  "inline-flex h-5 w-5 items-center justify-center rounded text-slate-500 hover:bg-white hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600";

/** An initials badge (the team's shorthand); `muted` for someone inactive or left (dashed, never colour alone). */
export function Initials({ text, muted = false, className }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-flex h-5 min-w-[1.75rem] shrink-0 items-center justify-center rounded-md border px-1 text-[11px] font-semibold tabular-nums tracking-wide",
        muted ? "border-dashed border-slate-400 bg-white text-slate-600" : "border-sky-200 bg-sky-50 text-sky-900",
        className
      )}
    >
      {text || "?"}
    </span>
  );
}

const MAX_CELL_CHIPS = 3;

/**
 * A Person cell: initials chips in order (lead first), the lead's name after them when the
 * cell is wide enough, "+2" past three chips; the whole team in sr-only text (chips are
 * aria-hidden) and in the title. Inactive / left people muted with the "(inactive)" /
 * "(left NYA)" marker. `map` = the view's `internalPeople`.
 */
export function TeamCell({ value, map }) {
  const ids = teamIds(value);
  if (!ids.length) return <span className="text-slate-400">—</span>;
  const chips = ids.map((id) => chipOf(id, map));
  const lead = chips[0];
  const shown = chips.slice(0, MAX_CELL_CHIPS);
  const more = chips.length - shown.length;
  const leadMarker = markerOf(lead.status);
  const title = chips.map((c) => `${c.label}${markerOf(c.status) ? ` ${markerOf(c.status)}` : ""}`).join("; ");
  return (
    <span className="@container flex min-w-0 items-center gap-1" title={title}>
      <span className="sr-only">{teamSrText(ids, map)}</span>
      {shown.map((c, i) => (
        <Initials key={`${ids[i]}`} text={c.initials || (c.status === "unknown" ? "?" : c.name.slice(0, 3))} muted={!!markerOf(c.status) || c.status === "unknown"} />
      ))}
      {more > 0 ? (
        <span aria-hidden="true" className="shrink-0 text-xs font-medium text-slate-600">
          +{more}
        </span>
      ) : null}
      <span aria-hidden="true" className={cn("ml-0.5 hidden min-w-0 truncate @min-[11rem]:inline", leadMarker ? "text-slate-600" : "text-slate-800")}>
        {lead.name}
        {leadMarker ? ` ${leadMarker}` : ""}
      </span>
    </span>
  );
}

const printable = (key) => (typeof key === "string" && key.length === 1 ? key : "");

// what Tab reaches inside the picker (the listbox options are reached with the arrow keys)
const FOCUSABLE = 'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * The team picker body (no portal: it works inside AG Grid's popup editor and inside a popover).
 * The chosen team shows above the search as chips in order, the first marked "Lead", each with
 * "Make lead" and remove buttons; the list below toggles people (Enter or a click). Tab and
 * Shift+Tab move through the chips' buttons, the switch and Cancel / Done (with `trapFocus`, the
 * grid editor, focus wraps inside the picker); Done / Ctrl+Enter saves from anywhere in it;
 * Escape cancels; Backspace on an empty search removes the last chip. Lists the project's
 * people only.
 *
 * `value` = the stored team; `people` = the project's people list (null while loading);
 * `labels` = the view's `internalPeople` (chips for ids the list lacks). `onChange(team,
 * {allowInactive})` on every change, `onDone(team, {allowInactive, tab, shift})`, `onCancel()`.
 */
export function TeamPicker({
  columnName,
  value,
  people,
  labels,
  canSeeInactive = false,
  canManage = false,
  loading = false,
  error = null,
  onRetry,
  onOpenSetup,
  onChange,
  onDone,
  onCancel,
  trapFocus = false,
  initialQuery = "",
  autoFocus = true,
  busy = false,
  className,
}) {
  const original = useMemo(() => teamIds(value), [value]);
  const [team, setTeam] = useState(original);
  const [query, setQuery] = useState(initialQuery);
  const [showInactive, setShowInactive] = useState(false);
  const [announce, setAnnounce] = useState("");
  const inputRef = useRef(null);
  const rootRef = useRef(null);
  const hintId = useId();
  const map = useMemo(() => chipLabels(people, labels), [people, labels]);
  const items = useMemo(
    () => pickerItems(people || [], { query, showInactive: canSeeInactive && showInactive, team }),
    [people, query, showInactive, canSeeInactive, team]
  );
  const unnamed = canManage ? unnamedCount(people) : 0;

  useEffect(() => {
    if (!autoFocus) return undefined;
    const t = setTimeout(() => inputRef.current?.focus(), 0);
    return () => clearTimeout(t);
  }, [autoFocus]);

  const extra = (next) => ({ allowInactive: needsAllowInactive(original, next, people) });
  const update = (next, words) => {
    setTeam(next);
    if (words) setAnnounce(words);
    onChange?.(next, extra(next));
  };
  const toggle = (id) => {
    const { team: next, change } = toggleMember(team, id);
    const name = chipOf(id, map).name;
    if (change === "full") setAnnounce(said.full());
    else update(next, change === "added" ? said.added(name) : said.removed(name));
  };
  const lead = (id) => {
    update(makeLead(team, id), said.lead(chipOf(id, map).name));
    inputRef.current?.focus();
  };
  const remove = (id) => {
    update(team.filter((x) => x !== id), said.removed(chipOf(id, map).name));
    inputRef.current?.focus();
  };
  const done = (how = {}) => onDone?.(team, { ...extra(team), ...how, changed: !sameTeam(team, original) });

  // the search box: before the list picks (Ctrl+Enter must not toggle the highlighted person)
  const onKeyDown = (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      done();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      onCancel?.();
    } else if (e.key === "Backspace" && !query && team.length) {
      e.preventDefault();
      remove(team[team.length - 1]);
    }
  };
  // the rest of the picker (chip buttons, switch, links, Cancel / Done)
  const onGroupKeyDown = (e) => {
    if (e.defaultPrevented) return;
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      done();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      onCancel?.();
    } else if (e.key === "Tab" && trapFocus) {
      const all = [...(rootRef.current?.querySelectorAll(FOCUSABLE) || [])];
      if (!all.length) return;
      const first = all[0];
      const last = all[all.length - 1];
      if (!e.shiftKey && e.target === last) {
        e.preventDefault();
        first.focus();
      } else if (e.shiftKey && e.target === first) {
        e.preventDefault();
        last.focus();
      }
    }
  };

  const full = team.length >= MAX_TEAM;
  const empty = loading && !people ? LOADING_PEOPLE : error && !people ? PEOPLE_FAILED : noMatch(query);

  return (
    <div
      ref={rootRef}
      role="group"
      aria-label={`Team for ${columnName || "this column"}`}
      className={cn("flex w-[22rem] max-w-[calc(100vw-2rem)] flex-col gap-2 text-sm", className)}
      onKeyDown={onGroupKeyDown}
    >
      <span role="status" className="sr-only">
        {announce}
      </span>
      <div>
        <p className="mb-1 text-xs font-semibold text-slate-600">Team</p>
        {team.length ? (
          <ul aria-label="Team, lead first" className="flex flex-wrap gap-1">
            {team.map((id, i) => {
              const c = chipOf(id, map);
              const marker = markerOf(c.status);
              return (
                <li
                  key={id}
                  className={cn(
                    "inline-flex max-w-full items-center gap-1 rounded-md border py-0.5 pl-1 pr-0.5",
                    i === 0 ? "border-sky-300 bg-sky-50" : "border-slate-200 bg-slate-50",
                    marker && "border-dashed"
                  )}
                >
                  <Initials text={c.initials} muted={!!marker} />
                  <span className={cn("min-w-0 truncate text-xs", marker ? "text-slate-600" : "text-slate-800")}>
                    {c.name}
                    {marker ? ` ${marker}` : ""}
                  </span>
                  {i === 0 ? (
                    <span className="rounded bg-sky-600 px-1 text-[10px] font-semibold uppercase tracking-wide text-white">{LEAD}</span>
                  ) : (
                    <button type="button" className={ICON_BTN} aria-label={`Make ${c.name} the lead`} title="Make lead" onMouseDown={(e) => e.preventDefault()} onClick={() => lead(id)}>
                      <ArrowLeftToLine className="h-3 w-3" aria-hidden="true" />
                    </button>
                  )}
                  <button type="button" className={ICON_BTN} aria-label={`Remove ${c.name} from the team`} title="Remove" onMouseDown={(e) => e.preventDefault()} onClick={() => remove(id)}>
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-xs text-slate-500">{NO_TEAM}</p>
        )}
      </div>

      <ComboList
        label={`Find people for ${columnName || "the team"}`}
        items={items}
        query={query}
        onQueryChange={setQuery}
        onPick={(item) => toggle(item.key)}
        isChosen={(item) => team.includes(item.key)}
        multiple
        inline
        search
        inputRef={inputRef}
        placeholder="Name, initials or company"
        describedBy={hintId}
        status={full ? TEAM_FULL : undefined}
        onKeyDown={onKeyDown}
        emptyContent={empty}
        renderOption={(item) => {
          const p = item.person;
          const tag = statusTag(p.status);
          return (
            <span className="flex min-w-0 flex-1 items-center gap-2">
              <Initials text={p.initials} muted={!!tag} />
              <span className="min-w-0 flex-1 truncate">{p.name}</span>
              <span className="shrink-0 text-xs text-slate-500">{tag ? `${kindWords(p)} · ${tag}` : kindWords(p)}</span>
            </span>
          );
        }}
      />

      {error ? (
        <p className="flex items-center gap-2 text-xs text-amber-800">
          {PEOPLE_FAILED}
          <button type="button" className={LINK} onClick={() => onRetry?.()}>
            Try again
          </button>
        </p>
      ) : null}
      {!loading && !error && people && !query.trim() && !items.length && canManage && onOpenSetup ? (
        <button type="button" className={cn(LINK, "inline-flex items-center gap-1 self-start text-xs")} onClick={onOpenSetup}>
          <UserPlus className="h-3.5 w-3.5" aria-hidden="true" />
          {ADD_ON_SETUP}
        </button>
      ) : null}
      {!loading && !error && people && query.trim() && !items.length && onRetry ? (
        <button type="button" className={cn(LINK, "inline-flex items-center gap-1 self-start text-xs")} onClick={() => onRetry()}>
          <RotateCw className="h-3.5 w-3.5" aria-hidden="true" />
          {RELOAD_PEOPLE}
        </button>
      ) : null}

      {canSeeInactive ? (
        <label className="flex items-center gap-2 text-xs text-slate-700">
          <Switch checked={showInactive} onCheckedChange={setShowInactive} />
          {SHOW_INACTIVE}
        </label>
      ) : null}
      {showInactive && canSeeInactive ? <p className="text-xs text-slate-600">{INACTIVE_GROUP}.</p> : null}
      {unnamed ? (
        <p className="text-xs text-slate-600">
          {onOpenSetup ? (
            <button type="button" className={LINK} onClick={onOpenSetup}>
              {unnamedFootnote(unnamed)}
            </button>
          ) : (
            unnamedFootnote(unnamed)
          )}
        </p>
      ) : null}

      <p id={hintId} className="text-xs text-slate-500">
        {trapFocus ? PICKER_HINT : PANEL_HINT}
      </p>
      <div className="flex items-center justify-between gap-2 border-t border-slate-100 pt-2">
        {team.length ? (
          <button type="button" className={cn(LINK, "text-xs")} onMouseDown={(e) => e.preventDefault()} onClick={() => update([], "Team cleared")}>
            Clear team
          </button>
        ) : (
          <span />
        )}
        <div className="flex gap-1.5">
          <Button type="button" size="sm" variant="outline" onMouseDown={(e) => e.preventDefault()} onClick={() => onCancel?.()} disabled={busy}>
            Cancel
          </Button>
          <Button type="button" size="sm" onMouseDown={(e) => e.preventDefault()} onClick={() => done()} disabled={busy} aria-busy={busy || undefined}>
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
            Done
          </Button>
        </div>
      </div>
    </div>
  );
}

/**
 * The AG Grid popup editor of a Person cell (`cellEditorPopup: true`, no portal: picks land in
 * the grid's popup element and never end editing first). Every change goes to the grid as
 * `{team, allowInactive}` (so a click elsewhere or an idle save keeps it, like the built-in
 * editors); Done / Ctrl+Enter end editing, Escape cancels; Tab moves inside the picker (the
 * grid keeps Tab while editing: `PERSON_KEYS`). People come from the grid context's
 * `personPicker` ({people, canSeeInactive, canManage, loading, error, reload, onOpenSetup}).
 */
export function PersonCellEditor(props) {
  const { value, onValueChange, api, context, colDef, eventKey } = props;
  const pp = context?.personPicker || {};
  const [initialQuery] = useState(() => printable(eventKey));
  const stop = (cancel) => api?.stopEditing?.(cancel);
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-[0_12px_32px_-8px_rgb(15_23_42/0.25)]">
      <TeamPicker
        columnName={colDef?.context?.internal?.name}
        value={value}
        people={pp.people}
        labels={context?.internalPeople}
        canSeeInactive={!!pp.canSeeInactive}
        canManage={!!pp.canManage}
        loading={!!pp.loading}
        error={pp.error ?? null}
        onRetry={pp.reload}
        onOpenSetup={pp.onOpenSetup}
        initialQuery={initialQuery}
        trapFocus
        onChange={(team, extra) => {
          context?.onEditorInput?.(); // a person added / removed: the cell is reserved now
          onValueChange?.({ team: teamValue(team), allowInactive: !!extra.allowInactive });
        }}
        onDone={() => stop(false)}
        onCancel={() => stop(true)}
      />
    </div>
  );
}

/**
 * The detail panel's Person field: the team as text and a button that opens the picker in a
 * popover. `onOpenChange(open)` lets the caller reserve the cell on open and free it on a close
 * without a save; `onSave(team, {allowInactive})` -> Promise (the popover closes after it).
 */
export function PersonPopover({
  id, columnName, value, labels, people, canSeeInactive, canManage, loading, error, onRetry, onOpenSetup,
  onSave, onChange, onOpenChange, open, readOnly = false, describedBy, busy = false,
}) {
  const ids = teamIds(value);
  const set = (next) => onOpenChange?.(next);
  return (
    <Popover open={open} onOpenChange={(next) => !readOnly && set(next)}>
      <div className="flex min-w-0 items-start justify-between gap-2">
        <div className="min-w-0 pt-1 text-sm">
          <TeamCell value={value} map={labels} />
        </div>
        <PopoverTrigger asChild>
          <Button
            id={id}
            type="button"
            size="sm"
            variant="outline"
            disabled={busy}
            aria-disabled={readOnly || undefined}
            aria-describedby={describedBy}
            aria-label={ids.length ? `Change team for ${columnName || "this column"}` : `Assign people to ${columnName || "this column"}`}
            onClick={(e) => {
              if (readOnly) e.preventDefault();
            }}
          >
            {busy ? "Saving…" : ids.length ? "Change team" : "Assign people"}
          </Button>
        </PopoverTrigger>
      </div>
      <PopoverContent align="end" className="w-auto p-3" onOpenAutoFocus={(e) => e.preventDefault()}>
        {open ? (
          <TeamPicker
            columnName={columnName}
            value={value}
            people={people}
            labels={labels}
            canSeeInactive={canSeeInactive}
            canManage={canManage}
            loading={loading}
            error={error}
            onRetry={onRetry}
            onOpenSetup={onOpenSetup}
            busy={busy}
            onChange={onChange}
            onDone={async (team, how) => {
              if (!how.changed) {
                set(false);
                return;
              }
              await onSave?.(teamValue(team), { allowInactive: !!how.allowInactive });
              set(false);
            }}
            onCancel={() => set(false)}
          />
        ) : null}
      </PopoverContent>
    </Popover>
  );
}
