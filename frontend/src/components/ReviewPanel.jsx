import React, { useState } from "react";
import { ChevronDown, ChevronRight, Check, X, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Badge, NewStateBadge } from "@/components/Badges";
import { reasonLabel, statusLabel } from "@/lib/labels";
import { REVIEW_HEADING_ID } from "@/lib/focus";

function RowSummary({ row, onOpen }) {
  return (
    <div className="min-w-0 flex-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-slate-800">{row.customIdentifier || "RFI"}</span>
        <NewStateBadge state={row.newState} />
        {row.decisionStale ? (
          <Badge className="border-amber-200 bg-amber-50 text-amber-800" title="The evidence changed since this RFI was decided">
            Signals changed
          </Badge>
        ) : null}
        {row.status ? <span className="text-xs text-slate-500">{statusLabel(row.status)}</span> : null}
      </div>
      {onOpen ? (
        <button
          type="button"
          onClick={() => onOpen(row)}
          title={row.title ? `${row.title} — open the full RFI` : "Open the full RFI"}
          className="block max-w-full truncate rounded-sm text-left text-sm text-slate-700 underline decoration-slate-300 underline-offset-2 hover:text-slate-950 hover:decoration-slate-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
        >
          {row.title || "Untitled RFI"}
        </button>
      ) : (
        <p className="truncate text-sm text-slate-700" title={row.title || undefined}>{row.title || "-"}</p>
      )}
      {row.reason ? <p className="text-xs text-slate-500">{reasonLabel(row.reason)}</p> : null}
    </div>
  );
}

/** Collapsed list of decided RFIs with Undo (returns the RFI to its automatic placement). */
function DecidedList({ title, rows, verb, onDecide, canDecide, allowDecide, pending, onOpen }) {
  const [open, setOpen] = useState(false);
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="border-t border-slate-100">
      <CollapsibleTrigger asChild>
        <button type="button" className="flex w-full items-center gap-1.5 px-4 py-2 text-left text-sm font-medium text-slate-600 hover:bg-slate-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-sky-600">
          {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          {title} ({rows.length})
        </button>
      </CollapsibleTrigger>
      <CollapsibleContent>
        {rows.length === 0 ? (
          <p className="px-4 pb-3 text-sm text-slate-500">No {title.toLowerCase()} RFIs.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {rows.map((row) => (
              <li key={row.id} className="flex items-start gap-3 px-4 py-2.5">
                <RowSummary row={row} onOpen={onOpen && ((r) => onOpen(r, rows))} />
                {allowDecide ? (
                  <Button size="sm" variant="outline" disabled={!canDecide || !!pending[row.id]} onClick={() => onDecide(row, null)} aria-label={`Undo ${verb} for RFI ${row.customIdentifier || "this RFI"}`}>
                    <Undo2 className="h-3.5 w-3.5" /> Undo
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
 * Shared Accept/Reject list for uncertain matches. Rendered even when the main table is empty.
 * allowDecide=false (no "decide" permission on this project) hides the buttons; canDecide=false
 * (cached/offline data) disables them; pending rows are disabled until the server answers
 * (bounded by the decision timeout).
 */
export default function ReviewPanel({ review = [], accepted = [], rejected = [], onDecide, canDecide = true, allowDecide = true, pending = {}, onOpen }) {

  return (
    <div className="flex max-h-full flex-col rounded-2xl border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
        <div>
          <h2 id={REVIEW_HEADING_ID} tabIndex={-1} className="text-sm font-semibold text-slate-700 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600">Needs review ({review.length})</h2>
          <p className="text-xs text-slate-500">
            {allowDecide
              ? "Possible matches — Accept adds to the list for everyone, Reject hides it."
              : "Possible matches — view only. Your PM or team decides which belong here."}
          </p>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {review.length === 0 ? (
          <p className="px-4 py-3 text-sm text-slate-500">Nothing needs review.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {review.map((row) => {
              const busy = !!pending[row.id];
              const rfi = row.customIdentifier || "this RFI";
              return (
                <li key={row.id} className="flex items-start gap-3 px-4 py-2.5">
                  <RowSummary row={row} onOpen={onOpen && ((r) => onOpen(r, review))} />
                  {allowDecide ? (
                    <div className="flex shrink-0 gap-2">
                      <Button size="sm" variant="outline" className="border-emerald-200 text-emerald-700 hover:bg-emerald-50 hover:text-emerald-800" disabled={!canDecide || busy} onClick={() => onDecide(row, "accepted")} aria-label={`Accept RFI ${rfi} into this increment`}>
                        <Check className="h-3.5 w-3.5" /> Accept
                      </Button>
                      <Button size="sm" variant="outline" className="border-rose-200 text-rose-700 hover:bg-rose-50 hover:text-rose-800" disabled={!canDecide || busy} onClick={() => onDecide(row, "rejected")} aria-label={`Reject RFI ${rfi} from this increment`}>
                        <X className="h-3.5 w-3.5" /> Reject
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
    </div>
  );
}
