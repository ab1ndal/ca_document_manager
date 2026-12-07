import React, { useEffect, useRef } from "react";
import { ArrowDown, ArrowUp, Plus, RotateCcw, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/Badges";
import { LIMITS } from "@/lib/internalColumns";
import { NONE_OPTION, newOptionUid } from "@/lib/internalColumnsPanel";
import { cn } from "@/lib/utils";

/**
 * A Choice column's options, in the order the cell picker lists them. The blank choice is
 * always first ("— None —", not editable). Saved options can be renamed, moved and retired
 * (struck through, "Retired"; restorable), never removed: cells may hold them. Options added in
 * this dialog can be removed before saving. "Add option" focuses the new row.
 *
 *   rows       [{uid, id?, label, retired, stored}]
 *   onChange   (rows) => void
 */
export default function OptionsEditor({ rows, onChange, disabled = false, idPrefix = "opt", describedBy }) {
  const inputs = useRef(new Map());
  const focusUid = useRef(null);

  useEffect(() => {
    if (!focusUid.current) return;
    inputs.current.get(focusUid.current)?.focus();
    focusUid.current = null;
  }, [rows]);

  const set = (uid, patch) => onChange(rows.map((r) => (r.uid === uid ? { ...r, ...patch } : r)));
  const move = (i, delta) => {
    const to = i + delta;
    if (to < 0 || to >= rows.length) return;
    const next = [...rows];
    const [row] = next.splice(i, 1);
    next.splice(to, 0, row);
    onChange(next);
  };
  const add = () => {
    const uid = newOptionUid();
    focusUid.current = uid;
    onChange([...rows, { uid, label: "", retired: false, stored: false }]);
  };

  return (
    <div className="space-y-1.5">
      <ol className="space-y-1.5" aria-label="Options, in the order the cell lists them">
        <li className="flex items-center gap-2 rounded-lg border border-dashed border-slate-200 bg-slate-50 px-3 py-1.5 text-sm text-slate-500">
          <span>{NONE_OPTION}</span>
          <span className="ml-auto text-xs">Blank cell</span>
        </li>
        {rows.map((row, i) => {
          const inputId = `${idPrefix}-${row.uid}`;
          const name = row.label.trim() || `option ${i + 1}`;
          return (
            <li key={row.uid} className="flex items-center gap-1.5">
              <label htmlFor={inputId} className="sr-only">{`Option ${i + 1} name`}</label>
              <Input
                id={inputId}
                ref={(el) => {
                  if (el) inputs.current.set(row.uid, el);
                  else inputs.current.delete(row.uid);
                }}
                value={row.label}
                maxLength={LIMITS.option}
                disabled={disabled}
                aria-describedby={describedBy}
                onChange={(e) => set(row.uid, { label: e.target.value })}
                className={cn("h-8 flex-1 bg-white", row.retired && "text-slate-500 line-through")}
              />
              {row.retired ? <Badge className="border-slate-200 bg-slate-100 text-slate-600">Retired</Badge> : null}
              <Button type="button" variant="ghost" size="icon" className="h-7 w-7 text-slate-600" disabled={disabled || i === 0} onClick={() => move(i, -1)} aria-label={`Move ${name} up`}>
                <ArrowUp aria-hidden="true" />
              </Button>
              <Button type="button" variant="ghost" size="icon" className="h-7 w-7 text-slate-600" disabled={disabled || i === rows.length - 1} onClick={() => move(i, 1)} aria-label={`Move ${name} down`}>
                <ArrowDown aria-hidden="true" />
              </Button>
              {row.stored ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 w-[5.25rem] justify-start px-2 text-xs text-slate-700"
                  disabled={disabled}
                  onClick={() => set(row.uid, { retired: !row.retired })}
                  aria-label={row.retired ? `Restore ${name}` : `Retire ${name}`}
                >
                  {row.retired ? <RotateCcw aria-hidden="true" /> : null}
                  {row.retired ? "Restore" : "Retire"}
                </Button>
              ) : (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 w-[5.25rem] justify-start px-2 text-xs text-slate-700"
                  disabled={disabled}
                  onClick={() => onChange(rows.filter((r) => r.uid !== row.uid))}
                  aria-label={`Remove ${name}`}
                >
                  <X aria-hidden="true" />
                  Remove
                </Button>
              )}
            </li>
          );
        })}
      </ol>
      <Button type="button" variant="outline" size="sm" onClick={add} disabled={disabled || rows.length >= LIMITS.options}>
        <Plus aria-hidden="true" />
        Add option
      </Button>
    </div>
  );
}
