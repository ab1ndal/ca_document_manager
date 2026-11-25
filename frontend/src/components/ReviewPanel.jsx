import React, { useState } from "react";
import { ChevronDown, ChevronRight, Check, X, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Badge, NewStateBadge } from "@/components/Badges";

function RowSummary({ row }) {
  return (
    <div className="min-w-0 flex-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-slate-800">{row.customIdentifier || row.id}</span>
        <NewStateBadge state={row.newState} />
        {row.decisionStale ? (
          <Badge className="border-amber-200 bg-amber-50 text-amber-800" title="The evidence changed since this RFI was decided">
            signals changed
          </Badge>
        ) : null}
        {row.status ? <span className="text-xs text-slate-400">{row.status}</span> : null}
      </div>
      <p className="truncate text-sm text-slate-700" title={row.title || ""}>{row.title || "-"}</p>
      {row.reason ? <p className="text-xs text-slate-500">{row.reason}</p> : null}
    </div>
  );
}

/**
 * Shared Accept/Reject list for uncertain matches. Rendered even when the main table is empty.
 * canDecide=false (cached/offline data) disables the buttons; pending rows are disabled until
 * the server answers (bounded by the decision timeout).
 */
export default function ReviewPanel({ review = [], rejected = [], onDecide, canDecide = true, pending = {} }) {
  const [showRejected, setShowRejected] = useState(false);

  return (
    <div className="flex max-h-full flex-col rounded-2xl border border-slate-200 bg-white shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
        <div>
          <p className="text-sm font-semibold text-slate-700">Needs review ({review.length})</p>
          <p className="text-xs text-slate-500">Possible matches — Accept adds to the list for everyone, Reject hides it.</p>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {review.length === 0 ? (
          <p className="px-4 py-3 text-sm text-slate-400">Nothing needs review.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {review.map((row) => {
              const busy = !!pending[row.id];
              return (
                <li key={row.id} className="flex items-start gap-3 px-4 py-2.5">
                  <RowSummary row={row} />
                  <div className="flex shrink-0 gap-2">
                    <Button size="sm" variant="outline" className="border-emerald-200 text-emerald-700" disabled={!canDecide || busy} onClick={() => onDecide(row, "accepted")}>
                      <Check className="h-3.5 w-3.5" /> Accept
                    </Button>
                    <Button size="sm" variant="outline" className="border-rose-200 text-rose-700" disabled={!canDecide || busy} onClick={() => onDecide(row, "rejected")}>
                      <X className="h-3.5 w-3.5" /> Reject
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}

        <Collapsible open={showRejected} onOpenChange={setShowRejected} className="border-t border-slate-100">
          <CollapsibleTrigger asChild>
            <button type="button" className="flex w-full items-center gap-1.5 px-4 py-2 text-left text-sm font-medium text-slate-600 hover:bg-slate-50">
              {showRejected ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
              Rejected ({rejected.length})
            </button>
          </CollapsibleTrigger>
          <CollapsibleContent>
            {rejected.length === 0 ? (
              <p className="px-4 pb-3 text-sm text-slate-400">No rejected RFIs.</p>
            ) : (
              <ul className="divide-y divide-slate-100">
                {rejected.map((row) => (
                  <li key={row.id} className="flex items-start gap-3 px-4 py-2.5 opacity-80">
                    <RowSummary row={row} />
                    <Button size="sm" variant="outline" disabled={!canDecide || !!pending[row.id]} onClick={() => onDecide(row, null)}>
                      <Undo2 className="h-3.5 w-3.5" /> Undo
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </CollapsibleContent>
        </Collapsible>
      </div>
    </div>
  );
}
