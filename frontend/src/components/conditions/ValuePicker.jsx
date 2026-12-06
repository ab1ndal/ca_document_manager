import React, { useEffect, useId, useMemo, useState } from "react";
import { Check, ChevronDown, Search } from "lucide-react";
import { filterChoices } from "@/lib/conditions";
import { cn } from "@/lib/utils";

/**
 * Searchable picker by name (ARIA combobox + listbox). `choices`: [{key, name, group?,
 * unavailable?, hint?}] from the conditions view-model (`hint`: a note under the name); keys are list keys only, never shown.
 * `selected`: chosen keys. `onPick(choice)` is called for every pick; a single picker closes
 * after it, a `multiple` one stays open so several values can be ticked in a row.
 * Keyboard: type to search, Up/Down to move, Enter to pick, Escape to close.
 */
export default function ValuePicker({
  label,
  choices,
  selected = [],
  onPick,
  multiple = false,
  placeholder,
  invalid = false,
  describedBy,
  disabled = false,
  emptyText = "Nothing matches",
  className,
  focusKey,
}) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const shown = useMemo(() => filterChoices(choices, query), [choices, query]);
  const chosen = useMemo(() => new Set(selected), [selected]);
  const current = multiple ? null : choices.find((c) => chosen.has(c.key)) ?? null;
  const index = Math.min(active, shown.length - 1);
  const optionId = (i) => `${listId}-o${i}`;

  useEffect(() => {
    if (open && index >= 0) document.getElementById(optionId(index))?.scrollIntoView?.({ block: "nearest" });
  });

  const close = () => {
    setOpen(false);
    setQuery("");
    setActive(0);
  };

  const pick = (choice) => {
    if (!choice || choice.unavailable) return;
    onPick(choice);
    if (!multiple) close();
  };

  const onKeyDown = (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((a) => Math.max(0, Math.min(shown.length - 1, Math.min(a, shown.length - 1) + step)));
    } else if (e.key === "Enter") {
      if (open && index >= 0) {
        e.preventDefault();
        pick(shown[index]);
      } else if (!open) {
        e.preventDefault();
        setOpen(true);
      }
    } else if (e.key === "Escape") {
      if (open) {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    } else if (e.key === "Tab") {
      close();
    }
  };

  return (
    <div className={cn("relative min-w-0", className)}>
      <div className="relative">
        {multiple ? (
          <Search aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
        ) : null}
        <input
          type="text"
          role="combobox"
          aria-label={label}
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && index >= 0 ? optionId(index) : undefined}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          data-focus-key={focusKey}
          disabled={disabled}
          autoComplete="off"
          spellCheck={false}
          placeholder={current ? current.name : placeholder}
          value={open || multiple ? query : current?.name ?? ""}
          onChange={(e) => {
            setQuery(e.target.value);
            setActive(0);
            setOpen(true);
          }}
          onClick={() => setOpen(true)}
          onBlur={close}
          onKeyDown={onKeyDown}
          className={cn(
            "h-8 w-full rounded-md border border-slate-300 bg-white pr-7 text-sm text-slate-900 shadow-sm transition-colors",
            multiple ? "pl-7" : "pl-2.5",
            "placeholder:text-slate-500 hover:border-slate-400",
            "focus-visible:border-sky-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-600/30",
            "disabled:cursor-not-allowed disabled:opacity-60",
            current?.unavailable && "italic text-slate-600",
            invalid && "border-rose-400"
          )}
        />
        <ChevronDown
          aria-hidden="true"
          className={cn(
            "pointer-events-none absolute right-2 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400 transition-transform duration-150 motion-reduce:transition-none",
            open && "rotate-180"
          )}
        />
      </div>
      <ul
        id={listId}
        role="listbox"
        aria-label={label}
        aria-multiselectable={multiple || undefined}
        hidden={!open}
        className="absolute left-0 right-0 z-40 mt-1 max-h-64 min-w-[12rem] overflow-y-auto overscroll-contain rounded-lg border border-slate-200 bg-white py-1 text-sm shadow-[0_8px_24px_-6px_rgb(15_23_42/0.18)]"
      >
        {shown.length === 0 ? (
          <li role="presentation" className="px-3 py-2 text-slate-500">
            {emptyText}
          </li>
        ) : null}
        {shown.map((choice, i) => {
          const heading = choice.group && choice.group !== shown[i - 1]?.group ? choice.group : null;
          const isChosen = chosen.has(choice.key);
          return (
            <React.Fragment key={choice.key}>
              {heading ? (
                <li role="presentation" className="px-3 pb-1 pt-2 text-xs font-medium text-slate-500">
                  {heading}
                </li>
              ) : null}
              <li
                id={optionId(i)}
                role="option"
                aria-selected={isChosen}
                aria-disabled={choice.unavailable || undefined}
                onMouseDown={(e) => e.preventDefault()}
                onMouseEnter={() => setActive(i)}
                onClick={() => pick(choice)}
                className={cn(
                  "flex cursor-pointer items-center gap-2 px-3 py-1.5 text-slate-800",
                  i === index && "bg-sky-50 text-sky-950",
                  choice.unavailable && "cursor-default italic text-slate-500"
                )}
              >
                <Check aria-hidden="true" className={cn("h-3.5 w-3.5 shrink-0 text-sky-700", !isChosen && "invisible")} />
                {choice.hint ? (
                  <span className="min-w-0">
                    <span className="block truncate">{choice.name}</span>
                    <span className="block text-xs text-slate-500">{choice.hint}</span>
                  </span>
                ) : (
                  <span className="min-w-0 truncate">{choice.name}</span>
                )}
              </li>
            </React.Fragment>
          );
        })}
      </ul>
    </div>
  );
}
