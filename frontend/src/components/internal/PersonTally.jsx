import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Info, RotateCw, X } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { columnTally } from "@/lib/api";
import { readUiFlag, writeUiFlag } from "@/lib/uiPrefs";
import {
  ANSWERED_WORDS, COUNT_STATUS_PROMPT, TALLY_FAILED, TALLY_PREPARING, tallyInfo, TEAM_FOOTNOTE,
  chipCount, chipLateName, chipName, chipShort, daysLateFor, daysLateSubset, filterIds, filterPillText, headlineParts, OVERDUE_FILTER_KEY, overdueWords, personChips, sharedRfis, readPicks, resolvePicks, shownText,
  statusMarker, statusParts, TALLY_OPEN_PREF, tallyColumns, tallyScope, tallyToggleText, writePicks,
} from "@/lib/personTally";

const TIMEOUT_MS = 15000;
const PREPARING_RETRY_MS = 2000;
const PREPARING_TRIES = 6;
const NONE = "none";
const NO_IDS = new Set();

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

/** One person chip: the name and awaiting count filter to those RFIs, its "(N late)" part to the overdue ones. */
function PersonChip({ entry, filter, onFilter, noun, scope, data }) {
  const short = chipShort(entry);
  const marker = statusMarker(entry.status);
  const full = [entry.label, marker].filter(Boolean).join(" ");
  const mine = filter?.key === entry.key;
  const muted = !!marker || entry.key === "unknown";
  const pick = (overdue) =>
    onFilter(
      mine && !!filter.overdue === overdue
        ? null
        : {
            key: entry.key, match: entry.match, scope, overdue, short: overdue ? `${short} overdue` : short, label: full,
            ids: overdue ? entry.overdueIds : entry.rfiIds,
            ...(overdue ? { daysLate: daysLateSubset(data, entry.overdueIds) } : {}),
          }
    );
  const lateOn = mine && !!filter.overdue;
  return (
    <span className="group relative inline-flex items-center">
      <span className={`${chipBase} ${chipTone(mine && !filter.overdue, muted)} ${entry.awaiting ? "" : "opacity-60"}`}>
        <button
          type="button"
          aria-pressed={mine && !filter.overdue}
          aria-label={chipName(entry, noun)}
          disabled={!entry.awaiting}
          onClick={() => pick(false)}
          className="inline-flex items-center gap-1 rounded-full focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600 disabled:cursor-default"
        >
          <span className="font-semibold">{short}</span>
          <span>{entry.awaiting}</span>
        </button>
        {entry.overdue ? (
          <button
            type="button"
            aria-pressed={lateOn}
            aria-label={chipLateName(entry, noun)}
            onClick={() => pick(true)}
            className={`rounded-full px-1 focus-visible:outline-2 focus-visible:outline-sky-600 ${lateOn ? "bg-red-800 text-white" : "text-red-800 hover:bg-red-100"}`}
          >
            ({entry.overdue} late)
          </button>
        ) : null}
      </span>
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
 * (`onFilter({key, short, label, ids, scope})`; the pill clears it). Column picks are remembered
 * per view. `shown`: how many RFIs the filtered table and review list show (announced).
 * The chips start collapsed behind an "Engineers" toggle on the headline line (compact layout);
 * open / closed is remembered per user (`userId`) in this browser. A filter stays shown as its pill.
 */
export default function PersonTally({ api, projectId, viewId, viewCreatedAt = null, columns, refreshKey, filter, onFilter, shown = null, noun = "RFIs", canChangeOverdueBy = false, userId = null }) {
  const [open, setOpen] = useState(() => readUiFlag(userId, TALLY_OPEN_PREF, false));
  const chipsId = useId();
  // columns the server refused for this view (archived or re-scoped meanwhile): dropped, so the
  // pick falls back to the next one and the strip asks again once
  const viewKey = `${projectId}\u0000${viewId}`;
  const [refusedBy, setRefusedBy] = useState(() => ({ key: viewKey, ids: new Set() }));
  const refused = refusedBy.key === viewKey ? refusedBy.ids : NO_IDS;
  const cols = useMemo(() => tallyColumns(columns, viewId, viewCreatedAt, refused), [columns, viewId, viewCreatedAt, refused]);
  // the picks of this view (read again when the view changes)
  const [picksBy, setPicksBy] = useState(() => ({ key: viewKey, picks: readPicks(projectId, viewId) }));
  const picks = picksBy.key === viewKey ? picksBy.picks : readPicks(projectId, viewId);
  const chosen = resolvePicks(cols, picks);
  const scope = tallyScope(viewId, chosen);
  const [answer, setAnswer] = useState(null); // {scope, ...counts}
  // counts of another view / column pick are never shown (nor clickable)
  const data = answer && answer.scope === scope ? answer : null;
  const [state, setState] = useState("idle"); // idle | loading | preparing | ready | error
  const [attempt, setAttempt] = useState(0);
  const tries = useRef(0);
  const retrying = useRef(false);

  const wanted = !!(chosen.person || chosen.status);
  const phase = wanted ? state : "idle"; // what the strip shows (nothing asked: idle)
  useEffect(() => {
    if (!wanted || !api || !viewId) return undefined; // shown as idle (`phase`)
    // a fresh request (not the 202 retry) starts its own count of "Preparing" retries
    if (!retrying.current) tries.current = 0;
    retrying.current = false;
    let on = true;
    let timer = null;
    const asked = { person: chosen.person, status: chosen.status };
    // the request starting is what "loading" says (an answer for it replaces it)
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setState((s) => (s === "ready" ? s : "loading"));
    columnTally(api, viewId, asked, { timeoutMs: TIMEOUT_MS }).then(
      (got) => {
        if (!on) return;
        if (got?.preparing) {
          setState("preparing");
          if (tries.current < PREPARING_TRIES) {
            tries.current += 1;
            timer = setTimeout(() => {
              if (!on) return;
              retrying.current = true;
              setAttempt((n) => n + 1);
            }, PREPARING_RETRY_MS);
          } else setState("error");
          return;
        }
        tries.current = 0;
        setAnswer({ ...got, scope: tallyScope(viewId, asked) });
        setState("ready");
      },
      (e) => {
        if (!on) return;
        const code = e?.status === 400 ? e?.body?.error : null;
        const bad = code === "not_person_column" ? asked.person : code === "not_choice_column" ? asked.status : null;
        if (bad) {
          setRefusedBy((r) => ({ key: viewKey, ids: new Set([...(r.key === viewKey ? r.ids : []), bad]) }));
          return;
        }
        setAnswer(null); // a failed replacement never leaves the old chips clickable
        setState("error");
      }
    );
    return () => {
      on = false;
      if (timer) clearTimeout(timer);
    };
  }, [api, viewId, viewKey, chosen.person, chosen.status, refreshKey, attempt, wanted]);

  // new counts: the filter follows its entry's RFIs, and is dropped when the entry is gone or
  // the counts are for another view / column pick
  useEffect(() => {
    if (!filter) return;
    if (filter.scope != null && filter.scope !== scope) {
      onFilter(null);
      return;
    }
    if (!data) return;
    const ids = filterIds(data, filter);
    if (ids == null) onFilter(null);
    else {
      // an overdue filter's days late follow the fresh counts too (a refresh or a new day)
      const daysLate = filter.key === OVERDUE_FILTER_KEY ? daysLateFor(data) : filter.overdue ? daysLateSubset(data, ids) : undefined;
      if (ids.join() !== filter.ids.join() || JSON.stringify(daysLate) !== JSON.stringify(filter.daysLate)) {
        onFilter({ ...filter, ids, ...(daysLate ? { daysLate } : {}) });
      }
    }
  }, [data, filter, onFilter, scope]);

  if (!cols.person.length && !cols.status.length) return null;

  const choose = (part, value) => {
    const next = { ...picks, [part]: value };
    writePicks(projectId, viewId, next);
    setPicksBy({ key: viewKey, picks: next });
    onFilter(null);
  };

  const person = data?.person;
  const chips = personChips(person);
  const answered = person?.answeredWaiting;
  const head = headlineParts(data);
  const parts = statusParts(data?.status);
  const statusName = data?.status?.column?.name;
  const flip = () => {
    writeUiFlag(userId, TALLY_OPEN_PREF, !open);
    setOpen(!open);
  };
  const toggle = (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={chipsId}
      onClick={flip}
      className="inline-flex items-center gap-0.5 rounded-sm px-0.5 font-medium text-slate-700 hover:text-slate-950 focus-visible:outline-2 focus-visible:outline-sky-600"
    >
      {tallyToggleText(cols.person.length > 0)}
      {open ? <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />}
    </button>
  );

  return (
    <section aria-label="Counts by engineer and status" className="mx-4 mb-2 flex flex-col gap-1.5 text-xs text-slate-700">
      {head ? (
        <p className="flex flex-wrap items-center text-slate-700">
          <span className="font-medium">With NYA now: {head.total}</span>
          <span aria-hidden="true" className="text-slate-300">{" · "}</span>
          <span>{head.awaiting} awaiting</span>
          {head.overdue > 0 ? (
            <>
              <span aria-hidden="true" className="text-slate-300">{" · "}</span>
              <button
                type="button"
                aria-pressed={filter?.key === OVERDUE_FILTER_KEY}
                onClick={() =>
                  onFilter(
                    filter?.key === OVERDUE_FILTER_KEY
                      ? null
                      : { key: OVERDUE_FILTER_KEY, scope, overdue: true, short: "overdue", label: "Overdue", ids: person.overdue.rfiIds, daysLate: daysLateFor(data) }
                  )
                }
                className={`rounded-sm px-0.5 font-medium underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600 ${filter?.key === OVERDUE_FILTER_KEY ? "text-red-900 underline" : "text-red-800"}`}
              >
                {overdueWords(head.overdue, head.dueName, head.oldestDays ?? 0)}
              </button>
              {canChangeOverdueBy ? (
                <a
                  href={`?project=${encodeURIComponent(projectId)}&page=setup#document-types`}
                  className="ml-2 rounded-sm text-sky-800 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
                >
                  change
                </a>
              ) : null}
            </>
          ) : null}
          <span aria-hidden="true" className="text-slate-300">{" · "}</span>
          {toggle}
        </p>
      ) : (
        <p className="flex flex-wrap items-center">{toggle}</p>
      )}
      <div id={chipsId} hidden={!open} className="flex flex-col gap-1.5">
        {open && cols.person.length ? (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
            {cols.person.length > 1 ? (
              <ColumnPick label="Person column to count" value={chosen.person} columns={cols.person} onChange={(v) => choose("person", v)} />
            ) : (
              <span className="font-medium text-slate-600">{person?.column?.name || cols.person[0].name}</span>
            )}
            {chips.map((entry) => (
              <PersonChip key={entry.key} entry={entry} filter={filter} onFilter={onFilter} noun={noun} scope={scope} data={data} />
            ))}
            {answered?.count ? (
              <button
                type="button"
                aria-pressed={filter?.key === "answered"}
                onClick={() =>
                  onFilter(filter?.key === "answered" ? null : { key: "answered", scope, short: "answered, waiting on others", label: "Answered, waiting on others", ids: answered.rfiIds })
                }
                className="rounded-sm px-1 text-slate-600 underline-offset-2 hover:text-slate-900 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600 aria-pressed:font-medium aria-pressed:text-sky-800"
              >
                {ANSWERED_WORDS(answered.count)}
              </button>
            ) : null}
            {phase === "ready" && !chips.length ? <span className="text-slate-500">Nothing awaiting NYA in this view.</span> : null}
            <Popover>
              <PopoverTrigger className="rounded-sm text-slate-500 hover:text-slate-800 focus-visible:outline-2 focus-visible:outline-sky-600" aria-label="How these counts work">
                <Info className="h-3.5 w-3.5" aria-hidden="true" />
              </PopoverTrigger>
              <PopoverContent align="start" className="max-w-sm p-3 text-xs leading-relaxed text-slate-700">
                <p>{tallyInfo(data?.overdueBy)}</p>
                <p className="mt-1.5">{TEAM_FOOTNOTE}</p>
              </PopoverContent>
            </Popover>
            {sharedRfis(chips) ? <span className="text-slate-500">{TEAM_FOOTNOTE}</span> : null}
          </div>
        ) : null}
        {open && cols.status.length ? (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {cols.status.length > 1 || !chosen.status ? (
              <ColumnPick label="Status column to count" value={chosen.status} columns={cols.status} onChange={(v) => choose("status", v)} allowNone placeholder={COUNT_STATUS_PROMPT} />
            ) : (
              <span className="font-medium text-slate-600">{statusName || cols.status[0].name}:</span>
            )}
            {parts.map((p, i) => {
              const key = p.key;
              const mine = filter?.key === key;
              return (
                <React.Fragment key={key}>
                  {i ? <span aria-hidden="true" className="text-slate-300">·</span> : null}
                  {p.count ? (
                    <button
                      type="button"
                      aria-pressed={mine}
                      aria-label={`${p.label}: ${p.count}. Show these ${noun}`}
                      onClick={() => onFilter(mine ? null : { key, scope, short: p.label, label: p.label, ids: p.ids })}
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
      </div>
      {phase === "preparing" || (phase === "loading" && !data) ? <p className="text-slate-500">{TALLY_PREPARING}</p> : null}
      {phase === "error" ? (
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
        {filter ? shownText(shown ?? filter.ids.length, noun) : ""}
      </span>
    </section>
  );
}
