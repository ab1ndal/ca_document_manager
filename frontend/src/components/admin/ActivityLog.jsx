import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { isAbortError } from "@/lib/api";
import {
  describeAdminError, downloadAuditCsv, fetchAudit, fetchAuditCount, fetchAuditFacets, formatCount,
  hasFilters, ptText,
} from "@/lib/admin";
import { ErrorLine, Loading } from "./parts";

const COUNT_DEBOUNCE_MS = 300;
const EMPTY = { project: "", actions: [], by: "", from: "", to: "" };
const GROUP_ORDER = [
  "Decisions", "Views and rules", "Fields", "Members and access", "Connection and sync",
  "Exports and downloads", "Other",
];
const personLabel = (v) => (v === "system" ? "System" : v);
const inputClass =
  "h-9 w-full rounded-md border border-nya-rule bg-white px-2 text-sm text-slate-900 focus-visible:outline-2 focus-visible:-outline-offset-1 focus-visible:outline-nya-ink";

function Field({ label, htmlFor, children }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <label htmlFor={htmlFor} className="text-xs font-medium text-slate-600">{label}</label>
      {children}
    </div>
  );
}

/**
 * Activity log tab: the audit log across projects with filters kept in the URL, a debounced
 * count, keyset "Load more" and the CSV export (refused over the cap, worded).
 */
