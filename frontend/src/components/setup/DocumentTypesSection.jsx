import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Loader2, Search, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Switch } from "@/components/ui/switch";
import { Block, ConfirmDialog, Note, Section, StatusDot } from "@/components/setup/parts";
import { ALL_KINDS, SUBMITTAL, kindUi } from "@/lib/itemKinds";
import { firstReadState } from "@/lib/kindLocation";
import {
  DOCUMENT_TYPE_WORDS,
  ITEM_KINDS_TIMEOUT_MS,
  SUBMITTAL_SETTINGS_TIMEOUT_MS,
  canCheckAcc,
  checkItemKind,
  checkRefusalText,
  describeItemKindCheckError,
  describeItemKindsError,
  describeNyaPartiesError,
  describeReviewTimeError,
  isKindsChanged,
  normalizeReviewTime,
  nyaPartiesConfirmText,
  OVERDUE_BY_PATH,
  OVERDUE_BY_WORDS,
  overdueByOffered,
  nyaPartiesSavedText,
  partyContext,
  projectKinds,
  REVIEW_TIME_WORDS,
  reviewTimeSavedText,
} from "@/lib/setup";
import { parseReviewDays } from "@/lib/logLayouts";
import { PARTY_KIND_CHIPS, filterParties, isFiltering, isUnnamed, kindCounts, kindsKnown, resultCountText } from "@/lib/nyaPartiesFilter";

const PARTIES_PATH = `/settings/nya-parties?kind=${SUBMITTAL}`;
const LOAD_TIMEOUT_MS = 15000;
// the filter bar shows from this many options (a short list needs none)
const FILTER_FROM = 8;
const NO_FILTER = { query: "", kind: "all", selectedOnly: false, hideUnnamed: false };

const chipClass = (on) =>
  `rounded-full border px-3 py-0.5 text-xs font-medium focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600 ${
    on ? "border-nya-ink bg-nya-wash text-nya-ink" : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
  }`;

const emptyText = (f) => {
  const q = String(f.query ?? "").trim();
  if (f.selectedOnly && !q) return "Nothing selected yet.";
  return q ? `Nothing matches \u201c${q}\u201d.` : "Nothing matches this filter.";
};

/** Search box, kind chips (only when every option's kind is known), Selected / Named only, the count. */
function PartiesFilterBar({ options, chosen, filter, setFilter, view, filtering }) {
  const set = (patch) => setFilter((f) => ({ ...f, ...patch }));
  const counts = kindCounts(options, filter.query);
  const showKinds = kindsKnown(options);
  const countId = useId();
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[14rem] flex-1 sm:max-w-sm">
          <Search aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
          <Input
            type="search"
            value={filter.query}
            onChange={(e) => set({ query: e.target.value })}
            onKeyDown={(e) => {
              if (e.key === "Escape" && filter.query) {
                e.preventDefault();
                e.stopPropagation();
                set({ query: "" });
              }
            }}
            placeholder="Name, person seen with it, or a number"
            aria-label="Filter the companies, roles and people"
            aria-describedby={countId}
            className="h-8 bg-white pl-7"
          />
        </div>
        <span id={countId} role="status" className="text-xs tabular-nums text-slate-500">
          {resultCountText(view, filtering)}
          {chosen.size ? ` \u00b7 ${chosen.size} selected` : ""}
        </span>
        {filtering ? (
          <Button size="sm" variant="ghost" onClick={() => setFilter(NO_FILTER)}>
            <X aria-hidden="true" />
            Clear filter
          </Button>
        ) : null}
      </div>
      <div role="group" aria-label="Show" className="flex flex-wrap items-center gap-1.5">
        {showKinds
          ? PARTY_KIND_CHIPS.map((c) => (
              <button key={c.value} type="button" aria-pressed={filter.kind === c.value} onClick={() => set({ kind: c.value })} className={chipClass(filter.kind === c.value)}>
                {c.label} <span className="tabular-nums text-slate-500">{counts[c.value]}</span>
              </button>
            ))
          : null}
        <button type="button" aria-pressed={filter.selectedOnly} onClick={() => set({ selectedOnly: !filter.selectedOnly })} className={chipClass(filter.selectedOnly)}>
          Selected <span className="tabular-nums text-slate-500">{chosen.size}</span>
        </button>
        <button type="button" aria-pressed={filter.hideUnnamed} onClick={() => set({ hideUnnamed: !filter.hideUnnamed })} className={chipClass(filter.hideUnnamed)}>
          Named only
        </button>
      </div>
    </div>
  );
}

