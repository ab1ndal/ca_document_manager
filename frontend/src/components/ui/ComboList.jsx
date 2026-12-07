import React, { useEffect, useId, useState } from "react";
import { Check, ChevronDown, Search } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * A text box with a listbox under it (ARIA 1.2 combobox, APG grouped listbox; no portal, so it
 * works inside dialogs and grid editors). Shared by the conditions ValuePicker and the people
 * pickers. The parent owns the text (`query` / `onQueryChange`) and the items; this owns the
 * open state and the highlighted option.
 *
 * `items`: [{key, group?, unavailable?}] in display order; consecutive items of one `group` are
 * one `role="group"` labelled by its heading. `isChosen(item)` drives `aria-selected` (chosen,
 * never the highlight) and the tick. `renderOption(item)` draws an option's content (the tick is
 * drawn here). `onPick(item)`: Enter or a click; a single picker closes after it, a `multiple`
 * one stays open. `onClose()` runs when the list closes (Escape keeps the text; Tab and blur
 * close too). `closedValue` (single pickers): the text shown while closed. `status`: a polite
 * line under the box (e.g. "8 NYA staff, 2 new in the NYA list"). `emptyContent`: the list's
 * content when nothing matches.
 * Keyboard: type to search, Up/Down to move (Down opens), Enter to pick, Escape to close.
 * `inline`: the listbox is always shown under the box, in the flow (a picker inside a grid
 * editor or a popover); Escape, Tab and blur are left to the parent. `onKeyDown(e)` runs first;
 * a handler that calls `e.preventDefault()` keeps the key from the list.
 */
export default function ComboList({
  label,
  items,
  query,
  onQueryChange,
  onPick,
  isChosen = () => false,
  renderOption,
  multiple = false,
  closedValue,
  onClose,
  placeholder,
  invalid = false,
  describedBy,
  disabled = false,
  emptyContent = "Nothing matches",
  status,
  search = false,
  className,
  inputClassName,
  focusKey,
  inputRef,
  autoFocus = false,
  inline = false,
  onKeyDown: onKeyDownFirst,
  listClassName,
}) {
  const listId = useId();
  const statusId = useId();
  const [openState, setOpen] = useState(false);
  const open = inline || openState;
  const [active, setActive] = useState(0);
  const index = Math.min(active, items.length - 1);
  const optionId = (i) => `${listId}-o${i}`;

  useEffect(() => {
    if (open && index >= 0) document.getElementById(optionId(index))?.scrollIntoView?.({ block: "nearest" });
  });

  const close = () => {
    setOpen(false);
    setActive(0);
    onClose?.();
  };

  const pick = (item) => {
    if (!item || item.unavailable) return;
    onPick(item);
    if (!multiple) close();
  };

  const onKeyDown = (e) => {
    onKeyDownFirst?.(e);
    if (e.defaultPrevented) return;
    if (inline && (e.key === "Escape" || e.key === "Tab")) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) {
        setOpen(true);
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((a) => Math.max(0, Math.min(items.length - 1, Math.min(a, items.length - 1) + step)));
    } else if (e.key === "Enter") {
      if (open && index >= 0) {
        e.preventDefault();
        pick(items[index]);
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
      if (open) close();
    }
  };

  // consecutive items of one group form one role="group"
  const groups = [];
  items.forEach((item, i) => {
    const last = groups[groups.length - 1];
    if (last && last.name === (item.group ?? null)) last.rows.push([item, i]);
    else groups.push({ name: item.group ?? null, rows: [[item, i]] });
  });

  const option = ([item, i]) => {
    const chosen = !!isChosen(item);
    return (
      <li
        key={item.key}
        id={optionId(i)}
        role="option"
        aria-selected={chosen}
        aria-disabled={item.unavailable || undefined}
        onMouseDown={(e) => e.preventDefault()}
        onMouseEnter={() => setActive(i)}
        onClick={() => pick(item)}
        className={cn(
          "flex cursor-pointer items-center gap-2 px-3 py-1.5 text-slate-800",
          i === index && "bg-sky-50 text-sky-950",
          item.unavailable && "cursor-default italic text-slate-500"
        )}
      >
        <Check aria-hidden="true" className={cn("h-3.5 w-3.5 shrink-0 text-sky-700", !chosen && "invisible")} />
        {renderOption(item)}
      </li>
    );
  };

  const describe = [describedBy, status ? statusId : null].filter(Boolean).join(" ") || undefined;

  return (
    <div className={cn("relative min-w-0", className)}>
      <div className="relative">
        {search ? (
          <Search aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
        ) : null}
        <input
          ref={inputRef}
          type="text"
          role="combobox"
          aria-label={label}
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={open && index >= 0 ? optionId(index) : undefined}
          aria-invalid={invalid || undefined}
          aria-describedby={describe}
          data-focus-key={focusKey}
          disabled={disabled}
          autoFocus={autoFocus}
          autoComplete="off"
          spellCheck={false}
          placeholder={placeholder}
          value={open || closedValue === undefined ? query : closedValue}
          onChange={(e) => {
            onQueryChange(e.target.value);
            setActive(0);
            setOpen(true);
          }}
          onClick={() => setOpen(true)}
          onBlur={() => !inline && open && close()}
          onKeyDown={onKeyDown}
          className={cn(
            "h-8 w-full rounded-md border border-slate-300 bg-white pr-7 text-sm text-slate-900 shadow-sm transition-colors",
            search ? "pl-7" : "pl-2.5",
            "placeholder:text-slate-500 hover:border-slate-400",
            "focus-visible:border-sky-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-600/30",
            "disabled:cursor-not-allowed disabled:opacity-60",
            invalid && "border-rose-400",
            inputClassName
          )}
        />
        {inline ? null : (
          <ChevronDown
            aria-hidden="true"
            className={cn(
              "pointer-events-none absolute right-2 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400 transition-transform duration-150 motion-reduce:transition-none",
              open && "rotate-180"
            )}
          />
        )}
      </div>
      {status ? (
        <p id={statusId} role="status" className="mt-1 text-xs text-slate-500">
          {status}
        </p>
      ) : null}
      <ul
        id={listId}
        role="listbox"
        aria-label={label}
        aria-multiselectable={multiple || undefined}
        hidden={!open}
        className={cn(
          inline
            ? "mt-1.5 max-h-60 overflow-y-auto overscroll-contain rounded-lg border border-slate-200 bg-white py-1 text-sm"
            : "absolute left-0 right-0 z-40 mt-1 max-h-64 min-w-[12rem] overflow-y-auto overscroll-contain rounded-lg border border-slate-200 bg-white py-1 text-sm shadow-[0_8px_24px_-6px_rgb(15_23_42/0.18)]",
          listClassName
        )}
      >
        {items.length === 0 ? (
          <li role="presentation" className="px-3 py-2 text-slate-500">
            {emptyContent}
          </li>
        ) : null}
        {groups.map((g, gi) =>
          g.name ? (
            <li key={`g${gi}`} role="presentation">
              <ul role="group" aria-labelledby={`${listId}-g${gi}`}>
                <li role="presentation" id={`${listId}-g${gi}`} className="px-3 pb-1 pt-2 text-xs font-medium text-slate-500">
                  {g.name}
                </li>
                {g.rows.map(option)}
              </ul>
            </li>
          ) : (
            g.rows.map(option)
          )
        )}
      </ul>
    </div>
  );
}
