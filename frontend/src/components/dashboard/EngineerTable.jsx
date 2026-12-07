import React from "react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { DASH, ENGINEER_FOOTNOTE, ENGINEER_TITLE, engineerRows } from "@/lib/dashboard";

const th = "py-1.5 pr-3 font-medium";
const td = "py-1.5 pr-3";
const none = <span aria-label="none">{DASH}</span>;

/**
 * "Open RFIs per engineer": the awaiting-NYA RFIs of the picked project-wide Person column, per
 * person (a team counts the RFI for each member; "Lead on" = first in the team), then "No
 * engineer assigned" and the total (each RFI once). `columns` > 1: a "Person column" select.
 */
export default function EngineerTable({ block, columns = [], value, onPick }) {
  const rows = engineerRows(block);
  const people = rows.filter((r) => r.kind === "person");
  return (
    <figure className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <figcaption className="flex flex-wrap items-start justify-between gap-2">
        <span>
          <span className="block text-sm font-semibold text-slate-800">{ENGINEER_TITLE}</span>
          <span className="block text-xs text-slate-600">
            RFIs awaiting NYA, by the people in {block?.column?.name ? `“${block.column.name}”` : "the Person column"}.
          </span>
        </span>
        {columns.length > 1 ? (
          <Select value={value || columns[0].id} onValueChange={onPick}>
            <SelectTrigger aria-label="Person column" className="h-8 w-auto min-w-[10rem] text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {columns.map((c) => (
                <SelectItem key={c.id} value={c.id}>
                  {c.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : null}
      </figcaption>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full text-left text-sm tabular-nums">
          <thead className="text-xs text-slate-500">
            <tr>
              <th scope="col" className={`${th} sticky left-0 bg-white`}>Engineer</th>
              <th scope="col" className={th}>Awaiting NYA</th>
              <th scope="col" className={th}>Overdue</th>
              <th scope="col" className={th}>Due in the next 5 business days</th>
              <th scope="col" className={th}>Oldest waiting (business days)</th>
              <th scope="col" className={th}>Lead on</th>
            </tr>
          </thead>
          <tbody>
            {rows
              .filter((r) => r.kind !== "total")
              .map((r, i) => (
                <tr key={`${i}:${r.kind}:${r.label}`} className="border-t border-slate-100">
                  <th scope="row" className={`${td} sticky left-0 bg-white font-normal ${r.kind === "unassigned" ? "text-slate-600" : ""}`}>{r.label}</th>
                  <td className={td}>{r.awaitingNya}</td>
                  <td className={`${td} ${r.overdue ? "font-medium text-red-800" : ""}`}>{r.overdue}</td>
                  <td className={td}>{r.dueSoon}</td>
                  <td className={td}>{r.oldestAgeDays == null ? none : r.oldestAgeDays}</td>
                  <td className={td}>{r.lead == null ? none : r.lead}</td>
                </tr>
              ))}
          </tbody>
          {rows.some((r) => r.kind === "total") ? (
            <tfoot>
              {rows
                .filter((r) => r.kind === "total")
                .map((r) => (
                  <tr key="total" className="border-t border-slate-300 font-medium">
                    <th scope="row" className={`${td} sticky left-0 bg-white`}>{r.label}</th>
                    <td className={td}>{r.awaitingNya}</td>
                    <td className={td}>{r.overdue}</td>
                    <td className={td}>{r.dueSoon}</td>
                    <td className={td}>{r.oldestAgeDays == null ? none : r.oldestAgeDays}</td>
                    <td className={td}>{none}</td>
                  </tr>
                ))}
            </tfoot>
          ) : null}
        </table>
        {!people.length ? <p className="mt-2 text-sm text-slate-600">No one in this column holds an RFI awaiting NYA.</p> : null}
        <p className="mt-2 text-xs text-slate-500">{ENGINEER_FOOTNOTE}</p>
      </div>
    </figure>
  );
}
