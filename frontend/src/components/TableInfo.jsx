import React from "react";
import { Info } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/**
 * The table's ⓘ: how the table works (`help`, the click model in the kind's words) and the row
 * colours (`legend`: legendFor(...) entries), behind one button so neither takes a row above the
 * table.
 */
export default function TableInfo({ help, legend = [] }) {
  return (
    <Popover>
      <PopoverTrigger
        aria-label="How this table works"
        title="How this table works"
        className="rounded-sm text-slate-500 hover:text-slate-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
      >
        <Info className="h-4 w-4" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 max-w-[90vw] p-3 text-xs leading-relaxed text-slate-700">
        {help ? <p>{help}</p> : null}
        {legend.length ? (
          <div className={help ? "mt-2 border-t border-slate-100 pt-2" : undefined}>
            <p className="font-semibold text-slate-700">Row colour</p>
            <ul className="mt-1 space-y-1">
              {legend.map((l) => (
                <li key={l.label} className="flex items-center gap-1.5">
                  <span className={`h-3 w-3 shrink-0 rounded-full border ${l.swatch}`} aria-hidden="true" />
                  {l.label}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </PopoverContent>
    </Popover>
  );
}
