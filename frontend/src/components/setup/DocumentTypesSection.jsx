import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Block, ConfirmDialog, Note, Section } from "@/components/setup/parts";
import { DEFAULT_KIND, SUBMITTAL, kindUi } from "@/lib/itemKinds";
import { enabledKinds, firstReadState } from "@/lib/kindLocation";
import {
  DOCUMENT_TYPE_WORDS,
  ITEM_KINDS_TIMEOUT_MS,
  SUBMITTAL_SETTINGS_TIMEOUT_MS,
  describeItemKindsError,
  describeNyaPartiesError,
  describeReviewTimeError,
  nyaPartiesConfirmText,
  nyaPartiesSavedText,
  partyContext,
  REVIEW_TIME_WORDS,
  reviewTimeSavedText,
} from "@/lib/setup";
import { parseReviewDays } from "@/lib/logLayouts";

const PARTIES_PATH = `/settings/nya-parties?kind=${SUBMITTAL}`;
const REVIEW_DAYS_PATH = `/settings/review-days?kind=${SUBMITTAL}`;
const LOAD_TIMEOUT_MS = 15000;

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
  const companyKnown = doc ? doc.companyKnown !== false && knownFromEnable !== false : knownFromEnable !== false;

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
          <fieldset aria-labelledby={legendId} className="flex flex-col gap-1">
            <legend id={legendId} className="sr-only">
              NYA&apos;s company or role
            </legend>
            <ul className="flex max-h-72 flex-col divide-y divide-slate-100 overflow-y-auto rounded-xl border border-slate-200">
              {doc.options.map((o) => {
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
                        <span className="block text-sm font-medium text-slate-800">{o.name}</span>
                        {context ? <span className="block text-xs text-pretty text-slate-500">{context}</span> : null}
                      </span>
                    </label>
                  </li>
                );
              })}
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
 * "NYA review time" (PM, Admin): the business days (Mon-Fri, no holidays) after "Received by
 * NYA" when NYA's review of a submittal revision is due. Due dates are computed when rows are
 * read, so a save rewrites nothing and reaches everyone at their next load.
 */
