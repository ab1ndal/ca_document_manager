import React, { useEffect, useRef, useState } from "react";
import ComboList from "@/components/ui/ComboList";
import { peopleCandidates } from "@/lib/api";
import { NEW_GROUP_NOTE, candidateItems, candidatesStatus, describeSetupError } from "@/lib/setup";

const DEBOUNCE_MS = 200;
const TIMEOUT_MS = 8000;

function Option({ c }) {
  return (
    <span className="flex min-w-0 flex-1 items-center gap-2.5">
      <span
        aria-hidden="true"
        className="inline-flex h-6 min-w-[2rem] shrink-0 items-center justify-center rounded-md bg-slate-100 px-1.5 text-[11px] font-semibold tracking-wide text-slate-700 tabular-nums"
      >
        {c.initials || "—"}
      </span>
      <span className="min-w-0">
        <span className="block truncate">{c.name || "Name not set"}</span>
        {c.jobTitle || c.onProject === "inactive" || c.unreviewed ? (
          <span className="block truncate text-xs text-slate-500">
            {[c.onProject === "inactive" ? "Inactive on this project · Make active again" : null, c.jobTitle, c.unreviewed ? NEW_GROUP_NOTE : null]
              .filter(Boolean)
              .join(" · ")}
          </span>
        ) : null}
      </span>
    </span>
  );
}

/**
 * Search the NYA list for staff to add (debounced 200 ms, `GET /people/candidates?q=`). Results
 * are grouped "NYA staff" and "New in the NYA list (not reviewed yet)"; someone inactive on this
 * project says "Make active again". `onPick(candidate)`; `selected` = the picked candidate (its
 * name shows while closed). A failed search says so with Retry; nothing is cached across opens.
 */
export default function StaffPicker({ api, selected, onPick, describedBy, invalid = false, autoFocus = false, notFound }) {
  const [query, setQuery] = useState("");
  const [state, setState] = useState({ items: [], kept: 0, fresh: 0, truncated: false, loading: true, error: null, asked: null });
  const [attempt, setAttempt] = useState(0);
  const seq = useRef(0);

  useEffect(() => {
    const mine = ++seq.current;
    const timer = setTimeout(() => {
      peopleCandidates(api, query.trim(), { timeoutMs: TIMEOUT_MS }).then(
        (res) => {
          if (mine !== seq.current) return;
          setState({
            items: candidateItems(res),
            kept: (res?.kept || []).length,
            fresh: (res?.new || []).length,
            truncated: !!res?.truncated,
            loading: false,
            error: null,
            asked: query.trim(),
          });
        },
        (e) => {
          if (mine === seq.current) setState((s) => ({ ...s, loading: false, error: e }));
        }
      );
    }, DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [api, query, attempt]);

  const status = state.error
    ? null
    : state.loading
      ? "Searching the NYA list…"
      : candidatesStatus(state.kept, state.fresh, state.truncated);

  return (
    <div className="flex flex-col gap-1.5">
      <ComboList
        label="Search the NYA list"
        items={state.error ? [] : state.items}
        query={query}
        onQueryChange={setQuery}
        onPick={onPick}
        isChosen={(c) => c.key === selected?.firmPersonId}
        closedValue={selected?.name ?? ""}
        placeholder="Name, initials or email"
        search
        autoFocus={autoFocus}
        describedBy={describedBy}
        invalid={invalid}
        status={status}
        emptyContent={
          state.error
            ? "The NYA list couldn't be searched."
            : state.loading
              ? "Searching the NYA list…"
              : state.asked
                ? `Nobody in the NYA list matches "${state.asked}".`
                : "The NYA list is empty."
        }
        renderOption={(c) => <Option c={c} />}
      />
      {state.error ? (
        <p role="alert" className="text-xs text-rose-700">
          {describeSetupError(state.error, "The NYA list couldn't be searched.")}{" "}
          <button
            type="button"
            className="font-medium underline underline-offset-2"
            onClick={() => {
              setState((s) => ({ ...s, loading: true, error: null }));
              setAttempt((n) => n + 1);
            }}
          >
            Try again
          </button>
        </p>
      ) : null}
      {!state.loading && !state.error && state.asked && !state.items.length && notFound ? notFound : null}
    </div>
  );
}
