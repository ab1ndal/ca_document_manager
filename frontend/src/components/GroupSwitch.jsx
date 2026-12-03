import React, { useId, useRef } from "react";
import { DEFAULT_GROUP, GROUPS, groupCountText, isGroup, nextGroupKey } from "@/lib/viewGroups";

/**
 * Which part of the view's RFIs is shown: With NYA now / Open, with others / Closed / All.
 * A segmented radio group (one tab stop, arrows move and select); each choice carries its
 * count of RFIs NYA took part in. `counts` = the response's `groupCounts`.
 */
export default function GroupSwitch({ value, counts, onChange, disabled = false }) {
  const labelId = useId();
  const refs = useRef({});
  const current = isGroup(value) ? value : DEFAULT_GROUP;

  const onKeyDown = (e) => {
    const next = nextGroupKey(current, e.key);
    if (!next) return;
    e.preventDefault();
    refs.current[next]?.focus();
    if (next !== current) onChange?.(next);
  };

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
      <span id={labelId} className="text-xs font-semibold text-slate-600">
        Show
      </span>
      <div
        role="radiogroup"
        aria-labelledby={labelId}
        onKeyDown={onKeyDown}
        className="inline-flex flex-wrap gap-1 rounded-xl border border-slate-200 bg-slate-100/70 p-1"
      >
        {GROUPS.map(({ key, label }) => {
          const on = key === current;
          return (
            <button
              key={key}
              ref={(el) => {
                refs.current[key] = el;
              }}
              type="button"
              role="radio"
              aria-checked={on}
              tabIndex={on ? 0 : -1}
              disabled={disabled}
              onClick={() => (on ? null : onChange?.(key))}
              className={`flex min-w-[9rem] flex-col items-start rounded-lg px-3 py-1.5 text-left transition-colors duration-150 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600 disabled:cursor-not-allowed disabled:opacity-60 motion-reduce:transition-none ${
                on
                  ? "bg-white text-slate-900 shadow-[0_1px_2px_rgba(15,23,42,0.08),0_1px_6px_-2px_rgba(15,23,42,0.08)]"
                  : "text-slate-600 hover:bg-white/60 hover:text-slate-900"
              }`}
            >
              <span className="text-sm font-semibold leading-5">{label}</span>
              <span className={`text-xs leading-4 tabular-nums ${on ? "text-slate-600" : "text-slate-500"}`}>
                {groupCountText(counts?.[key])}
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
