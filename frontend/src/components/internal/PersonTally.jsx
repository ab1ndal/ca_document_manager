import React, { useEffect, useMemo, useRef, useState } from "react";
import { Info, RotateCw, X } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { columnTally } from "@/lib/api";
import {
  ANSWERED_WORDS, COUNT_STATUS_PROMPT, TALLY_FAILED, TALLY_INFO, TALLY_PREPARING, TEAM_FOOTNOTE,
  chipCount, chipName, chipShort, filterIds, filterPillText, personChips, sharedRfis, readPicks, resolvePicks, shownText,
  statusMarker, statusParts, tallyColumns, writePicks,
} from "@/lib/personTally";

const TIMEOUT_MS = 15000;
const PREPARING_RETRY_MS = 2000;
const PREPARING_TRIES = 6;
const NONE = "none";

const chipBase =
  "inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs tabular-nums transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600";
const chipTone = (pressed, muted) =>
  pressed
    ? "border-sky-700 bg-sky-700 text-white"
    : muted
      ? "border-dashed border-slate-300 bg-white text-slate-600 hover:bg-slate-50"
      : "border-slate-200 bg-white text-slate-800 hover:border-slate-300 hover:bg-slate-50";

function ColumnPick({ label, value, columns, onChange, allowNone = false, placeholder }) {
  return (
    <Select value={value || (allowNone ? NONE : "")} onValueChange={(v) => onChange(v === NONE ? NONE : v)}>
      <SelectTrigger aria-label={label} className="h-7 w-auto min-w-[8rem] gap-1 px-2 text-xs">
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>
        {allowNone ? <SelectItem value={NONE}>Don't count a status</SelectItem> : null}
        {columns.map((c) => (
          <SelectItem key={c.id} value={c.id}>
            {c.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/** One person chip: the awaiting count filters to those RFIs, "N overdue" to the overdue ones. */
function PersonChip({ entry, filter, onFilter, noun }) {
  const short = chipShort(entry);
  const marker = statusMarker(entry.status);
  const full = [entry.label, marker].filter(Boolean).join(" ");
  const mine = filter?.key === entry.key;
  const muted = !!marker || entry.key === "unknown";
  const pick = (overdue) =>
    onFilter(
      mine && filter.overdue === overdue
        ? null
        : { key: entry.key, overdue, short: overdue ? `${short} overdue` : short, label: full, ids: overdue ? entry.overdueIds : entry.rfiIds }
    );
  return (
    <span className="group relative inline-flex items-center gap-0.5">
      <button
        type="button"
        aria-pressed={mine && !filter.overdue}
        aria-label={chipName(entry, noun)}
        disabled={!entry.awaiting}
        onClick={() => pick(false)}
        className={`${chipBase} ${chipTone(mine && !filter.overdue, muted)} disabled:cursor-default disabled:opacity-60`}
      >
        <span className="font-semibold">{short}</span>
        <span>{entry.awaiting}</span>
      </button>
      {entry.overdue ? (
        <button
          type="button"
          aria-pressed={mine && filter.overdue}
          aria-label={`${full}: ${entry.overdue} overdue. Show these ${noun}`}
          onClick={() => pick(true)}
          className={`${chipBase} ${mine && filter.overdue ? "border-red-800 bg-red-800 text-white" : "border-red-200 bg-red-50 text-red-800 hover:bg-red-100"}`}
        >
          {entry.overdue} overdue
        </button>
      ) : null}
      <span
        aria-hidden="true"
        className="pointer-events-none absolute bottom-full left-0 z-20 mb-1 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-xs text-white opacity-0 shadow-md transition-opacity group-focus-within:opacity-100 group-hover:opacity-100"
      >
        {full}: {chipCount(entry)}
        {entry.lead ? ` · leads ${entry.lead}` : ""}
      </span>
    </span>
  );
}

/**
 * The "Engr" tally strip above the table (the Excel log's header tally): per person of a Person
 * column how many "With NYA now" RFIs await NYA (and how many are overdue), Unassigned, the
 * answered ones apart, and per option of one Choice column. A count filters the table to its RFIs
 * (`onFilter({key, short, label, ids})`; the pill clears it). Column picks are remembered per view.
 */
export default function PersonTally({ api, projectId, viewId, columns, refreshKey, filter, onFilter, noun = "RFIs" }) {
  const cols = useMemo(() => tallyColumns(columns, viewId), [columns, viewId]);
  const [picks, setPicks] = useState(() => readPicks(projectId, viewId));
  useEffect(() => setPicks(readPicks(projectId, viewId)), [projectId, viewId]);
  const chosen = resolvePicks(cols, picks);
  const [data, setData] = useState(null);
  const [state, setState] = useState("idle"); // idle | loading | preparing | ready | error
  const [attempt, setAttempt] = useState(0);
  const tries = useRef(0);

  const wanted = !!(chosen.person || chosen.status);
  useEffect(() => {
    if (!wanted || !api || !viewId) {
      setData(null);
      setState("idle");
      return undefined;
    }
    let on = true;
    let timer = null;
    setState((s) => (s === "ready" ? s : "loading"));
    columnTally(api, viewId, chosen, { timeoutMs: TIMEOUT_MS }).then(
      (got) => {
        if (!on) return;
        if (got?.preparing) {
          setState("preparing");
          if (tries.current < PREPARING_TRIES) {
            tries.current += 1;
            timer = setTimeout(() => on && setAttempt((n) => n + 1), PREPARING_RETRY_MS);
          } else setState("error");
          return;
        }
        tries.current = 0;
        setData(got);
        setState("ready");
      },
      () => on && setState("error")
    );
    return () => {
      on = false;
      if (timer) clearTimeout(timer);
    };
    // chosen.* are the inputs; the object itself changes every render
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, viewId, chosen.person, chosen.status, refreshKey, attempt, wanted]);

  // new counts: the filter follows its entry's RFIs, and is dropped when the entry is gone
  useEffect(() => {
    if (!filter || !data) return;
    const ids = filterIds(data, filter);
    if (ids == null) onFilter(null);
    else if (ids.join() !== filter.ids.join()) onFilter({ ...filter, ids });
  }, [data, filter, onFilter]);

  if (!cols.person.length && !cols.status.length) return null;

  const choose = (part, value) => {
    const next = { ...picks, [part]: value };
    writePicks(projectId, viewId, next);
    setPicks(next);
    onFilter(null);
  };

  const person = data?.person;
  const chips = personChips(person);
  const answered = person?.answeredWaiting;
  const parts = statusParts(data?.status);
  const statusName = data?.status?.column?.name;

  return (
    <section aria-label="Counts by engineer and status" className="mx-4 mb-2 flex flex-col gap-1.5 text-xs text-slate-700">
      {cols.person.length ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          {cols.person.length > 1 ? (
            <ColumnPick label="Person column to count" value={chosen.person} columns={cols.person} onChange={(v) => choose("person", v)} />
          ) : (
            <span className="font-medium text-slate-600">{person?.column?.name || cols.person[0].name}</span>
          )}
          {chips.map((entry) => (
            <PersonChip key={entry.key} entry={entry} filter={filter} onFilter={onFilter} noun={noun} />
          ))}
          {answered?.count ? (
            <button
              type="button"
              aria-pressed={filter?.key === "answered"}
              onClick={() =>
                onFilter(filter?.key === "answered" ? null : { key: "answered", short: "answered, waiting on others", label: "Answered, waiting on others", ids: answered.rfiIds })
              }
              className="rounded-sm px-1 text-slate-600 underline-offset-2 hover:text-slate-900 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600 aria-pressed:font-medium aria-pressed:text-sky-800"
            >
              {ANSWERED_WORDS(answered.count)}
            </button>
          ) : null}
          {state === "ready" && !chips.length ? <span className="text-slate-500">Nothing awaiting NYA in this view.</span> : null}
          <Popover>
            <PopoverTrigger className="rounded-sm text-slate-500 hover:text-slate-800 focus-visible:outline-2 focus-visible:outline-sky-600" aria-label="How these counts work">
              <Info className="h-3.5 w-3.5" aria-hidden="true" />
            </PopoverTrigger>
            <PopoverContent align="start" className="max-w-sm p-3 text-xs leading-relaxed text-slate-700">
              <p>{TALLY_INFO}</p>
              <p className="mt-1.5">{TEAM_FOOTNOTE}</p>
            </PopoverContent>
          </Popover>
          {sharedRfis(chips) ? <span className="text-slate-500">{TEAM_FOOTNOTE}</span> : null}
        </div>
      ) : null}
      {cols.status.length ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {cols.status.length > 1 || !chosen.status ? (
            <ColumnPick label="Status column to count" value={chosen.status} columns={cols.status} onChange={(v) => choose("status", v)} allowNone placeholder={COUNT_STATUS_PROMPT} />
          ) : (
            <span className="font-medium text-slate-600">{statusName || cols.status[0].name}:</span>
          )}
          {parts.map((p, i) => {
            const key = `s:${p.label}`;
            const mine = filter?.key === key;
            return (
              <React.Fragment key={key}>
                {i ? <span aria-hidden="true" className="text-slate-300">·</span> : null}
                {p.count ? (
                  <button
                    type="button"
                    aria-pressed={mine}
                    aria-label={`${p.label}: ${p.count}. Show these ${noun}`}
                    onClick={() => onFilter(mine ? null : { key, short: p.label, label: p.label, ids: p.ids })}
                    className={`rounded-sm px-0.5 tabular-nums underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600 ${mine ? "font-semibold text-sky-800" : ""}`}
                  >
                    {p.label} {p.count}
                  </button>
                ) : (
                  <span className="text-slate-500 tabular-nums">
                    {p.label} 0
                  </span>
                )}
              </React.Fragment>
            );
          })}
        </div>
      ) : null}
      {state === "preparing" || (state === "loading" && !data) ? <p className="text-slate-500">{TALLY_PREPARING}</p> : null}
      {state === "error" ? (
        <p role="alert" className="flex items-center gap-2 text-rose-800">
          {TALLY_FAILED}
          <button
            type="button"
            onClick={() => {
              tries.current = 0;
              setAttempt((n) => n + 1);
            }}
            className="inline-flex items-center gap-1 rounded-sm font-medium text-sky-800 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            <RotateCw className="h-3 w-3" aria-hidden="true" />
            Retry
          </button>
        </p>
      ) : null}
      {(data?.warnings || []).map((w) => (
        <p key={w} className="text-amber-800">
          {w}
        </p>
      ))}
      {filter ? (
        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 py-0.5 pl-2.5 pr-1 font-medium text-sky-900 ring-1 ring-sky-200">
            {filterPillText(filter)}
            <button
              type="button"
              aria-label={`Clear filter ${filter.label}`}
              onClick={() => onFilter(null)}
              className="rounded-full p-0.5 hover:bg-sky-100 focus-visible:outline-2 focus-visible:outline-sky-600"
            >
              <X className="h-3 w-3" aria-hidden="true" />
            </button>
          </span>
        </div>
      ) : null}
      <span aria-live="polite" className="sr-only">
        {filter ? shownText(filter.ids.length, noun) : ""}
      </span>
    </section>
  );
}
