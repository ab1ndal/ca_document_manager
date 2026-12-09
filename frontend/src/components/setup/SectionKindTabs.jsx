import React from "react";
import { kindUi } from "@/lib/itemKinds";

/**
 * The small RFIs / Submittals switch inside one per-kind setup section (Fields, NYA columns, Log
 * formats, Views, Highlight rules). Only the project's turned-on kinds; one kind on = nothing.
 * A switch of this section only: the page and the CA log keep their own kind.
 */
export default function SectionKindTabs({ kinds, value, onChange, label = "Document type" }) {
  if (!Array.isArray(kinds) || kinds.length < 2) return null;
  return (
    <div role="group" aria-label={label} className="inline-flex gap-0.5 rounded-lg border border-slate-200 bg-slate-100/70 p-0.5">
      {kinds.map((kind) => {
        const on = kind === value;
        return (
          <button
            key={kind}
            type="button"
            aria-pressed={on}
            onClick={() => {
              if (!on) onChange(kind);
            }}
            className={`flex h-7 items-center rounded-md px-3 text-sm font-semibold transition-colors duration-150 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600 motion-reduce:transition-none ${
              on
                ? "bg-white text-slate-900 shadow-[0_1px_2px_rgba(15,23,42,0.08),0_1px_6px_-2px_rgba(15,23,42,0.08)]"
                : "text-slate-600 hover:bg-white/60 hover:text-slate-900"
            }`}
          >
            {kindUi(kind).nounPlural}
          </button>
        );
      })}
    </div>
  );
}