export default function ActivityLog({ api, filters: initial, onFiltersChange, toast }) {
  const [filters, setFilters] = useState({ ...EMPTY, ...initial });
  const [facets, setFacets] = useState({ state: "loading", data: null });
  const [facetAttempt, setFacetAttempt] = useState(0);
  const [list, setList] = useState({ entries: [], next: null, state: "loading", error: null });
  const [listAttempt, setListAttempt] = useState(0);
  const [count, setCount] = useState(null);
  const [exporting, setExporting] = useState(false);
  const moreCtrl = useRef(null);
  const [personText, setPersonText] = useState(personLabel(initial?.by || ""));

  // a new request resets during render (not in the effect): the same states, no extra pass
  const [facetsFor, setFacetsFor] = useState([api, facetAttempt]);
  if (facetsFor[0] !== api || facetsFor[1] !== facetAttempt) {
    setFacetsFor([api, facetAttempt]);
    setFacets((f) => ({ ...f, state: "loading" }));
  }
  useEffect(() => {
    const ctrl = new AbortController();
    fetchAuditFacets(api, { signal: ctrl.signal })
      .then((data) => setFacets({ state: "ready", data }))
      .catch((e) => { if (!isAbortError(e)) setFacets({ state: "error", data: null, error: e }); });
    return () => ctrl.abort();
  }, [api, facetAttempt]);

  const update = useCallback((patch) => {
    const next = { ...filters, ...patch };
    setFilters(next);
    onFiltersChange?.(next);
  }, [filters, onFiltersChange]);

  // first page: on every filter change, the older request aborted
  const [listFor, setListFor] = useState([api, filters, listAttempt]);
  if (listFor[0] !== api || listFor[1] !== filters || listFor[2] !== listAttempt) {
    setListFor([api, filters, listAttempt]);
    setList({ entries: [], next: null, state: "loading", error: null });
  }
  useEffect(() => {
    const ctrl = new AbortController();
    moreCtrl.current?.abort();
    fetchAudit(api, filters, null, { signal: ctrl.signal })
      .then((d) => setList({ entries: d?.entries || [], next: d?.next || null, state: "ready", error: null }))
      .catch((e) => { if (!isAbortError(e)) setList({ entries: [], next: null, state: "error", error: e }); });
    return () => ctrl.abort();
  }, [api, filters, listAttempt]);

  // the result line, debounced
  const [countFor, setCountFor] = useState([api, filters]);
  if (countFor[0] !== api || countFor[1] !== filters) {
    setCountFor([api, filters]);
    setCount(null);
  }
  useEffect(() => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => {
      fetchAuditCount(api, filters, { signal: ctrl.signal })
        .then((d) => setCount(d))
        .catch((e) => { if (!isAbortError(e)) setCount({ error: e }); });
    }, COUNT_DEBOUNCE_MS);
    return () => { clearTimeout(timer); ctrl.abort(); };
  }, [api, filters]);

  const loadMore = () => {
    if (!list.next) return;
    const ctrl = new AbortController();
    moreCtrl.current = ctrl;
    setList((l) => ({ ...l, state: "more" }));
    fetchAudit(api, filters, list.next, { signal: ctrl.signal })
      .then((d) => setList((l) => {
        const seen = new Set(l.entries.map((e) => `${e.at}|${e.action}|${e.by}|${e.summary}`));
        const added = (d?.entries || []).filter((e) => !seen.has(`${e.at}|${e.action}|${e.by}|${e.summary}`));
        return { entries: [...l.entries, ...added], next: d?.next || null, state: "ready", error: null };
      }))
      .catch((e) => {
        if (!isAbortError(e)) {
          setList((l) => ({ ...l, state: "ready" }));
          toast(describeAdminError(e, "more entries"), "error");
        }
      });
  };

  const onExport = async () => {
    setExporting(true);
    try {
      const name = await downloadAuditCsv(api, filters);
      toast(`Exported ${name}.`, "success");
    } catch (e) {
      toast(describeAdminError(e, "the export"), "error");
    } finally {
      setExporting(false);
    }
  };

  const groups = useMemo(() => {
    const out = new Map(GROUP_ORDER.map((g) => [g, []]));
    for (const a of facets.data?.actions || []) {
      if (!out.has(a.group)) out.set(a.group, []);
      out.get(a.group).push(a);
    }
    return [...out].filter(([, items]) => items.length);
  }, [facets.data]);
  const people = useMemo(() => facets.data?.by || [], [facets.data]);

  const actionValue = (() => {
    const chosen = filters.actions;
    if (chosen.length === 1) return `a:${chosen[0]}`;
    if (chosen.length < 2) return "";
    const g = groups.find(([, items]) => items.length === chosen.length && items.every((i) => chosen.includes(i.action)));
    return g ? `g:${g[0]}` : "__multi";
  })();

  const onAction = (value) => {
    if (!value) return update({ actions: [] });
    if (value.startsWith("g:")) {
      const g = groups.find(([name]) => name === value.slice(2));
      return update({ actions: g ? g[1].map((i) => i.action) : [] });
    }
    return update({ actions: [value.slice(2)] });
  };

  const onPerson = (text) => {
    setPersonText(text);
    const t = text.trim();
    if (!t) return update({ by: "" });
    const hit = people.find((p) => personLabel(p) === t || p === t);
    if (hit) update({ by: hit });
  };

  const over = count && !count.error && count.overCap;
  const resultLine = count == null ? "Counting…"
    : count.error ? "Couldn't count the entries."
      : over ? `More than ${formatCount(count.cap)} entries match`
        : `${formatCount(count.count)} ${count.count === 1 ? "entry matches" : "entries match"}`;

  return (
    <div className="flex flex-col gap-4">
      {facets.state === "error" ? (
        <ErrorLine message={describeAdminError(facets.error, "the filter choices")} onRetry={() => setFacetAttempt((n) => n + 1)} />
      ) : null}
      <form className="grid grid-cols-1 gap-3 border border-nya-rule bg-white p-4 sm:grid-cols-2 lg:grid-cols-5" onSubmit={(e) => e.preventDefault()} aria-label="Filter the activity log">
        <Field label="Project" htmlFor="audit-project">
          <select id="audit-project" className={inputClass} value={filters.project} onChange={(e) => update({ project: e.target.value })}>
            <option value="">All projects</option>
            <option value="firm">Firm-wide (no project)</option>
            {(facets.data?.projects || []).map((p) => (
              <option key={p.id} value={p.id}>{p.name || "Untitled project"}</option>
            ))}
          </select>
        </Field>
        <Field label="Action" htmlFor="audit-action">
          <select id="audit-action" className={inputClass} value={actionValue} onChange={(e) => onAction(e.target.value)}>
            <option value="">All actions</option>
            {actionValue === "__multi" ? <option value="__multi" disabled>Several actions</option> : null}
            {groups.map(([group, items]) => (
              <optgroup key={group} label={group}>
                <option value={`g:${group}`}>{`All: ${group.toLowerCase()}`}</option>
                {items.map((i) => <option key={i.action} value={`a:${i.action}`}>{i.label}</option>)}
              </optgroup>
            ))}
          </select>
        </Field>
        <Field label="Person" htmlFor="audit-person">
          <input
            id="audit-person"
            className={inputClass}
            list="audit-people"
            value={personText}
            placeholder="Anyone"
            autoComplete="off"
            onChange={(e) => onPerson(e.target.value)}
          />
          <datalist id="audit-people">
            {people.map((p) => <option key={p} value={personLabel(p)} />)}
          </datalist>
        </Field>
        <Field label="From (PT)" htmlFor="audit-from">
          <input id="audit-from" type="date" className={inputClass} value={filters.from} max={filters.to || undefined} onChange={(e) => update({ from: e.target.value })} />
        </Field>
        <Field label="To (PT)" htmlFor="audit-to">
          <input id="audit-to" type="date" className={inputClass} value={filters.to} min={filters.from || undefined} onChange={(e) => update({ to: e.target.value })} />
        </Field>
      </form>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-800" role="status" aria-live="polite">
          {resultLine}
          {hasFilters(filters) ? (
            <Button variant="link" size="sm" className="ml-2 h-auto p-0 text-sky-800" onClick={() => { setPersonText(""); update(EMPTY); }}>
              Clear filters
            </Button>
          ) : null}
        </p>
        <div className="flex flex-col items-end gap-1">
          <Button variant="outline" size="sm" onClick={onExport} disabled={exporting || !!over || count == null || !!count?.error}>
            <Download aria-hidden="true" />
            {exporting ? "Exporting…" : "Export CSV"}
          </Button>
          {over ? (
            <p className="text-xs text-amber-900">{`More than ${formatCount(count.cap)} entries match; narrow the dates or filters (limit ${formatCount(count.cap)}).`}</p>
          ) : null}
        </div>
      </div>

      {list.state === "error" ? (
        <ErrorLine message={describeAdminError(list.error, "the activity log")} onRetry={() => setListAttempt((n) => n + 1)} />
      ) : list.state === "loading" ? (
        <Loading label="Loading the activity log…" />
      ) : list.entries.length === 0 ? (
        <p className="border border-nya-rule bg-white px-6 py-8 text-sm text-slate-600">
          {hasFilters(filters) ? "No entries match these filters." : "Nothing has been logged yet."}
        </p>
      ) : (
        <div className="border border-nya-rule bg-white">
          <div aria-hidden="true" className="hidden grid-cols-[11rem_12rem_10rem_11rem_1fr] gap-3 bg-slate-50 px-4 py-2 text-xs font-medium text-slate-600 md:grid">
            <span>When</span><span>Who</span><span>Project</span><span>Action</span><span>Summary</span>
          </div>
          <ol aria-label="Activity log entries">
            {list.entries.map((e, i) => (
              <li key={`${e.at}-${i}`} className="grid grid-cols-1 gap-x-3 gap-y-0.5 border-t border-slate-100 px-4 py-2.5 text-sm md:grid-cols-[11rem_12rem_10rem_11rem_1fr]">
                <span className="text-xs tabular-nums text-slate-600 md:text-sm md:text-slate-700">
                  <span className="sr-only">When: </span>{ptText(e.at)}
                  <span className="md:hidden">{` · ${personLabel(e.by || "system")}`}</span>
                </span>
                <span className="hidden truncate text-slate-700 md:block" title={e.by || undefined}>
                  <span className="sr-only">Who: </span>{personLabel(e.by || "system")}
                </span>
                <span className="hidden truncate text-slate-700 md:block">
                  <span className="sr-only">Project: </span>{e.project ? e.project.name : "Firm-wide"}
                </span>
                <span className="font-medium text-slate-900">
                  <span className="sr-only">Action: </span>{e.label}
                  <span className="font-normal text-slate-600 md:hidden">{` · ${e.project ? e.project.name : "Firm-wide"}`}</span>
                </span>
                <span className="min-w-0 text-pretty text-slate-700"><span className="sr-only">Summary: </span>{e.summary}</span>
              </li>
            ))}
          </ol>
          <div className="border-t border-slate-100 px-4 py-3 text-center">
            {list.next ? (
              <Button variant="outline" size="sm" onClick={loadMore} disabled={list.state === "more"}>
                {list.state === "more" ? "Loading…" : "Load more"}
              </Button>
            ) : (
              <p className="text-xs text-slate-500">End of the log</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
