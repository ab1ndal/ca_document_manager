import React from "react";
import { COVERAGE_FIELDS, coverageText } from "@/lib/admin";

/** The full breakdown (side sheet). Zero shows as an en dash. */
export function CoverageList({ coverage }) {
  if (!coverage || coverage.error || coverage.notAvailable) {
    return <p className="py-1.5 text-sm text-slate-700">{coverageText(coverage)}</p>;
  }
  return (
    <>
      {COVERAGE_FIELDS.map(([k, label]) => (
        <div key={k} className="grid grid-cols-[1fr_auto] gap-3 py-1.5 text-sm">
          <dt className="text-slate-600">{label}</dt>
          <dd className="tabular-nums text-slate-900">{Number(coverage[k]) > 0 ? coverage[k] : "–"}</dd>
        </div>
      ))}
    </>
  );
}
