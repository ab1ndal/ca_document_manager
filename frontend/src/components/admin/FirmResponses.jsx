import React, { useCallback, useEffect, useState } from "react";
import { CircleAlert, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  PREPARING_TEXT,
  describeAdminError,
  describeNotAvailable,
  describeResponseRow,
  fetchResponses,
  ptText,
  responsesAsOf,
} from "@/lib/admin";

const th = "px-3 py-2 font-medium";
const td = "px-3 py-2 align-top";
const dash = (text, title) => (text === "—" ? <span aria-label="none" title={title || undefined}>—</span> : text);
const dashboardHref = (id) => `?${new URLSearchParams({ project: id, page: "dashboard" }).toString()}`;

/**
 * RFI response numbers per project (last 26 weeks): loaded once when shown and on Retry /
 * Refresh, never on the overview poll. Names only; each project links to its dashboard.
 */
export default function FirmResponses({ api }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  const [loading, setLoading] = useState(true);
  const reload = useCallback(() => {
    setLoading(true);
    setTick((n) => n + 1);
  }, []);

  useEffect(() => {
    const ctl = new AbortController();
    fetchResponses(api, { signal: ctl.signal }).then(
      (got) => {
        setData(got);
        setError("");
        setLoading(false);
      },
      (err) => {
        if (ctl.signal.aborted) return;
        setError(describeAdminError(err, "the RFI numbers"));
        setLoading(false);
      }
    );
    return () => ctl.abort();
  }, [api, tick]);

  const rows = data?.projects || [];
  return (
    <section aria-label="RFI numbers" className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-3">
        <p className="text-sm font-medium text-slate-700">{data ? responsesAsOf(rows, data.weeks) : "RFI numbers (last 26 weeks)"}</p>
        <Button size="sm" variant="outline" onClick={reload} disabled={loading}>
          <RotateCw aria-hidden="true" />
          Refresh
        </Button>
      </div>
      {error ? (
        <div role="alert" className="flex items-center gap-3 px-4 py-3 text-sm text-red-800">
          {error}
          <Button size="sm" variant="outline" onClick={reload}>Retry</Button>
        </div>
      ) : null}
      {!data && loading ? <p className="px-4 py-3 text-sm text-slate-600" role="status">Loading RFI numbers…</p> : null}
      {data && !rows.length ? <p className="px-4 py-3 text-sm text-slate-600">No projects yet.</p> : null}
      {rows.length ? (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className={`${th} sticky left-0 bg-white`}>Project</th>
                <th className={th}>Awaiting NYA</th>
                <th className={th}>Overdue</th>
                <th className={th}>Oldest waiting</th>
                <th className={th}>On time (26 weeks)</th>
                <th className={th}>Median response (26 weeks)</th>
                <th className={th}>Received (26 weeks)</th>
                <th className={th}>PM</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const name = (
                  <a href={dashboardHref(r.project.id)} className="font-medium text-sky-700 underline-offset-2 hover:underline">
                    {r.project.name || "Untitled project"}
                  </a>
                );
                const pm = describeResponseRow(r).pms;
                if (r.notAvailable || r.pending || (r.error && r.awaitingNya === undefined)) {
                  const text = r.notAvailable ? describeNotAvailable(r.notAvailable) : r.pending ? PREPARING_TEXT : "Couldn't read";
                  return (
                    <tr key={r.project.id} className="border-t border-slate-100">
                      <td className={`${td} sticky left-0 bg-white`}>{name}</td>
                      <td className={`${td} text-slate-600`} colSpan={6}>
                        {text}
                        {r.error && !r.notAvailable ? (
                          <Button size="sm" variant="ghost" className="ml-2" onClick={reload}>Retry</Button>
                        ) : null}
                      </td>
                      <td className={`${td} ${r.pms?.length ? "" : "text-slate-500"}`}>{pm}</td>
                    </tr>
                  );
                }
                const w = describeResponseRow(r);
                return (
                  <tr key={r.project.id} className="border-t border-slate-100">
                    <td className={`${td} sticky left-0 bg-white`}>
                      {name}
                      {r.updating ? <span className="block text-xs text-slate-500">as of {ptText(r.asOf)} · Updating</span> : null}
                    </td>
                    <td className={td} title={`With NYA now: ${r.withNyaNow ?? 0}`}>
                      {dash(w.awaiting)}
                      {w.awaitingSub ? <span className="block text-xs text-slate-500">{w.awaitingSub}</span> : null}
                    </td>
                    <td className={`${td} ${r.overdue ? "font-medium text-red-800" : ""}`} title={w.overdueTitle}>
                      {r.overdue ? (
                        <span className="inline-flex items-center gap-1">
                          <CircleAlert className="h-3.5 w-3.5" aria-hidden="true" />
                          {w.overdue}
                        </span>
                      ) : (
                        dash(w.overdue)
                      )}
                    </td>
                    <td className={td}>{dash(w.oldest)}</td>
                    <td className={td} title={w.onTimeReason || undefined}>
                      {dash(w.onTime, w.onTimeReason)}
                      {w.onTime === "—" ? <span className="block text-xs text-slate-500">{w.onTimeReason}</span> : null}
                    </td>
                    <td className={td}>
                      {dash(w.median)}
                      {w.medianReason ? <span className="block text-xs text-slate-500">{w.medianReason}</span> : null}
                    </td>
                    <td className={td}>{dash(w.received)}</td>
                    <td className={`${td} ${r.pms?.length ? "" : "text-slate-500"}`}>{w.pms}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
