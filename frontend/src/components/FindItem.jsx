import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Loader2, Search } from "lucide-react";
import { Input } from "@/components/ui/input";
import { directPick, findErrorText, findPath, findQuery, foundItems, noMatchText, resultStatus, stepActive } from "@/lib/findItem";
import { useItemKind } from "@/hooks/useItemKind";
import { kindUi } from "@/lib/itemKinds";
import { isProjectGoneError } from "@/lib/projects";

const FIND_TIMEOUT_MS = 8000;

// the box's words that need an article ("an RFI", "a submittal")
const BOX_WORDS = {
  rfi: { label: "Find an RFI by number", title: "Type an RFI number and press Enter — open or closed" },
  submittal: { label: "Find a submittal by number", title: "Type a submittal number and press Enter — open or closed" },
};

/**
 * The matches under the box (static, props only): a listbox of items of `kind` (number, title,
 * status; never the id) or a one-line message. `idFor(i)` = the option's element id, for the
 * input's aria-activedescendant.
 */
export function FindItemResults({ listId, query, results, active, message, idFor, onPick, onHover, kind }) {
  const ui = kindUi(kind);
  if (message) {
    return <p className="px-3 py-2 text-sm text-slate-600">{message}</p>;
  }
  if (!results?.length) return null;
  const prefix = results[0].match === "prefix";
  return (
    <>
      <p className="px-3 pb-1 pt-1.5 text-xs text-slate-500">
        {prefix ? `Numbers starting with “${query}”` : `${ui.nounPlural} numbered “${query}”`}
      </p>
      <ul id={listId} role="listbox" aria-label={`Matching ${ui.nounPlural}`} className="max-h-72 overflow-y-auto">
        {results.map((r, i) => (
          <li
            key={r.id}
            id={idFor(i)}
            role="option"
            aria-selected={i === active}
            // keep focus in the box: the input owns the keyboard (combobox pattern)
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => onPick(r)}
            onMouseEnter={() => onHover?.(i)}
            className={`grid cursor-pointer grid-cols-[4.5rem_1fr] items-baseline gap-x-3 rounded-lg px-3 py-2 text-sm ${
              i === active ? "bg-sky-50 text-slate-900" : "text-slate-700"
            }`}
          >
            <span className="font-semibold tabular-nums text-slate-900">{r.revisionLabel || r.number || ui.noNumber}</span>
            <span className="min-w-0">
              <span className="block truncate">{r.title || `Untitled ${ui.countOne}`}</span>
              <span className="block text-xs text-slate-500">{resultStatus(r)}</span>
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}

/**
 * Header box: type an item number, Enter. One match opens it (`onOpen(result)`); several show a
 * list (arrows + Enter, or click); none says so. Any stored item of the project's `kind` (the
 * page's, from `useItemKind()`, unless given), open or closed. `initialNumber` (the `?rfi=` /
 * `?submittal=` deep link) is searched on mount; when that search has an answer,
 * `onInitialDone(opened)` (the page then stops passing it, so a remount does not search again).
 * A reply saying the project is gone (404/403) calls `onProjectGone()`.
 */
export default function FindItem({ api, onOpen, initialNumber = "", onInitialDone, onProjectGone, kind: kindProp }) {
  const pageUi = useItemKind();
  const ui = kindProp ? kindUi(kindProp) : pageUi;
  const kind = ui.kind;
  const words = BOX_WORDS[kind];
  const [text, setText] = useState(initialNumber);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState([]);
  const [message, setMessage] = useState("");
  const [active, setActive] = useState(-1);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const reqRef = useRef(0);
  const boxRef = useRef(null);
  // the page's callbacks, read at call time (a new function never restarts a search)
  const callbacks = useRef({});
  useEffect(() => {
    callbacks.current = { onOpen, onInitialDone, onProjectGone };
  });
  const baseId = useId();
  const inputId = `${baseId}-input`;
  const listId = `${baseId}-list`;
  const optionId = (i) => `${baseId}-opt-${i}`;

  const close = useCallback(() => {
    setOpen(false);
    setActive(-1);
  }, []);

  const pick = useCallback(
    (r) => {
      close();
      callbacks.current.onOpen?.(r);
    },
    [close]
  );

  /** Resolves to whether an item was opened; null when a newer search or unmount replaced it. */
  const search = useCallback(
    (value) => {
      const q = String(value ?? "").trim();
      if (!q) return Promise.resolve(false);
      // a submittal typed with its revision ("03 30 00-12 rev 2"): search the number, then open
      // that revision's row (the page switches to it once the detail names its rows)
      // (an RFI's "4487.1 round 2" / "4487.1 (reopened)": its review round, opened the same way)
      const { number, revision, round = null } = findQuery(q, kind);
      const req = ++reqRef.current;
      setLoading(true);
      return api.get(findPath(number || q, kind), { timeoutMs: FIND_TIMEOUT_MS }).then(
        (res) => {
          if (req !== reqRef.current) return null;
          setLoading(false);
          const found = foundItems(res).map((r) => {
            if (revision !== null) return { ...r, wantRevision: revision };
            return round !== null ? { ...r, wantRound: round } : r;
          });
          const one = directPick(found);
          setQuery(q);
          if (one) {
            setResults([]);
            setMessage("");
            pick(one);
            return true;
          }
          setResults(found);
          setMessage(found.length ? "" : noMatchText(q, kind));
          setActive(found.length ? 0 : -1);
          setOpen(true);
          return false;
        },
        (err) => {
          if (req !== reqRef.current) return null;
          setLoading(false);
          if (isProjectGoneError(err)) {
            callbacks.current.onProjectGone?.();
            return false;
          }
          setQuery(q);
          setResults([]);
          setMessage(findErrorText(err, kind));
          setActive(-1);
          setOpen(true);
          return false;
        }
      );
    },
    [api, pick, kind]
  );

  // the deep link: on mount, until it has an answer
  const initialRef = useRef(initialNumber);
  useEffect(() => {
    if (initialRef.current) {
      search(initialRef.current).then((opened) => {
        if (opened !== null) callbacks.current.onInitialDone?.(opened);
      });
    }
    return () => {
      reqRef.current += 1; // drop a reply that lands after unmount
    };
  }, [search]);

  // a click elsewhere closes the list (also when it opened from the link, without focus)
  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => {
      if (!boxRef.current?.contains(e.target)) close();
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open, close]);

  const onKeyDown = (e) => {
    const listed = open && results.length > 0;
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && listed) {
      e.preventDefault();
      setActive((i) => stepActive(i, e.key === "ArrowDown" ? 1 : -1, results.length));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (listed && active >= 0) pick(results[active]);
      else search(text);
    } else if (e.key === "Escape" && open) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  };

  const listed = open && results.length > 0;
  const live = loading
    ? "Searching…"
    : !open
      ? ""
      : message || `${results.length} matching ${ui.countMany}. Use the arrow keys, then Enter to open one.`;

  return (
    <div
      ref={boxRef}
      role="search"
      className="relative"
      onBlur={(e) => {
        if (!boxRef.current?.contains(e.relatedTarget)) close();
      }}
    >
      <label htmlFor={inputId} className="sr-only">
        {words.label}
      </label>
      <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
      <Input
        id={inputId}
        type="text"
        role="combobox"
        aria-expanded={listed}
        aria-controls={listed ? listId : undefined}
        aria-activedescendant={listed && active >= 0 ? optionId(active) : undefined}
        aria-autocomplete="list"
        autoComplete="off"
        spellCheck={false}
        maxLength={40}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          reqRef.current += 1; // a reply for the old text no longer applies
          setLoading(false);
          close();
        }}
        onKeyDown={onKeyDown}
        placeholder={`${ui.findLabel} #`}
        title={words.title}
        className="h-9 w-40 border-slate-200 bg-white pl-8 pr-8 tabular-nums shadow-sm placeholder:text-slate-500 focus-visible:ring-2 focus-visible:ring-sky-600"
      />
      {loading ? (
        <Loader2 className="absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 animate-spin text-slate-400 motion-reduce:animate-none" aria-hidden="true" />
      ) : null}
      <span className="sr-only" role="status" aria-live="polite">
        {live}
      </span>
      {open ? (
        <div className="absolute right-0 top-full z-40 mt-1.5 w-[24rem] max-w-[calc(100vw-2rem)] rounded-xl border border-slate-200 bg-white p-1 shadow-[0_12px_32px_-12px_rgba(15,23,42,0.25)]">
          <FindItemResults
            kind={kind}
            listId={listId}
            query={query}
            results={results}
            active={active}
            message={message}
            idFor={optionId}
            onPick={pick}
            onHover={setActive}
          />
        </div>
      ) : null}
    </div>
  );
}
