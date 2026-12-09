import React from "react";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { formatCalendarDate, formatDate } from "@/lib/dates";
import { DASH, dueColumnName, rfiLink } from "@/lib/dashboard";

const cell = (v) => (v ? v : <span aria-label="none">{DASH}</span>);

/** Side sheet listing RFIs (rows of the payload's `open`, or `{number}` only), oldest first, no cap. */
export default function RfiListSheet({ list, projectId, onClose, overdueBy }) {
  const rows = list?.rows || [];
  // the due date "overdue" counts against (project setting), named as the table names it
  const dueHeader = overdueBy === undefined ? "Due" : dueColumnName(overdueBy);
  return (
    <Sheet open={!!list} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full overflow-y-auto p-0 sm:max-w-2xl">
        <SheetHeader className="border-b border-slate-200 px-6 py-4">
          <SheetTitle>{list?.title}</SheetTitle>
          <SheetDescription>{rows.length === 1 ? "1 RFI" : `${rows.length} RFIs`}</SheetDescription>
        </SheetHeader>
        <div className="overflow-x-auto px-6 py-4">
          {list?.note ? (
            <p role="status" className="mb-3 border-l-2 border-amber-400 pl-2 text-sm text-amber-800">{list.note}</p>
          ) : null}
          <table className="w-full min-w-[32rem] text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-1 pr-3 font-medium">RFI</th>
                <th className="py-1 pr-3 font-medium">Title</th>
                <th className="py-1 pr-3 font-medium">{list?.answered ? "NYA answered" : "Waiting since"}</th>
                <th className="py-1 pr-3 font-medium">{dueHeader}</th>
                <th className="py-1 font-medium">In ACC</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.number} className="border-t border-slate-100 align-top">
                  <td className="py-1.5 pr-3 tabular-nums">
                    <a className="font-medium text-sky-700 underline-offset-2 hover:underline" href={rfiLink(projectId, r.number)}>
                      {r.number}
                    </a>
                  </td>
                  <td className="py-1.5 pr-3">{cell(r.title)}</td>
                  <td className="py-1.5 pr-3 tabular-nums">{cell(r.waitingSince && formatDate(r.waitingSince))}</td>
                  <td className="py-1.5 pr-3 tabular-nums">
                    {cell(r.due && formatCalendarDate(r.due))}
                    {r.overdue ? <span className="ml-1 text-xs font-medium text-red-700">overdue</span> : null}
                  </td>
                  <td className="py-1.5">{cell((r.assignees || []).join(", "))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </SheetContent>
    </Sheet>
  );
}
