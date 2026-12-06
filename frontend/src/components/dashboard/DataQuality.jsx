import React from "react";
import { Info } from "lucide-react";
import { dataQualityLines, rfiLink } from "@/lib/dashboard";

/** One line per non-zero data-quality reason; the first 50 numbers, then "Show all N". */
export default function DataQuality({ dataQuality, projectId, onShowAll }) {
  const lines = dataQualityLines(dataQuality);
  if (!lines.length) return null;
  return (
    <section aria-label="Data quality" className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <h2 className="text-sm font-semibold text-slate-800">Data quality</h2>
      <p className="text-xs text-slate-600">These RFIs are counted with the limits named; nothing is left out silently.</p>
      <ul className="mt-2 space-y-2 text-sm">
        {lines.map((l) => (
          <li key={l.key} className="flex gap-2">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
            <div className="min-w-0">
              <p className="text-slate-800">
                {l.text}: <span className="font-medium tabular-nums">{l.count}</span>
              </p>
              <p className="text-xs text-slate-600">
                {l.numbers.map((n, i) => (
                  <React.Fragment key={n}>
                    {i ? ", " : ""}
                    <a className="text-sky-700 hover:underline" href={rfiLink(projectId, n)}>
                      {n}
                    </a>
                  </React.Fragment>
                ))}
                {l.more ? (
                  <>
                    {" "}
                    <button type="button" onClick={() => onShowAll(l)} className="font-medium text-sky-700 hover:underline">
                      Show all {l.count}
                    </button>
                  </>
                ) : null}
              </p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
