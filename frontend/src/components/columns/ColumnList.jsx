import React, { useEffect, useMemo, useRef, useState } from "react";
import { Archive, ArrowDown, ArrowUp, ChevronDown, ChevronRight, CircleHelp, EyeOff, GripVertical, Lock, Pencil, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Badge } from "@/components/Badges";
import { NAME_MISSING, NAME_MISSING_HINT } from "@/lib/fieldCatalog";
import { ALWAYS_SHOWN, GONE_HINT, HIDDEN_GROUP, HIDDEN_HINT, REMOVE_COLUMN, availableByCategory, columnRows, removedText } from "@/lib/columnsPanel";
import { ARCHIVED_HINT, NOT_LOADED_HINT } from "@/lib/internalColumnsPanel";
import { addColumn, isRemovableColumn, moveColumn, nudgeColumn, removeColumn, takeOffColumn, toggleColumn } from "@/lib/viewsConfig";
import { cn } from "@/lib/utils";

/** Marks a column the team fills in (kept in this app, not in ACC). */
export function NyaBadge() {
  return (
    <Badge className="shrink-0 border-nya-rule bg-nya-wash text-nya-ink" title="An NYA column: your team fills it in; it is not an ACC field.">
      NYA
    </Badge>
  );
}

function NameMissing() {
  return (
    <Badge className="shrink-0 border-amber-200 bg-amber-50 text-amber-800" title={NAME_MISSING_HINT}>
      {NAME_MISSING}
    </Badge>
  );
}

/**
 * A view's columns as one ordered list: Show switch (on = shown), drag handle and always-visible
 * up/down buttons per row; required columns (`locked`) show a lock and "Always shown" instead of
 * the switch. Columns Project setup hides are listed greyed at the end under "Hidden for this
 * project" (kept in `columns`, never dropped), and so are saved columns ACC's field list no
 * longer has (marked "No longer in ACC's field list"). ACC columns that aren't required, and the
 * ones ACC no longer lists, carry a ✕ that removes them from the view's list (their field is
 * offered under "Add column" again; applied on Save). `onOpenSetupFields`: link to setup →
 * Fields (only for people who may open setup). A move with the arrows keeps focus on the row
 * (the other arrow once it reaches the top or bottom) and is announced politely.
 */
