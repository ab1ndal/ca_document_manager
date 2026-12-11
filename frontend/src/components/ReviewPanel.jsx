import React, { useId, useState } from "react";
import { ChevronDown, ChevronRight, Check, X, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Badge, NewStateBadge } from "@/components/Badges";
import { reasonLabel, statusLabel } from "@/lib/labels";
import { REVIEW_HEADING_ID } from "@/lib/focus";
import { useItemKind } from "@/hooks/useItemKind";
import { daysLateWords } from "@/lib/personTally";
import { DEFAULT_KIND, numberLabel } from "@/lib/itemKinds";

// The row's name in the page kind's words ("05887", "03 30 00-12 rev 1"; without a number:
// "RFI" / "No number").
const numberOf = (row, ui) => numberLabel(row, ui) || (ui.kind === DEFAULT_KIND ? ui.noun : ui.noNumber);
const identOf = (row, ui) => numberLabel(row, ui) || `this ${ui.countOne}`;

function RowSummary({ row, onOpen }) {
  const ui = useItemKind();
  return (
    <div className="min-w-0 flex-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-slate-800">{numberOf(row, ui)}</span>
        <NewStateBadge state={row.newState} />
        {Number.isInteger(row._daysLate) ? <span className="text-xs text-red-700 tabular-nums">{daysLateWords(row._daysLate)}</span> : null}
        {row.decisionStale ? (
          <Badge className="border-amber-200 bg-amber-50 text-amber-800" title={`The evidence changed since this ${ui.countOne} was decided`}>
            Signals changed
          </Badge>
        ) : null}
        {row.status ? <span className="text-xs text-slate-500">{statusLabel(row.status)}</span> : row.state ? <span className="text-xs text-slate-500">{row.state}</span> : null}
      </div>
      {onOpen ? (
        <button
          type="button"
          onClick={() => onOpen(row)}
          title={row.title ? `${row.title} — open the full ${ui.countOne}` : `Open the full ${ui.countOne}`}
          className="block max-w-full truncate rounded-sm text-left text-sm text-slate-700 underline decoration-slate-300 underline-offset-2 hover:text-slate-950 hover:decoration-slate-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
        >
          {row.title || `Untitled ${ui.countOne}`}
        </button>
      ) : (
        <p className="truncate text-sm text-slate-700" title={row.title || undefined}>{row.title || "-"}</p>
      )}
      {row.reason ? <p className="text-xs text-slate-500">{reasonLabel(row.reason)}</p> : null}
    </div>
  );
}