/**
 * "NYA's company or role" (PM, Admin): which companies / roles of the submittal workflow are
 * NYA, on top of the connected person. Options come from the stored submittals (names, the
 * people seen in the same slot and two example numbers; never an id); a save first shows what
 * it would mark, then re-reads every stored submittal on the server.
 */
export function NyaPartiesPicker({ api, companyKnown: knownFromEnable = null, onToast }) {
  const [doc, setDoc] = useState(null); // GET answer
  const [loadError, setLoadError] = useState("");
  const [chosen, setChosen] = useState(() => new Set());
  const [busy, setBusy] = useState(null); // "preview" | "save" | null
  const [message, setMessage] = useState(null); // {tone, text}
  const [confirm, setConfirm] = useState(null); // preview counts awaiting OK
  const [filter, setFilter] = useState(NO_FILTER);
  const reqRef = useRef(0);
  const legendId = useId();

  // the request and its reply only (state set in the continuation); load clears the error first
  const fetchDoc = useCallback(() => {
    const req = ++reqRef.current;
    return api.get(PARTIES_PATH, { timeoutMs: LOAD_TIMEOUT_MS }).then(
      (res) => {
        if (req !== reqRef.current) return;
        const options = Array.isArray(res?.options) ? res.options.filter((o) => o && typeof o.ref === "string") : [];
        setDoc({ ...res, options });
        setChosen(new Set((res?.parties || []).map((p) => p?.ref).filter(Boolean)));
      },
      (err) => {
        if (req === reqRef.current) setLoadError(describeNyaPartiesError(err));
      }
    );
  }, [api]);
  const load = useCallback(() => {
    setLoadError("");
    return fetchDoc();
  }, [fetchDoc]);
  // a new api clears the error during render, then the effect fetches
  const [loadFor, setLoadFor] = useState(api);
  if (loadFor !== api) {
    setLoadFor(api);
    setLoadError("");
  }
  useEffect(() => {
    fetchDoc();
    return () => {
      reqRef.current += 1;
    };
  }, [fetchDoc]);

  const saved = new Set((doc?.parties || []).map((p) => p?.ref).filter(Boolean));
  const dirty = !!doc && (saved.size !== chosen.size || [...chosen].some((r) => !saved.has(r)));
  const refs = [...chosen].sort();
  // The note "only the connected person is matched": the stored answer of the last sync wins
  // over the one from turning submittals on (older); a saved company or role answers it too.
  const kindOfRef = new Map((doc?.options || []).map((o) => [o.ref, o.kind]));
  const savedCompanyOrRole = [...saved].some((r) => kindOfRef.has(r) && kindOfRef.get(r) !== "user");
  // `doc.companyKnown` null / absent = no sync stored an answer yet: the enable answer stands
  const stored = typeof doc?.companyKnown === "boolean" ? doc.companyKnown : null;
  const companyKnown = savedCompanyOrRole || (stored !== null ? stored : knownFromEnable !== false);

  const toggle = (ref) =>
    setChosen((cur) => {
      const next = new Set(cur);
      if (next.has(ref)) next.delete(ref);
      else next.add(ref);
      return next;
    });

  const preview = async () => {
    setBusy("preview");
    setMessage(null);
    try {
      const counts = await api.get(`/settings/nya-parties/preview?kind=${SUBMITTAL}&refs=${encodeURIComponent(refs.join(","))}`, {
        timeoutMs: SUBMITTAL_SETTINGS_TIMEOUT_MS,
      });
      setConfirm(counts || {});
    } catch (err) {
      setMessage({ tone: "error", text: describeNyaPartiesError(err) });
      if (["stale_options", "stale_settings"].includes(err?.body?.error)) load();
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    setBusy("save");
    try {
      const out = await api.put(
        `/settings/nya-parties?kind=${SUBMITTAL}`,
        { version: doc.version, refs },
        { timeoutMs: SUBMITTAL_SETTINGS_TIMEOUT_MS }
      );
      setConfirm(null);
      const text = nyaPartiesSavedText(out || {});
      setMessage({ tone: "success", text });
      onToast?.(text, "success");
      load();
    } catch (err) {
      setConfirm(null);
      setMessage({ tone: "error", text: describeNyaPartiesError(err, { saving: true }) });
      if (["stale_options", "stale_settings"].includes(err?.body?.error)) load();
    } finally {
      setBusy(null);
    }
  };

  const filtering = isFiltering(filter);
  const view = filterParties(doc?.options, chosen, doc && doc.options.length >= FILTER_FROM ? filter : NO_FILTER);
  const clearFilter = () => setFilter(NO_FILTER);
  const partyRow = (o) => {
    const context = partyContext(o);
    return (
      <li key={o.ref}>
        <label className="flex cursor-pointer items-start gap-3 px-3.5 py-2.5 hover:bg-slate-50">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 shrink-0 accent-sky-600"
            checked={chosen.has(o.ref)}
            disabled={!!busy}
            onChange={() => toggle(o.ref)}
          />
          <span className="min-w-0">
            <span className={`block text-sm font-medium ${isUnnamed(o) ? "text-slate-600" : "text-slate-800"}`}>{o.name}</span>
            {context ? <span className="block text-xs text-pretty text-slate-500">{context}</span> : null}
          </span>
        </label>
      </li>
    );
  };

  return (
    <Block
      title="NYA's company or role"
      description="Submittals assigned to these companies or roles count as NYA's, as well as those assigned to the connected person."
    >
      <div className="flex flex-col gap-3">
        {!companyKnown ? <Note tone="info">{DOCUMENT_TYPE_WORDS.companyUnknown}</Note> : null}
        {loadError ? (
          <Note tone="error">
            {loadError}{" "}
            <button type="button" className="font-medium underline underline-offset-2" onClick={load}>
              Try again
            </button>
          </Note>
        ) : !doc ? (
          <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading the companies and roles">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-4 w-1/2 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" />
            ))}
          </div>
        ) : doc.options.length === 0 ? (
          <p className="text-sm text-slate-500">No companies or roles yet. They are listed once submittals are read.</p>
        ) : (
          <fieldset aria-labelledby={legendId} className="flex flex-col gap-2">
            <legend id={legendId} className="sr-only">
              NYA&apos;s company or role
            </legend>
            {doc.options.length >= FILTER_FROM ? (
              <PartiesFilterBar options={doc.options} chosen={chosen} filter={filter} setFilter={setFilter} view={view} filtering={filtering} />
            ) : null}
            <ul
              aria-label="Companies, roles and people"
              className="flex max-h-72 flex-col divide-y divide-slate-100 overflow-y-auto rounded-xl border border-slate-200"
            >
              {view.pinned.length ? (
                <li className="bg-slate-50 px-3.5 py-1.5 text-xs font-medium text-slate-600">Selected, outside this filter</li>
              ) : null}
              {view.pinned.map(partyRow)}
              {view.pinned.length && view.shown.length ? (
                <li className="bg-slate-50 px-3.5 py-1.5 text-xs font-medium text-slate-600">Matching the filter</li>
              ) : null}
              {view.shown.map(partyRow)}
              {!view.shown.length ? (
                <li className="flex flex-col items-start gap-1 px-3.5 py-4 text-sm text-slate-600">
                  <span>{emptyText(filter)}</span>
                  <button type="button" className="font-medium text-sky-700 underline underline-offset-2" onClick={clearFilter}>
                    Clear filter
                  </button>
                </li>
              ) : null}
            </ul>
          </fieldset>
        )}
        {message ? <Note tone={message.tone}>{message.text}</Note> : null}
        {doc && doc.options.length ? (
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={preview} disabled={!dirty || !!busy} aria-busy={busy === "preview" || undefined}>
              {busy === "preview" ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
              Save
            </Button>
            {dirty && !busy ? (
              <Button size="sm" variant="ghost" onClick={() => setChosen(saved)}>
                Discard changes
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
      <ConfirmDialog
        open={!!confirm}
        onOpenChange={(open) => !open && setConfirm(null)}
        title="Save NYA's company or role?"
        confirmLabel="Save"
        busy={busy === "save"}
        onConfirm={save}
      >
        <p>{confirm ? nyaPartiesConfirmText(confirm) : ""}</p>
      </ConfirmDialog>
    </Block>
  );
}

/**
 * "Overdue by" (PM, Admin; project-wide): which due date the dashboard and the "Engr" tally
 * count overdue against. Saves on choice (two options, nothing to type); a failed save puts
 * the previous choice back and says so.
 */
export function OverdueBy({ api, onToast }) {
  const [value, setValue] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [busy, setBusy] = useState(false);
  const reqRef = useRef(0);

  // the request and its reply only (state set in the continuation); "Try again" clears first
  const fetchDoc = useCallback(() => {
    const req = ++reqRef.current;
    return api.get(OVERDUE_BY_PATH, { timeoutMs: LOAD_TIMEOUT_MS }).then(
      (res) => {
        if (req !== reqRef.current) return;
        if (res?.overdueBy === "acc" || res?.overdueBy === "review_time") setValue(res.overdueBy);
        else setLoadError(OVERDUE_BY_WORDS.loadFailed);
      },
      () => {
        if (req === reqRef.current) setLoadError(OVERDUE_BY_WORDS.loadFailed);
      }
    );
  }, [api]);
  const load = useCallback(() => {
    setLoadError("");
    return fetchDoc();
  }, [fetchDoc]);
  useEffect(() => {
    fetchDoc();
    return () => {
      reqRef.current += 1;
    };
  }, [fetchDoc]);

  const choose = async (next) => {
    if (next === value || busy) return;
    const before = value;
    setValue(next);
    setBusy(true);
    setSaveError("");
    try {
      const out = await api.put(OVERDUE_BY_PATH, { overdueBy: next }, { timeoutMs: LOAD_TIMEOUT_MS });
      const got = out?.overdueBy === "acc" || out?.overdueBy === "review_time" ? out.overdueBy : next;
      setValue(got);
      onToast?.(OVERDUE_BY_WORDS.saved(got), "success");
    } catch {
      setValue(before);
      setSaveError(OVERDUE_BY_WORDS.saveFailed);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Block title={OVERDUE_BY_WORDS.title} description={OVERDUE_BY_WORDS.description}>
      {loadError ? (
        <Note tone="error">
          {loadError}{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={load}>
            Try again
          </button>
        </Note>
      ) : !value ? (
        <div className="h-8 w-64 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" aria-busy="true" aria-label="Loading the overdue setting" />
      ) : (
        <div className="flex flex-col gap-2">
          <RadioGroup
            value={value}
            onValueChange={choose}
            disabled={busy}
            aria-label={OVERDUE_BY_WORDS.label}
            aria-busy={busy || undefined}
            className="grid grid-cols-1 gap-2 sm:grid-cols-2"
          >
            {OVERDUE_BY_WORDS.options.map((o) => (
              <label
                key={o.value}
                className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-slate-200 px-3 py-2.5 text-sm transition-colors hover:border-slate-300 has-[[data-state=checked]]:border-sky-600 has-[[data-state=checked]]:bg-sky-50/60"
              >
                <RadioGroupItem value={o.value} className="mt-0.5 border-slate-400 text-sky-700" />
                <span>
                  <span className="block font-medium text-slate-900">{o.label}</span>
                  <span className="block text-xs text-slate-600">{o.hint}</span>
                </span>
              </label>
            ))}
          </RadioGroup>
          {saveError ? <Note tone="error">{saveError}</Note> : null}
        </div>
      )}
    </Block>
  );
}

/**
 * "NYA review time" of one document type (PM, Admin): the contract's business days (Mon-Fri,
 * no holidays) after "Received by NYA" when NYA's response is due. Until a value is saved the
 * server's default is in use ("Not set yet: using 7 calendar days"); the setup step waits for a
 * saved value. Due dates are computed when rows are read, so a save rewrites nothing.
 * `onReport(kind, {days, unit, saved} | false)` tells the page (the setup steps).
 */
export function NyaReviewTime({ api, kind = SUBMITTAL, onToast, onReport }) {
  const [time, setTime] = useState(null); // {days, unit, saved}
  const [text, setText] = useState("");
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [busy, setBusy] = useState(false);
  const reqRef = useRef(0);
  const reportRef = useRef(onReport);
  useEffect(() => {
    reportRef.current = onReport;
  });
  const inputId = useId();
  const helpId = useId();
  const path = `/settings/review-days?kind=${kind}`;

  const take = useCallback(
    (rt) => {
      setTime(rt);
      // a saved value (always business days) fills the box; an unsaved default in another unit
      // leaves it empty so the contract's value is typed in
      setText(rt.saved || rt.unit === "business" ? String(rt.days) : "");
      reportRef.current?.(kind, rt);
    },
    [kind]
  );

  // the request and its reply only (state set in the continuation); load clears the error first
  const fetchDoc = useCallback(() => {
    const req = ++reqRef.current;
    return api.get(path, { timeoutMs: LOAD_TIMEOUT_MS }).then(
      (res) => {
        if (req !== reqRef.current) return;
        const rt = normalizeReviewTime(res);
        if (!rt) {
          setLoadError(REVIEW_TIME_WORDS.loadFailed);
          reportRef.current?.(kind, false);
          return;
        }
        take(rt);
      },
      () => {
        if (req !== reqRef.current) return;
        setLoadError(REVIEW_TIME_WORDS.loadFailed);
        reportRef.current?.(kind, false);
      }
    );
  }, [api, path, kind, take]);
  const load = useCallback(() => {
    setLoadError("");
    return fetchDoc();
  }, [fetchDoc]);
  // a new api clears the error during render, then the effect fetches
  const [loadFor, setLoadFor] = useState(api);
  if (loadFor !== api) {
    setLoadFor(api);
    setLoadError("");
  }
  useEffect(() => {
    fetchDoc();
    return () => {
      reqRef.current += 1;
    };
  }, [fetchDoc]);

  const parsed = parseReviewDays(text);
  const savedText = time?.saved ? String(time.days) : null;
  // unsaved: the save stays offered (saving the shown default confirms it as the contract's)
  const offerSave = !!time && (savedText === null || text !== savedText);

  const save = async () => {
    if (parsed === null) return;
    setBusy(true);
    setSaveError("");
    try {
      const out = await api.put(path, { days: parsed, unit: "business" }, { timeoutMs: LOAD_TIMEOUT_MS });
      const rt = normalizeReviewTime(out);
      take(rt && rt.saved ? rt : { days: parsed, unit: "business", saved: true });
      onToast?.(reviewTimeSavedText(rt?.days ?? parsed, kind), "success");
    } catch (err) {
      setSaveError(describeReviewTimeError(err));
    } finally {
      setBusy(false);
    }
  };

  const label = REVIEW_TIME_WORDS.label(kind);
  return (
    <Block title={REVIEW_TIME_WORDS.title} description={REVIEW_TIME_WORDS.description(kind)}>
      {loadError ? (
        <Note tone="error">
          {loadError}{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={load}>
            Try again
          </button>
        </Note>
      ) : !time ? (
        <div className="h-8 w-48 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" aria-busy="true" aria-label={`Loading the ${label}`} />
      ) : (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (offerSave && parsed !== null && !busy) save();
          }}
        >
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <label htmlFor={inputId} className="sr-only">
              {label}
            </label>
            <Input
              id={inputId}
              type="number"
              inputMode="numeric"
              min={1}
              max={90}
              step={1}
              className="h-8 w-20 tabular-nums"
              value={text}
              disabled={busy}
              aria-invalid={(text !== "" && parsed === null) || undefined}
              aria-describedby={helpId}
              onChange={(e) => setText(e.target.value)}
            />
            <span className="text-sm text-slate-700" aria-hidden="true">{REVIEW_TIME_WORDS.suffix}</span>
          </div>
          <div id={helpId} className="flex flex-col gap-0.5">
            {!time.saved ? (
              <p className="text-xs font-medium text-pretty text-amber-800">{REVIEW_TIME_WORDS.notSet(time.days, time.unit)}</p>
            ) : null}
            <p className={`text-xs text-pretty ${text !== "" && parsed === null ? "text-rose-700" : "text-slate-500"}`}>
              {text !== "" && parsed === null ? REVIEW_TIME_WORDS.invalid : REVIEW_TIME_WORDS.help}
            </p>
          </div>
          {saveError ? <Note tone="error">{saveError}</Note> : null}
          {offerSave ? (
            <div className="flex items-center gap-2">
              <Button type="submit" size="sm" disabled={parsed === null || busy} aria-busy={busy || undefined}>
                {busy ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
                {REVIEW_TIME_WORDS.save}
              </Button>
              {savedText !== null && !busy ? (
                <Button type="button" size="sm" variant="ghost" onClick={() => setText(savedText)}>
                  Discard changes
                </Button>
              ) : null}
            </div>
          ) : null}
        </form>
      )}
    </Block>
  );
}

/** The newer of two check answers by their `at` (an answer without one loses). */
function newerCheck(a, b) {
  if (!a) return b;
  if (!b) return a;
  return String(a.at || "") >= String(b.at || "") ? a : b;
}

const STATUS_TONE = { ok: "emerald", refused: "amber", pending: "slate", off: "slate" };

/**
 * One document type's row: its name, one status line, the switch, a refused ACC check in words
 * (with "Turn off <type>" while another type stays on) and "Check ACC access" / "Check again".
 * `check`: the last read check (`{ok, code, at}`), null = never checked, undefined = the server
 * doesn't keep checks (no check line).
 */
function KindRow({ kind, on, check, reading, sourceName, canManage, lastOn, busy, willCheck, checking, checkError, onSwitch, onCheck, children }) {
  const ui = kindUi(kind);
  const switchId = useId();
  const statusId = useId();
  const knowsChecks = check !== undefined;
  let tone = "off";
  let status = DOCUMENT_TYPE_WORDS.offState;
  if (on) {
    if (!knowsChecks || check?.ok) {
      tone = "ok";
      status = knowsChecks ? DOCUMENT_TYPE_WORDS.checkedOk(kind) : "On";
    } else if (check === null) {
      tone = "pending";
      status = DOCUMENT_TYPE_WORDS.notChecked;
    } else {
      tone = "refused";
      status = DOCUMENT_TYPE_WORDS.refusedState;
    }
  }
  const refused = on && knowsChecks && check && !check.ok;
  const canTurnOff = canManage && !lastOn;
  const checkButton =
    on && canManage && knowsChecks ? (
      <Button type="button" size="sm" variant={check === null ? "default" : "outline"} onClick={onCheck} disabled={busy || checking} aria-busy={checking || undefined}>
        {checking ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
        {checking ? DOCUMENT_TYPE_WORDS.checking : check === null ? DOCUMENT_TYPE_WORDS.checkNow : DOCUMENT_TYPE_WORDS.checkAgain}
      </Button>
    ) : null;

  return (
    <div className="flex flex-col gap-3 rounded-xl border border-slate-200 px-4 py-3">
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
          <label htmlFor={switchId} className="text-sm font-medium text-slate-800">
            {ui.nounPlural}
          </label>
          <span id={statusId} className="text-sm text-pretty text-slate-600">
            <StatusDot tone={STATUS_TONE[tone]}>
              <span className="font-normal text-slate-600">{status}</span>
            </StatusDot>
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {busy ? (
            <span className="flex items-center gap-1.5 text-sm text-slate-500" role="status">
              <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
              {on ? DOCUMENT_TYPE_WORDS.turningOff : willCheck ? DOCUMENT_TYPE_WORDS.checking : DOCUMENT_TYPE_WORDS.turningOn}
            </span>
          ) : null}
          <Switch
            id={switchId}
            checked={on}
            aria-describedby={statusId}
            disabled={!canManage || busy || (on && lastOn)}
            onCheckedChange={onSwitch}
          />
        </div>
      </div>
      {on && lastOn && canManage ? <p className="text-xs text-slate-500">{DOCUMENT_TYPE_WORDS.lastOn}</p> : null}
      {refused ? (
        <Note tone="warning">
          <span className="block">{checkRefusalText(kind, check.code)}</span>
          {canManage ? (
            <span className="mt-2 flex flex-wrap items-center gap-2">
              {canTurnOff ? (
                <Button type="button" size="sm" variant="outline" onClick={() => onSwitch(false)} disabled={busy || checking}>
                  {DOCUMENT_TYPE_WORDS.turnOff(kind)}
                </Button>
              ) : null}
              {checkButton}
            </span>
          ) : null}
        </Note>
      ) : checkButton ? (
        <div className="flex flex-wrap items-center gap-2">{checkButton}</div>
      ) : null}
      {checkError ? <Note tone="error">{checkError}</Note> : null}
      {on && kind === SUBMITTAL && !refused ? (
        <p className="text-sm text-pretty text-slate-600" role="status">
          {reading ? DOCUMENT_TYPE_WORDS.reading(sourceName) : DOCUMENT_TYPE_WORDS.ready}
        </p>
      ) : null}
      {children ? <div className="flex flex-col border-t border-slate-100 pt-4">{children}</div> : null}
    </div>
  );
}

/**
 * "Document types": RFIs and Submittals as equal rows, each with a switch for Admins
 * (`manage_project`); at least one stays on. Turning a type on in a project that can sync runs
 * the server's read check first ("Checking ACC access..."); a refusal is said in words. Each
 * enabled row shows its last ACC read check (`project.itemKindChecks`) with "Check ACC access"
 * / "Check again"; a refused one offers "Turn off <type>" (the type stays on until someone
 * does). Under each enabled row (PMs, Admins: `edit_settings`): its NYA review time, and for
 * Submittals NYA's company or role. `onChanged()` re-reads the project (its `itemKinds`,
 * `kinds`, `itemKindChecks`); `onReviewTime(kind, value)` reports each review time.
 */
export default function DocumentTypesSection({ api, project, canManage, canEditSettings, onChanged, onToast, onReviewTime }) {
  const kinds = projectKinds(project);
  const [busy, setBusy] = useState(null); // the kind being switched
  const [error, setError] = useState(null); // {kind, text}
  const [result, setResult] = useState(null); // the last turn-on answer of Submittals
  const [confirmOff, setConfirmOff] = useState(null); // the kind to turn off
  const [checks, setChecks] = useState({}); // {kind: the last check answer run here}
  const [checking, setChecking] = useState(null); // the kind being checked
  const [checkError, setCheckError] = useState(null); // {kind, text}
  const stored = project?.itemKindChecks;

  const put = async (next, kind) => {
    setBusy(kind);
    setError(null);
    try {
      const out = await api.put("/item-kinds", { kinds: next }, { timeoutMs: ITEM_KINDS_TIMEOUT_MS });
      const turnedOn = next.includes(kind);
      if (kind === SUBMITTAL) setResult(turnedOn ? out || {} : null);
      const words = !turnedOn
        ? DOCUMENT_TYPE_WORDS.off(kind)
        : out?.checkPending
          ? DOCUMENT_TYPE_WORDS.onPending(kind)
          : out?.syncQueued
            ? DOCUMENT_TYPE_WORDS.onQueued(kind)
            : DOCUMENT_TYPE_WORDS.on(kind);
      onToast?.(words, "success");
      await onChanged?.();
      return true;
    } catch (err) {
      setError({ kind, text: describeItemKindsError(err) });
      // someone else changed the types meanwhile: show theirs (the words say so)
      if (isKindsChanged(err)) {
        try {
          await onChanged?.();
        } catch {
          // the words still ask to try again
        }
      }
      return false;
    } finally {
      setBusy(null);
    }
  };

  const change = (kind, next) => {
    if (next) put(ALL_KINDS.filter((k) => k === kind || kinds.includes(k)), kind);
    else setConfirmOff(kind);
  };

  const runCheck = async (kind) => {
    setChecking(kind);
    setCheckError(null);
    try {
      const out = await checkItemKind(api, kind);
      if (out && typeof out.ok === "boolean") setChecks((cur) => ({ ...cur, [kind]: out }));
      if (kind === SUBMITTAL && out?.companyKnown !== undefined) setResult((cur) => ({ ...(cur || {}), companyKnown: out.companyKnown }));
      await onChanged?.();
    } catch (err) {
      setCheckError({ kind, text: describeItemKindCheckError(err) });
    } finally {
      setChecking(null);
    }
  };

  return (
    <Section id="document-types" title="Document types" description={DOCUMENT_TYPE_WORDS.description}>
      <div className="flex flex-col gap-3">
        {!canManage ? <p className="text-xs text-slate-500">{DOCUMENT_TYPE_WORDS.adminOnly}</p> : null}
        {ALL_KINDS.map((kind) => {
          const on = kinds.includes(kind);
          const check = stored === undefined && !checks[kind] ? undefined : newerCheck(checks[kind], stored?.[kind] ?? null);
          const { reading, sourceName } = firstReadState(project, kind);
          return (
            <KindRow
              key={kind}
              kind={kind}
              on={on}
              check={check}
              reading={reading}
              sourceName={sourceName}
              canManage={canManage}
              lastOn={on && kinds.length === 1}
              busy={busy === kind}
              willCheck={canCheckAcc(project)}
              checking={checking === kind}
              checkError={checkError?.kind === kind ? checkError.text : ""}
              onSwitch={(next) => change(kind, next)}
              onCheck={() => runCheck(kind)}
            >
              {error?.kind === kind ? <Note tone="error">{error.text}</Note> : null}
              {on && kind === SUBMITTAL && result?.presetCreated === false ? (
                <Note tone="warning">{DOCUMENT_TYPE_WORDS.presetMissing}</Note>
              ) : null}
              {on && canEditSettings ? (
                <>
                  {kind === SUBMITTAL ? (
                    <p className="text-sm text-slate-600">
                      NYA&apos;s company, roles and people are set under{" "}
                      <a className="underline underline-offset-2" href="#nya">What counts as NYA</a>.
                    </p>
                  ) : null}
                  <NyaReviewTime api={api} kind={kind} onToast={onToast} onReport={onReviewTime} />
                </>
              ) : null}
            </KindRow>
          );
        })}
        {canEditSettings && overdueByOffered(kinds) ? <OverdueBy api={api} onToast={onToast} /> : null}
      </div>
      <ConfirmDialog
        open={!!confirmOff}
        onOpenChange={(open) => !open && setConfirmOff(null)}
        title={confirmOff ? DOCUMENT_TYPE_WORDS.confirmOffTitle(confirmOff) : ""}
        confirmLabel="Turn off"
        destructive
        busy={!!busy}
        onConfirm={async () => {
          const kind = confirmOff;
          await put(kinds.filter((k) => k !== kind), kind); // a failure is said under the row
          setConfirmOff(null);
        }}
      >
        <p>{confirmOff ? DOCUMENT_TYPE_WORDS.confirmOffText(confirmOff) : ""}</p>
      </ConfirmDialog>
    </Section>
  );
}
