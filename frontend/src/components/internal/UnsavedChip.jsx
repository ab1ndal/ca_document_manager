import React from "react";
import { AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { openProblems, unsavedText } from "@/lib/internalEditing";

/**
 * "2 changes not saved" above the grid while NYA edits failed or conflict, so a failure on
 * another page is never silent: Retry all (failed ones), Show (first one) and Discard all.
 * A polite live region announces the count when it changes.
 */
export default function UnsavedChip({ edits, fields, onRetryAll, onShow, onDiscardAll }) {
  const problems = openProblems(edits);
  const columns = new Map((fields || []).filter((f) => f.internal).map((f) => [f.key, f.internal]));
  const list = problems.map((e) => ({ ...e, column: columns.get(e.key) })).filter((e) => e.column);
  const failed = list.filter((e) => e.status === "failed");
  return (
    <div aria-live="polite" className="contents">
      {list.length ? (
        <div className="mx-4 mb-2 flex flex-wrap items-center gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-sm text-amber-900">
          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span className="font-medium">{unsavedText(list.length)}</span>
          {failed.length ? (
            <Button size="sm" variant="outline" onClick={() => onRetryAll?.(failed)}>
              Retry all
            </Button>
          ) : null}
          <Button size="sm" variant="outline" onClick={() => onShow?.(list[0])}>
            Show
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onDiscardAll?.(list)}>
            Discard all
          </Button>
        </div>
      ) : null}
    </div>
  );
}