/** Collapsed list of decided items with Undo (returns the item to its automatic placement). */
function DecidedList({ title, rows, verb, onDecide, canDecide, allowDecide, pending, onOpen }) {
  const ui = useItemKind();
  const [open, setOpen] = useState(false);
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="border-t border-slate-100">
      <CollapsibleTrigger asChild>
        <button type="button" className="flex w-full items-center gap-1.5 px-4 py-2 text-left text-sm font-medium text-slate-600 hover:bg-slate-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-sky-600">
          {open ? <ChevronDown className="h-4 w-4" aria-hidden="true" /> : <ChevronRight className="h-4 w-4" aria-hidden="true" />}
          {title} ({rows.length})
        </button>
      </CollapsibleTrigger>
      <CollapsibleContent>
        {rows.length === 0 ? (
          <p className="px-4 pb-3 text-sm text-slate-500">No {title.toLowerCase()} {ui.countMany}.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {rows.map((row) => (
              <li key={row.id} className="flex items-start gap-3 px-4 py-2.5">
                <RowSummary row={row} onOpen={onOpen && ((r) => onOpen(r, rows))} />
                {allowDecide ? (
                  <Button size="sm" variant="outline" disabled={!canDecide || !!pending[row.id]} onClick={() => onDecide(row, null)} aria-label={`Undo ${verb} for ${ui.noun} ${identOf(row, ui)}`}>
                    <Undo2 className="h-3.5 w-3.5" aria-hidden="true" /> Undo
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}

/**
 * Shared Accept/Reject list for uncertain matches. Rendered even when the main table is empty;
 * collapsed to one line unless `open` (controlled by the page, remembered per person).
 * allowDecide=false (no "decide" permission on this project) hides the buttons; canDecide=false
 * (cached/offline data) disables them; pending rows are disabled until the server answers
 * (bounded by the decision timeout).
 */
export default function ReviewPanel({ review = [], accepted = [], rejected = [], onDecide, canDecide = true, allowDecide = true, pending = {}, onOpen, open: openProp, onOpenChange }) {
  // Collapsed by default so the log keeps the height; the page passes the remembered choice.
  const [openState, setOpenState] = useState(false);
  const open = openProp ?? openState;
  const setOpen = (next) => {
    if (openProp === undefined) setOpenState(next);
    onOpenChange?.(next);
  };
  const bodyId = useId();
  const ui = useItemKind();
  const decided = [
    accepted.length ? `${accepted.length} accepted` : "",
    rejected.length ? `${rejected.length} rejected` : "",
  ].filter(Boolean).join(" · ");

  return (
    <div className="flex max-h-full flex-col rounded-xl border border-slate-200 bg-white">
      <div className={`flex items-center gap-3 px-3 py-1.5 ${open ? "border-b border-slate-100" : ""}`}>
        <h2 id={REVIEW_HEADING_ID} tabIndex={-1} className="shrink-0 text-sm font-semibold text-slate-700 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600">
          Needs review{" "}
          <span className={`ml-0.5 rounded-full px-1.5 py-px text-xs tabular-nums ${review.length ? "bg-amber-100 text-amber-900" : "bg-slate-100 text-slate-600"}`}>
            {review.length}
          </span>
        </h2>
        <p className="min-w-0 flex-1 truncate text-xs text-slate-500">
          {open
            ? allowDecide
              ? "Possible matches — Accept adds to the list for everyone, Reject hides it."
              : "Possible matches — view only. Your PM or team decides which belong here."
            : decided}
        </p>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 shrink-0 gap-1 px-2 text-xs text-slate-700"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen(!open)}
        >
          {open ? <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />}
          {open ? "Hide" : "Show"}
          <span className="sr-only"> Needs review</span>
        </Button>
      </div>

      {open ? (
      <div id={bodyId} className="max-h-64 min-h-0 flex-1 overflow-y-auto">
        {review.length === 0 ? (
          <p className="px-4 py-3 text-sm text-slate-500">Nothing needs review.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {review.map((row) => {
              const busy = !!pending[row.id];
              const ident = identOf(row, ui);
              return (
                <li key={row.id} className="flex items-start gap-3 px-4 py-2.5">
                  <RowSummary row={row} onOpen={onOpen && ((r) => onOpen(r, review))} />
                  {allowDecide ? (
                    <div className="flex shrink-0 gap-2">
                      <Button size="sm" variant="outline" className="border-emerald-200 text-emerald-700 hover:bg-emerald-50 hover:text-emerald-800" disabled={!canDecide || busy} onClick={() => onDecide(row, "accepted")} aria-label={`Accept ${ui.noun} ${ident} into this view`}>
                        <Check className="h-3.5 w-3.5" aria-hidden="true" /> Accept
                      </Button>
                      <Button size="sm" variant="outline" className="border-rose-200 text-rose-700 hover:bg-rose-50 hover:text-rose-800" disabled={!canDecide || busy} onClick={() => onDecide(row, "rejected")} aria-label={`Reject ${ui.noun} ${ident} from this view`}>
                        <X className="h-3.5 w-3.5" aria-hidden="true" /> Reject
                      </Button>
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}

        <DecidedList title="Accepted" rows={accepted} verb="accept" onDecide={onDecide} canDecide={canDecide} allowDecide={allowDecide} pending={pending} onOpen={onOpen} />
        <DecidedList title="Rejected" rows={rejected} verb="reject" onDecide={onDecide} canDecide={canDecide} allowDecide={allowDecide} pending={pending} onOpen={onOpen} />
      </div>
      ) : null}
    </div>
  );
}