export function NyaReviewTime({ api, onToast }) {
  const [saved, setSaved] = useState(null); // the stored number
  const [text, setText] = useState("");
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");
  const [busy, setBusy] = useState(false);
  const reqRef = useRef(0);
  const inputId = useId();
  const helpId = useId();

  // the request and its reply only (state set in the continuation); load clears the error first
  const fetchDoc = useCallback(() => {
    const req = ++reqRef.current;
    return api.get(REVIEW_DAYS_PATH, { timeoutMs: LOAD_TIMEOUT_MS }).then(
      (res) => {
        if (req !== reqRef.current) return;
        const n = res?.reviewBusinessDays;
        if (!Number.isInteger(n)) {
          setLoadError(REVIEW_TIME_WORDS.loadFailed);
          return;
        }
        setSaved(n);
        setText(String(n));
      },
      () => {
        if (req === reqRef.current) setLoadError(REVIEW_TIME_WORDS.loadFailed);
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

  const parsed = parseReviewDays(text);
  const dirty = saved !== null && parsed !== saved;

  const save = async () => {
    if (parsed === null) return;
    setBusy(true);
    setSaveError("");
    try {
      const out = await api.put(REVIEW_DAYS_PATH, { reviewBusinessDays: parsed }, { timeoutMs: LOAD_TIMEOUT_MS });
      const n = Number.isInteger(out?.reviewBusinessDays) ? out.reviewBusinessDays : parsed;
      setSaved(n);
      setText(String(n));
      onToast?.(reviewTimeSavedText(n), "success");
    } catch (err) {
      setSaveError(describeReviewTimeError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Block title={REVIEW_TIME_WORDS.title} description={REVIEW_TIME_WORDS.description}>
      {loadError ? (
        <Note tone="error">
          {loadError}{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={load}>
            Try again
          </button>
        </Note>
      ) : saved === null ? (
        <div className="h-8 w-48 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" aria-busy="true" aria-label="Loading the NYA review time" />
      ) : (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (dirty && parsed !== null && !busy) save();
          }}
        >
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <label htmlFor={inputId} className="sr-only">
              {REVIEW_TIME_WORDS.title}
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
              aria-invalid={parsed === null || undefined}
              aria-describedby={helpId}
              onChange={(e) => setText(e.target.value)}
            />
            <span className="text-sm text-slate-700" aria-hidden="true">{REVIEW_TIME_WORDS.suffix}</span>
          </div>
          <p id={helpId} className={`text-xs text-pretty ${parsed === null ? "text-rose-700" : "text-slate-500"}`}>
            {parsed === null ? REVIEW_TIME_WORDS.invalid : REVIEW_TIME_WORDS.help}
          </p>
          {saveError ? <Note tone="error">{saveError}</Note> : null}
          {dirty ? (
            <div className="flex items-center gap-2">
              <Button type="submit" size="sm" disabled={parsed === null || busy} aria-busy={busy || undefined}>
                {busy ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
                {REVIEW_TIME_WORDS.save}
              </Button>
              {!busy ? (
                <Button type="button" size="sm" variant="ghost" onClick={() => setText(String(saved))}>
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

/**
 * "Document types": RFIs (always on) and Submittals (a switch for Admins, `manage_project`).
 * Turning Submittals on runs the server's read check first ("Checking ACC access..."); a refusal
 * is said in words. While the first read runs, its progress is said here (the header switch
 * waits for it). With Submittals on, PMs and Admins (`edit_settings`) pick NYA's company or role.
 * `onChanged()` re-reads the project (its `itemKinds` / `kinds`).
 */
export default function DocumentTypesSection({ api, project, canManage, canEditSettings, onChanged, onToast }) {
  const on = enabledKinds(project).includes(SUBMITTAL);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null); // the last enable answer
  const [confirmOff, setConfirmOff] = useState(false);
  const { reading, sourceName } = firstReadState(project, SUBMITTAL);
  const switchId = useId();

  const put = async (kinds) => {
    setBusy(true);
    setError("");
    try {
      const out = await api.put("/item-kinds", { kinds }, { timeoutMs: ITEM_KINDS_TIMEOUT_MS });
      const turnedOn = kinds.includes(SUBMITTAL);
      setResult(turnedOn ? out || {} : null);
      onToast?.(turnedOn ? (out?.syncQueued ? DOCUMENT_TYPE_WORDS.onQueued : DOCUMENT_TYPE_WORDS.on) : DOCUMENT_TYPE_WORDS.off, "success");
      await onChanged?.();
      return true;
    } catch (err) {
      setError(describeItemKindsError(err));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const change = (next) => {
    if (next) put([DEFAULT_KIND, SUBMITTAL]);
    else setConfirmOff(true);
  };

  return (
    <Section id="document-types" title="Document types" description={`What the project page lists. ${kindUi(DEFAULT_KIND).nounPlural} are always on.`}>
      <div className="flex flex-col gap-3">
        <div className="flex items-center justify-between gap-4 rounded-xl border border-slate-200 px-4 py-3">
          <span className="text-sm font-medium text-slate-800">{kindUi(DEFAULT_KIND).nounPlural}</span>
          <span className="text-sm text-slate-500">Always on</span>
        </div>
        <div className="flex flex-col gap-2 rounded-xl border border-slate-200 px-4 py-3">
          <div className="flex items-center justify-between gap-4">
            <label htmlFor={switchId} className="text-sm font-medium text-slate-800">
              Submittals
            </label>
            <div className="flex items-center gap-2">
              {busy ? (
                <span className="flex items-center gap-1.5 text-sm text-slate-500" role="status">
                  <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                  {on ? "Turning off..." : DOCUMENT_TYPE_WORDS.checking}
                </span>
              ) : null}
              <Switch id={switchId} checked={on} disabled={!canManage || busy} onCheckedChange={change} />
            </div>
          </div>
          {!canManage ? <p className="text-xs text-slate-500">Only an Admin can turn document types on or off.</p> : null}
          {error ? <Note tone="error">{error}</Note> : null}
          {on && result?.presetCreated === false ? <Note tone="warning">{DOCUMENT_TYPE_WORDS.presetMissing}</Note> : null}
          {on ? (
            <p className="text-sm text-pretty text-slate-600" role="status">
              {reading ? DOCUMENT_TYPE_WORDS.reading(sourceName) : DOCUMENT_TYPE_WORDS.ready}
            </p>
          ) : null}
        </div>
        {on && canEditSettings ? (
          <div className="flex flex-col">
            <NyaPartiesPicker api={api} companyKnown={result ? result.companyKnown !== false : null} onToast={onToast} />
            <NyaReviewTime api={api} onToast={onToast} />
          </div>
        ) : null}
      </div>
      <ConfirmDialog
        open={confirmOff}
        onOpenChange={setConfirmOff}
        title="Turn off submittals?"
        confirmLabel="Turn off"
        destructive
        busy={busy}
        onConfirm={async () => {
          await put([DEFAULT_KIND]); // a failure is said under the switch
          setConfirmOff(false);
        }}
      >
        <p>The submittals already read stay stored. The Submittals page, its sync and the header switch go away until an Admin turns them on again.</p>
      </ConfirmDialog>
    </Section>
  );
}
