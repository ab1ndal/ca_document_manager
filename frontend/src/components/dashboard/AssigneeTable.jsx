import React, { useState } from "react";
import { DASH, formatCount } from "@/lib/dashboard";

const TOP = 15;
const th = "py-1.5 pr-3 font-medium";
const none = <span aria-label="none">{DASH}</span>;

/** "Who holds it in ACC" (holders) or "By response initials" (responses). Top 15 + "Show all N". */
export default function AssigneeTable({ block, kind = "holders", onOpenRow }) {
  const [all, setAll] = useState(false);
  const rows = block?.rows || [];
  const shown = all ? rows : rows.slice(0, TOP);
  const holders = kind === "holders";
  return (
    <figure className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <figcaption>
        <span className="block text-sm font-semibold text-slate-800">{holders ? "Who holds it in ACC" : "By response initials"}</span>
        <span className="block text-xs text-slate-600">
          {holders
            ? "Whose court each open RFI is in. NYA answers through one ACC account, so NYA's own items are one row."
            : "NYA's responses in the period, by the initials at the start of the response."}
        </span>
      </figcaption>
      {rows.length === 0 ? (
        <p className="mt-3 text-sm text-slate-600">{holders ? "No RFIs with NYA now." : "No responses in this period."}</p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className={`${th} sticky left-0 bg-white`}>{holders ? "Holder" : "Initials"}</th>
                {holders ? (
                  <>
                    <th className={th}>Awaiting NYA</th>
                    <th className={th}>Answered, waiting on others</th>
                    <th className={th}>Overdue</th>
                    <th className={th}>Oldest waiting (business days)</th>
                  </>
                ) : (
                  <>
                    <th className={th}>Responses</th>
                    <th className={th}>Median business days</th>
                    <th className={th}>On time</th>
                    <th className={th}>Late</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.label} className="border-t border-slate-100">
                  <td className="sticky left-0 bg-white py-1.5 pr-3">
                    {holders && onOpenRow ? (
                      <button type="button" onClick={() => onOpenRow(r)} className="text-left font-medium text-sky-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600">
                        {r.label}
                      </button>
                    ) : (
                      r.label
                    )}
                  </td>
                  {holders ? (
                    <>
                      <td className="py-1.5 pr-3">{r.awaitingNya}</td>
                      <td className="py-1.5 pr-3">{r.answeredWaitingOnOthers}</td>
                      <td className={`py-1.5 pr-3 ${r.overdue ? "font-medium text-red-800" : ""}`}>{r.overdue}</td>
                      <td className="py-1.5 pr-3">{r.oldestAgeDays == null ? none : r.oldestAgeDays}</td>
                    </>
                  ) : (
                    <>
                      <td className="py-1.5 pr-3">{formatCount(r.responded)}</td>
                      <td className="py-1.5 pr-3">{r.medianDays == null ? none : r.medianDays}</td>
                      <td className="py-1.5 pr-3">{formatCount(r.onTime)}</td>
                      <td className="py-1.5 pr-3">{formatCount(r.late)}</td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
            {holders && block?.total ? (
              <tfoot>
                <tr className="border-t border-slate-300 font-medium">
                  <td className="sticky left-0 bg-white py-1.5 pr-3">Total (each RFI once)</td>
                  <td className="py-1.5 pr-3">{block.total.awaitingNya}</td>
                  <td className="py-1.5 pr-3">{block.total.answeredWaitingOnOthers}</td>
                  <td className="py-1.5 pr-3">{block.total.overdue}</td>
                  <td className="py-1.5 pr-3">{block.total.oldestAgeDays == null ? none : block.total.oldestAgeDays}</td>
                </tr>
              </tfoot>
            ) : null}
          </table>
          {holders ? <p className="mt-2 text-xs text-slate-500">An RFI with two assignees counts under both.</p> : null}
          {rows.length > TOP && !all ? (
            <button type="button" onClick={() => setAll(true)} className="mt-2 text-sm font-medium text-sky-700 hover:underline">
              Show all {rows.length}
            </button>
          ) : null}
        </div>
      )}
    </figure>
  );
}
