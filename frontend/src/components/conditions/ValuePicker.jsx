import React, { useMemo, useState } from "react";
import ComboList from "@/components/ui/ComboList";
import { filterChoices } from "@/lib/conditions";

/**
 * Searchable picker by name (ARIA combobox + listbox, `ComboList`). `choices`: [{key, name,
 * group?, unavailable?, hint?}] from the conditions view-model (`hint`: a note under the name);
 * keys are list keys only, never shown. `selected`: chosen keys. `onPick(choice)` is called for
 * every pick; a single picker closes after it, a `multiple` one stays open so several values can
 * be ticked in a row. Keyboard: type to search, Up/Down to move, Enter to pick, Escape to close.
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
  const [query, setQuery] = useState("");
  const shown = useMemo(() => filterChoices(choices, query), [choices, query]);
  const chosen = useMemo(() => new Set(selected), [selected]);
  const current = multiple ? null : choices.find((c) => chosen.has(c.key)) ?? null;

  return (
    <ComboList
      label={label}
      items={shown}
      query={query}
      onQueryChange={setQuery}
      onPick={onPick}
      onClose={() => setQuery("")}
      isChosen={(c) => chosen.has(c.key)}
      multiple={multiple}
      search={multiple}
      closedValue={multiple ? undefined : current?.name ?? ""}
      placeholder={current ? current.name : placeholder}
      invalid={invalid}
      describedBy={describedBy}
      disabled={disabled}
      emptyContent={emptyText}
      className={className}
      inputClassName={current?.unavailable ? "italic text-slate-600" : undefined}
      focusKey={focusKey}
      renderOption={(choice) =>
        choice.hint ? (
          <span className="min-w-0">
            <span className="block truncate">{choice.name}</span>
            <span className="block text-xs text-slate-500">{choice.hint}</span>
          </span>
        ) : (
          <span className="min-w-0 truncate">{choice.name}</span>
        )
      }
    />
  );
}
