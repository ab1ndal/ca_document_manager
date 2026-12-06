import React, { useId, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { AGING_ORDER } from "@/lib/dashboard";
import { ShowAsTable } from "./SeriesLines";

const label = (b) => (b === "unknown" ? "Waiting since unknown" : `${b} business days`);

/** Awaiting-NYA RFIs by business days waiting; each bar opens the list of its RFIs. */
export default function AgingBars({ aging, onOpen }) {
  const titleId = useId();
  const [table, setTable] = useState(false);
  const buckets = [...AGING_ORDER, "unknown"];
  const counts = Object.fromEntries(buckets.map((b) => [b, aging?.[b] ?? 0]));
  const max = Math.max(1, ...Object.values(counts));
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  return (
    <figure className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex items-start justify-between gap-3">
        <figcaption id={titleId}>
          <span className="block text-sm font-semibold text-slate-800">How long NYA has had them</span>
          <span className="block text-xs text-slate-600">
            {total} awaiting NYA; {counts["21+"]} waiting 21 business days or more
          </span>
        </figcaption>
        <ShowAsTable pressed={table} onToggle={() => setTable((t) => !t)} />
      </div>
      {table ? (
        <table className="mt-3 w-full text-left text-sm tabular-nums">
          <thead className="text-xs text-slate-500">
            <tr>
              <th className="py-1 pr-3 font-medium">Waiting</th>
              <th className="py-1 font-medium">RFIs</th>
            </tr>
          </thead>
          <tbody>
            {buckets.map((b) => (
              <tr key={b} className="border-t border-slate-100">
                <td className="py-1 pr-3">{label(b)}</td>
                <td className="py-1">{counts[b]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <ul role="img" aria-labelledby={titleId} className="mt-3 space-y-0">
          {buckets.map((b) => {
            const serious = b === "21+";
            return (
              <li key={b} className={b === "unknown" ? "mt-3" : undefined}>
                <button
                  type="button"
                  disabled={!counts[b]}
                  onClick={() => onOpen(b)}
                  aria-label={`${label(b)}: ${counts[b]}`}
                  className="flex min-h-11 w-full items-center gap-3 rounded-md px-1 text-left text-sm hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-sky-600 disabled:cursor-default disabled:hover:bg-transparent"
                >
                  <span className={`flex w-32 shrink-0 sm:w-40 items-center gap-1 ${serious ? "font-medium text-red-800" : "text-slate-700"}`}>
                    {serious ? <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" /> : null}
                    {label(b)}
                  </span>
                  <span className="flex h-4 flex-1 items-center" aria-hidden="true">
                    <span
                      className={`h-4 rounded-sm ${serious ? "bg-red-700" : b === "unknown" ? "bg-slate-300" : "bg-slate-500"}`}
                      style={{ width: `${(counts[b] / max) * 100}%`, minWidth: counts[b] ? 3 : 0 }}
                    />
                  </span>
                  <span className="w-8 text-right tabular-nums text-slate-800">{counts[b]}</span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </figure>
  );
}