export function ColumnRows({ columns, onChange, fieldSource, viewId = null, locked, required = locked, onOpenSetupFields, onEditNya = null, canEditNya = null, disabled = false, idPrefix = "col" }) {
  const [dragged, setDragged] = useState(null);
  const { listed, hidden: setupHidden, gone, archived, notLoaded } = useMemo(
    () => columnRows(columns, fieldSource, locked, { viewId }),
    [columns, fieldSource, locked, viewId]
  );
  const hidden = [...setupHidden, ...gone.map((row) => ({ ...row, gone: true }))];
  const arrows = useRef(new Map()); // `${key}:up|down` -> button
  const focusAfterMove = useRef(null); // `${key}:up|down`, focused once the move renders
  const [announcement, setAnnouncement] = useState("");
  const removes = useRef(new Map()); // key -> its ✕
  const focusAfterRemove = useRef(null); // the ✕ key to focus once the removal renders, or ADD

  useEffect(() => {
    if (!focusAfterMove.current) return;
    arrows.current.get(focusAfterMove.current)?.focus();
    focusAfterMove.current = null;
  }, [listed]);
  useEffect(() => {
    const want = focusAfterRemove.current;
    if (!want) return;
    focusAfterRemove.current = null;
    const el = (want !== ADD && removes.current.get(want)) || document.getElementById(addButtonId(idPrefix));
    el?.focus();
  }, [columns, idPrefix]);

  // Remove a column (✕): focus the next row's ✕ in the same list, else "Add column"; say so.
  const remove = (row, rows) => {
    const at = rows.findIndex((r) => r.key === row.key);
    const next = rows.slice(at + 1).find((r) => r.removable);
    focusAfterRemove.current = next ? next.key : ADD;
    onChange(removeColumn(columns, row.key, required));
    setAnnouncement(removedText(row.label));
  };
  const removeRef = (key) => (el) => {
    if (el) removes.current.set(key, el);
    else removes.current.delete(key);
  };
  const listedRows = listed.map((r) => ({ ...r, removable: !r.nya && isRemovableColumn(r.key, required) }));
  const goneRows = hidden.map((r) => ({ ...r, removable: !!r.gone && isRemovableColumn(r.key, required) }));

  const nudge = (row, index, delta) => {
    const to = index + delta;
    if (to < 0 || to >= listed.length) return;
    onChange(nudgeColumn(columns, listed, index, delta));
    // At the top / bottom this arrow turns off: keep focus on the row's other arrow.
    const dir = delta < 0 ? (to === 0 ? "down" : "up") : to === listed.length - 1 ? "up" : "down";
    focusAfterMove.current = `${row.key}:${dir}`;
    setAnnouncement(`${row.label} moved to position ${to + 1} of ${listed.length}`);
  };
  const arrowRef = (key, dir) => (el) => {
    if (el) arrows.current.set(`${key}:${dir}`, el);
    else arrows.current.delete(`${key}:${dir}`);
  };

  return (
    <div className="space-y-5">
      <p className="sr-only" aria-live="polite" role="status">{announcement}</p>
      {listed.length === 0 ? (
        <p className="rounded-lg border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-500">
          No columns yet. Add one below.
        </p>
      ) : (
        <div className="space-y-1.5">
        <div className="flex items-center justify-between px-3 text-xs font-medium text-slate-500" aria-hidden="true">
          <span>In table order</span>
          <span>Show</span>
        </div>
        <ul className="space-y-1.5" aria-label="Columns, in table order">
          {listed.map((row, index) => {
            const id = `${idPrefix}-show-${index}`;
            return (
              <li
                key={row.key}
                draggable={!disabled}
                onDragStart={() => setDragged(row.key)}
                onDragOver={(e) => {
                  e.preventDefault();
                  if (dragged && dragged !== row.key) onChange(moveColumn(columns, dragged, row.key));
                }}
                onDragEnd={() => setDragged(null)}
                className={cn(
                  "flex items-center gap-2 rounded-lg border border-slate-200 bg-white py-1.5 pl-2 pr-3 transition-colors hover:border-sky-300",
                  dragged === row.key && "opacity-50"
                )}
              >
                <GripVertical className="h-4 w-4 shrink-0 cursor-grab text-slate-400" aria-hidden="true" />
                <label
                  htmlFor={row.locked ? undefined : id}
                  className={cn(
                    "flex min-w-0 flex-1 items-center gap-2 text-sm",
                    row.enabled ? "text-slate-800" : "text-slate-500"
                  )}
                  title={row.label}
                >
                  <span className="truncate">{row.label}</span>
                  {row.unnamed ? <NameMissing /> : null}
                  {row.nya ? <NyaBadge /> : null}
                </label>
                {row.nya && onEditNya && canEditNya?.(row.internal) ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 shrink-0 text-slate-600"
                    disabled={disabled}
                    onClick={() => onEditNya(row.internal)}
                    aria-label={`Edit NYA column ${row.label}`}
                    title="Rename, change options or archive"
                  >
                    <Pencil aria-hidden="true" />
                  </Button>
                ) : null}
                <div className="flex shrink-0 items-center">
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 text-slate-600"
                    ref={arrowRef(row.key, "up")}
                    disabled={disabled || index === 0}
                    onClick={() => nudge(row, index, -1)}
                    aria-label={`Move ${row.label} up`}
                  >
                    <ArrowUp aria-hidden="true" />
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 text-slate-600"
                    ref={arrowRef(row.key, "down")}
                    disabled={disabled || index === listed.length - 1}
                    onClick={() => nudge(row, index, 1)}
                    aria-label={`Move ${row.label} down`}
                  >
                    <ArrowDown aria-hidden="true" />
                  </Button>
                </div>
                {listedRows[index].removable ? (
                  <RemoveButton ref={removeRef(row.key)} label={row.label} disabled={disabled} onClick={() => remove(row, listedRows)} />
                ) : (
                  <span className="h-7 w-7 shrink-0" aria-hidden="true" />
                )}
                {row.locked ? (
                  <span className="flex w-[7.5rem] shrink-0 items-center justify-end gap-1.5 text-xs text-slate-500">
                    <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                    {ALWAYS_SHOWN}
                  </span>
                ) : (
                  <span className="flex w-[7.5rem] shrink-0 items-center justify-end">
                    <Switch
                      id={id}
                      checked={row.enabled}
                      disabled={disabled}
                      onCheckedChange={() => onChange(toggleColumn(columns, row.key))}
                      aria-label={`Show ${row.label}`}
                    />
                  </span>
                )}
              </li>
            );
          })}
        </ul>
        </div>
      )}

      {archived.length || notLoaded.length ? (
        <section aria-labelledby={`${idPrefix}-archived-heading`} className="space-y-2">
          <div>
            <h3 id={`${idPrefix}-archived-heading`} className="text-sm font-semibold text-slate-700">
              Archived NYA columns ({archived.length + notLoaded.length})
            </h3>
            <p className="text-xs text-pretty text-slate-500">{archived.length ? ARCHIVED_HINT : NOT_LOADED_HINT}</p>
          </div>
          <ul className="space-y-1.5" aria-label="Archived NYA columns">
            {[...archived, ...notLoaded].map((row) => (
              <li
                key={row.key}
                className="flex items-center gap-2 rounded-lg border border-dashed border-slate-200 bg-slate-50 py-1 pl-3 pr-1.5 text-sm text-slate-500"
              >
                {row.reason === "archived" ? <Archive className="h-4 w-4 shrink-0" aria-hidden="true" /> : <CircleHelp className="h-4 w-4 shrink-0" aria-hidden="true" />}
                <span className="truncate" title={row.label}>{row.label}</span>
                <span className="ml-auto shrink-0 text-xs">{row.reason === "archived" ? "Archived" : "Not loaded"}</span>
                {row.reason === "archived" ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 shrink-0 px-2 text-xs text-slate-700"
                    disabled={disabled}
                    onClick={() => onChange(takeOffColumn(columns, row.key))}
                    aria-label={`Take ${row.label} off this view`}
                  >
                    Take off this view
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {hidden.length ? (
        <section aria-labelledby={`${idPrefix}-hidden-heading`} className="space-y-2">
          <div>
            <h3 id={`${idPrefix}-hidden-heading`} className="text-sm font-semibold text-slate-700">
              {HIDDEN_GROUP} ({hidden.length})
            </h3>
            {setupHidden.length ? (
              <p className="text-xs text-slate-500">
                {HIDDEN_HINT}{" "}
                {onOpenSetupFields ? (
                  <button
                    type="button"
                    onClick={onOpenSetupFields}
                    className="font-semibold text-sky-800 underline decoration-sky-800/30 underline-offset-2 hover:decoration-sky-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
                  >
                    Open Fields
                  </button>
                ) : null}
              </p>
            ) : null}
          </div>
          <ul className="space-y-1.5" aria-label={HIDDEN_GROUP}>
            {hidden.map((row) => (
              <li
                key={row.key}
                className="flex items-center gap-2 rounded-lg border border-dashed border-slate-200 bg-slate-50 px-3 py-1.5 text-sm text-slate-500"
              >
                <EyeOff className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="truncate" title={row.label}>{row.label}</span>
                {row.gone ? <span className="ml-auto shrink-0 text-xs text-slate-500">{GONE_HINT}</span> : null}
                {goneRows.find((r) => r.key === row.key)?.removable ? (
                  <RemoveButton ref={removeRef(row.key)} label={row.label} disabled={disabled} onClick={() => remove(row, goneRows)} />
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

const ADD = "__add";
/** The id of ColumnsEditor's "Add column" button (focus lands there after the last ✕). */
const addButtonId = (idPrefix) => `${idPrefix}-add-button`;

/** The ✕ "Remove from this view" of an ACC column row. */
const RemoveButton = React.forwardRef(function RemoveButton({ label, disabled, onClick }, ref) {
  return (
    <Button
      ref={ref}
      type="button"
      variant="ghost"
      size="icon"
      className="h-7 w-7 shrink-0 text-slate-600 hover:text-rose-700"
      disabled={disabled}
      onClick={onClick}
      aria-label={`Remove ${label} from this view`}
      title={REMOVE_COLUMN}
    >
      <X aria-hidden="true" />
    </Button>
  );
});

const DEFAULT_OPEN = { core: true, customAttributes: true };

/**
 * The fields that can still be added, by category (collapsible); a click adds the field as a
 * shown column at the end. `fieldsFailed`: the catalog could not be loaded (no list yet).
 */
export function AvailableFields({ columns, fieldSource, viewId = null, fieldsFailed, onAdd, disabled = false, className }) {
  const [open, setOpen] = useState(DEFAULT_OPEN);
  const groups = useMemo(() => availableByCategory(columns, fieldSource, { viewId }), [columns, fieldSource, viewId]);
  const anyFields = groups.length > 0;

  if (!anyFields) {
    const known = (fieldSource?.catalog?.fields?.length ?? 0) > 0;
    return (
      <p className={cn("py-6 text-center text-sm text-slate-500", className)} role="status">
        {known ? "Every field is already a column." : fieldsFailed ? "Fields couldn't be loaded." : "Loading fields…"}
      </p>
    );
  }

  return (
    <div className={cn("space-y-2", className)}>
      {groups.map(({ category, label, fields }) => {
        const isOpen = !!open[category];
        return (
          <Collapsible key={category} open={isOpen} onOpenChange={() => setOpen((o) => ({ ...o, [category]: !o[category] }))}>
            <CollapsibleTrigger className="flex w-full items-center justify-between rounded-lg bg-slate-100 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600">
              <span>{label}</span>
              <span className="flex items-center gap-2">
                <span className="text-xs font-normal tabular-nums text-slate-500">{fields.length}</span>
                {isOpen ? <ChevronDown className="h-4 w-4" aria-hidden="true" /> : <ChevronRight className="h-4 w-4" aria-hidden="true" />}
              </span>
            </CollapsibleTrigger>
            <CollapsibleContent className="mt-1.5 space-y-1">
              {fields.map((f) => (
                <Button
                  key={f.key}
                  type="button"
                  variant="outline"
                  disabled={disabled}
                  onClick={() => onAdd(f)}
                  className="w-full justify-start text-left"
                  aria-label={`Add ${f.label} column`}
                >
                  <Plus className="text-slate-500" aria-hidden="true" />
                  <span className="truncate">{f.label}</span>
                  {f.unnamed ? <span className="ml-auto"><NameMissing /></span> : null}
                </Button>
              ))}
            </CollapsibleContent>
          </Collapsible>
        );
      })}
    </div>
  );
}

/**
 * The rows plus "Add column" (opens the available fields below the list), as the Columns panel
 * and Edit views use it.
 */
export function ColumnsEditor({ columns, onChange, fieldSource, viewId = null, fieldsFailed, locked, required = locked, onOpenSetupFields, onEditNya = null, canEditNya = null, disabled = false, idPrefix = "col" }) {
  const [adding, setAdding] = useState(false);
  const listId = `${idPrefix}-add`;
  return (
    <div className="space-y-4">
      <ColumnRows
        columns={columns}
        onChange={onChange}
        fieldSource={fieldSource}
        viewId={viewId}
        locked={locked}
        required={required}
        onOpenSetupFields={onOpenSetupFields}
        onEditNya={onEditNya}
        canEditNya={canEditNya}
        disabled={disabled}
        idPrefix={idPrefix}
      />
      {disabled ? null : (
        <div className="space-y-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            id={addButtonId(idPrefix)}
            onClick={() => setAdding((a) => !a)}
            aria-expanded={adding}
            aria-controls={listId}
          >
            <Plus aria-hidden="true" />
            Add column
            {adding ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
          </Button>
          {adding ? (
            <div id={listId}>
              <AvailableFields
                columns={columns}
                fieldSource={fieldSource}
                viewId={viewId}
                fieldsFailed={fieldsFailed}
                onAdd={(f) => onChange(addColumn(columns, f))}
              />
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
