import React, { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Note, Section } from "@/components/setup/parts";
import { formatDateTime } from "@/lib/dates";
import { describeSetupError } from "@/lib/setup";
import {
  SYNC_HISTORY_DESCRIPTION,
  SYNC_HISTORY_TITLE,
  fetchProjectSyncRuns,
  runRow,
} from "@/lib/syncHistory";
import { cn } from "@/lib/utils";

const TIMEOUT_MS = 15000;
const th = "whitespace-nowrap px-3 py-2 text-left text-xs font-medium text-slate-500";
const td = "px-3 py-2 align-top text-slate-700";

/**
 * Setup page "Sync history" (`manage_members`: PM, Admin): the project's recent syncs, newest
 * first, with "Show more". A failed sync says why in the app's words, never ACC's raw text.
 */
export default function SyncHistorySection({ api }) {
  const [state, setState] = useState({ runs: null, next: null, error: "", moreError: "", loadingMore: false });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    fetchProjectSyncRuns(api, {}, { timeoutMs: TIMEOUT_MS }).then(
      (res) => alive && setState({ runs: res?.runs || [], next: res?.next ?? null, error: "", moreError: "", loadingMore: false }),
      (err) => alive && setState((s) => ({ ...s, runs: null, error: describeSetupError(err, "Couldn't load the sync history.") }))
    );
    return () => {
      alive = false;
    };
  }, [api, attempt]);

  const more = useCallback(async () => {
    if (state.loadingMore || state.next === null) return;
    setState((s) => ({ ...s, loadingMore: true, moreError: "" }));
    try {
      const res = await fetchProjectSyncRuns(api, { before: state.next }, { timeoutMs: TIMEOUT_MS });
      setState((s) => ({ ...s, runs: [...(s.runs || []), ...(res?.runs || [])], next: res?.next ?? null, loadingMore: false }));
    } catch (err) {
      setState((s) => ({ ...s, loadingMore: false, moreError: describeSetupError(err, "Couldn't load more syncs.") }));
    }
  }, [api, state.loadingMore, state.next]);

  const rows = (state.runs || []).map(runRow);
  return (
    <Section id="sync-history" title={SYNC_HISTORY_TITLE} description={SYNC_HISTORY_DESCRIPTION}>
      {state.error ? (
        <Note tone="error">
          {state.error}{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </Note>
      ) : state.runs === null ? (
        <div className="flex flex-col gap-2.5" aria-busy="true" aria-label="Loading the sync history">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-4 w-2/3 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" />
          ))}
        </div>
      ) : rows.length === 0 ? (
        <p className="text-sm text-slate-500">No syncs yet. The first one runs once ACC is connected and the ACC project is chosen.</p>
      ) : (
        <div className="flex flex-col gap-3">
          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-sm">
              <thead className="bg-slate-50/70">
                <tr>
                  <th scope="col" className={th}>Started</th>
                  <th scope="col" className={th}>Sync</th>
                  <th scope="col" className={th}>Started by</th>
                  <th scope="col" className={th}>Result</th>
                  <th scope="col" className={cn(th, "text-right")}>RFIs changed</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-t border-slate-100">
                    <th scope="row" className={cn(td, "whitespace-nowrap text-left font-normal tabular-nums")}>
                      {formatDateTime(r.startedAt) || "–"}
                    </th>
                    <td className={cn(td, "whitespace-nowrap")}>{r.kind}</td>
                    <td className={cn(td, "whitespace-nowrap")}>{r.trigger}</td>
                    <td className={td}>
                      <span className={cn("font-medium", r.failed ? "text-rose-800" : r.result === "Done with warnings" ? "text-amber-900" : "text-slate-800")}>
                        {r.result}
                      </span>
                      {r.why ? <span className="block text-xs text-slate-600">{r.why}</span> : null}
                    </td>
                    <td className={cn(td, "text-right tabular-nums")}>{r.changed ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {state.moreError ? <Note tone="error">{state.moreError}</Note> : null}
          {state.next !== null ? (
            <div>
              <Button type="button" variant="outline" size="sm" onClick={more} disabled={state.loadingMore} aria-busy={state.loadingMore || undefined}>
                {state.loadingMore ? "Loading…" : "Show more"}
              </Button>
            </div>
          ) : null}
        </div>
      )}
    </Section>
  );
}
