import React, { useId, useRef } from "react";
import { DEFAULT_GROUP, GROUPS, count, groupCountText, isGroup, nextGroupKey } from "@/lib/viewGroups";
import { useItemKind } from "@/hooks/useItemKind";

/**
 * Which part of the view's RFIs is shown: With NYA now / Open, with others / Closed / All.
 * A segmented radio group (one tab stop, arrows move and select); each choice carries its
 * count of RFIs NYA took part in. `counts` = the response's `groupCounts`.
 */
export default function GroupSwitch({ value, counts, onChange, disabled = false }) {
  const ui = useItemKind();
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
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span id={labelId} className="text-xs font-semibold text-slate-600">
        Show
      </span>
      <div
        role="radiogroup"
        aria-labelledby={labelId}
        onKeyDown={onKeyDown}
        title={`Counts are ${ui.countMany} NYA took part in`}
        className="inline-flex flex-wrap gap-0.5 rounded-lg border border-slate-200 bg-slate-100/70 p-0.5"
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
              className={`flex items-baseline gap-1.5 rounded-md px-2.5 py-1 text-left transition-colors duration-150 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600 disabled:cursor-not-allowed disabled:opacity-60 motion-reduce:transition-none ${
                on
                  ? "bg-white text-slate-900 shadow-[0_1px_2px_rgba(15,23,42,0.08),0_1px_6px_-2px_rgba(15,23,42,0.08)]"
                  : "text-slate-600 hover:bg-white/60 hover:text-slate-900"
              }`}
            >
              <span className="whitespace-nowrap text-sm font-semibold leading-5">{label}</span>
              {/* the number shows; the words are read out (and on hover via the group's title) */}
              <span className="text-xs leading-4 tabular-nums text-slate-600" aria-hidden="true">
                {count(counts?.[key])}
              </span>
              <span className="sr-only">{groupCountText(counts?.[key], ui.kind)}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
