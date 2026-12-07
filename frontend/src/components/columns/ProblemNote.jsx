import React from "react";
import { AlertCircle, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * A refused NYA-column write inside its dialog: the words, and "Reload view" when the view
 * changed meanwhile (`problem.stale`). problem: {text, stale} | null.
 */
export default function ProblemNote({ problem, onReload, busy = false }) {
  if (!problem) return null;
  return (
    <div role="alert" className="flex flex-col gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-900">
      <p className="flex items-start gap-1.5">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <span className="text-pretty">{problem.text}</span>
      </p>
      {problem.stale && onReload ? (
        <Button type="button" variant="outline" size="sm" className="self-start bg-white" onClick={onReload} disabled={busy}>
          <RefreshCw aria-hidden="true" />
          Reload view
        </Button>
      ) : null}
    </div>
  );
}
