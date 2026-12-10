import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Note, Section } from "@/components/setup/parts";
import NyaPartiesPreviewSheet from "@/components/setup/NyaPartiesPreviewSheet";
import { NYA_WORDS, answersByPeopleOn, describeNyaError, stableDocJson, todayIso } from "@/lib/nyaParties";

const PATH = "/settings/nya";

function pickKey(p) {
  return `${p.kind}:${p.id}`;
}

/**
 * "What counts as NYA" (PM, Admin; `edit_settings`): one setting shared by RFIs and
 * submittals: NYA's companies / roles (with their people) and people added by hand, on top of
 * the project's ACC login. Changes are applied only after a preview ("Review changes" ->
 * Apply). Names only: keys are sent back, never shown.
 */
export default function NyaPartiesSection({ api, onToast }) {
  const [state, setState] = useState(null);
  const [doc, setDoc] = useState(null);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [previewOpen, setPreviewOpen] = useState(false);

  const load = useCallback(async () => {
    setError("");
    try {
      const got = await api.get(PATH, { timeoutMs: 30000 });
      setState(got);
      setDoc(got.doc);
    } catch (err) {
      setError(describeNyaError(err));
    }
  }, [api]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the first read
    load();
  }, [load]);

  const dirty = useMemo(() => state && doc && stableDocJson(doc) !== stableDocJson(state.doc), [state, doc]);
  const picked = useMemo(() => new Set((doc?.picks || []).map(pickKey)), [doc]);
  const added = useMemo(() => new Set(doc?.people?.added || []), [doc]);
  const removed = useMemo(() => new Map((doc?.people?.removed || []).map((r) => [r.id, r.at])), [doc]);

  if (error) {
    return (
      <Section id="nya" title={NYA_WORDS.title} description={NYA_WORDS.lead}>
        <Note tone="error">{error}</Note>
        <Button variant="outline" size="sm" className="self-start" onClick={load}>Try again</Button>
      </Section>
    );
  }
  if (!state || !doc) {
    return (
      <Section id="nya" title={NYA_WORDS.title} description={NYA_WORDS.lead}>
        <p className="flex items-center gap-2 text-sm text-slate-600"><Loader2 className="size-4 animate-spin" aria-hidden /> Loading...</p>
      </Section>
    );
  }

  const names = Object.fromEntries((state.picks || []).map((p) => [p.key, p.name]));
  for (const o of state.options?.groups || []) names[o.key] = names[o.key] || o.name;
  const peopleNames = Object.fromEntries((state.options?.people || []).map((p) => [p.key, p.name]));
  for (const p of state.people || []) peopleNames[p.key] = peopleNames[p.key] || p.name;
  const how = Object.fromEntries((state.people || []).map((p) => [p.key, p.how]));

  const update = (fn) => setDoc((d) => fn(structuredClone(d)));
  const addPick = (o) =>
    update((d) => {
      const [kind, id] = [o.kind, o.key.slice(o.kind.length + 1)];
      d.picks.push(kind === "company" ? { kind, id, members: true } : { kind, id });
      d.names = { ...(d.names || {}), [o.key]: o.name };
      return d;
    });
  const removePick = (key) => update((d) => ({ ...d, picks: d.picks.filter((p) => pickKey(p) !== key) }));
  const setMembers = (key, on) =>
    update((d) => ({ ...d, picks: d.picks.map((p) => (pickKey(p) === key ? { ...p, members: on } : p)) }));
  const addPerson = (key) =>
    update((d) => {
      d.people.removed = d.people.removed.filter((r) => r.id !== key);
      if (!d.people.added.includes(key) && !how[key]) d.people.added.push(key);
      return d;
    });
  // Taking out keeps the person (pick, hand addition or company member) with a dated removal,
  // so RFIs and submittals from before that day still count; only a person added in this
  // unsaved edit is simply dropped (they never counted).
  const saved = new Set([
    ...(state.doc?.people?.added || []),
    ...(state.doc?.picks || []).filter((p) => p.kind === "user").map((p) => p.id),
  ]);
  const takeOut = (key) =>
    update((d) => {
      if (!saved.has(key) && !how[key]) {
        d.people.added = d.people.added.filter((u) => u !== key);
        return d;
      }
      if (!d.people.removed.some((r) => r.id === key)) d.people.removed.push({ id: key, at: todayIso() });
      return d;
    });

  // "Answers by any NYA person": kept in the doc only when on
  const setAnswers = (on) =>
    update((d) => {
      if (on) d.answersByPeople = true;
      else delete d.answersByPeople;
      return d;
    });
  const answersBefore = answersByPeopleOn(state.doc);
  const answersNow = answersByPeopleOn(doc);
  const answersChange = answersBefore === answersNow ? null : answersNow ? "on" : "off";

  const q = query.trim().toLowerCase();
  const groupMatches = q
    ? (state.options?.groups || []).filter((o) => !picked.has(o.key) && o.name.toLowerCase().includes(q)).slice(0, 8)
    : [];
  const personMatches = q
    ? (state.options?.people || [])
        .filter((p) => !added.has(p.key) && `${p.name} ${p.company}`.toLowerCase().includes(q))
        .slice(0, 8)
    : [];
  const people = (state.people || []).filter((p) => !p.takenOutOn || removed.has(p.key));
  const extra = [...added].filter((k) => !people.some((p) => p.key === k));

  return (
    <Section id="nya" title={NYA_WORDS.title} description={NYA_WORDS.lead}>
      <p className="text-sm text-slate-700">
        {NYA_WORDS.login(state.connection)}
      </p>

      <div className="flex flex-col gap-2">
        <h4 className="text-sm font-medium text-slate-900">Companies and roles</h4>
        {doc.picks.filter((p) => p.kind !== "user").length === 0 ? (
          <p className="text-sm text-slate-600">{NYA_WORDS.noPicks}</p>
        ) : (
          <ul className="flex flex-col divide-y divide-slate-100 rounded-md border border-slate-200">
            {doc.picks.filter((p) => p.kind !== "user").map((p) => {
              const key = pickKey(p);
              return (
                <li key={key} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
                  <span className="min-w-0 flex-1 font-medium text-slate-900">
                    {names[key] || NYA_WORDS.unnamed(p.kind)}
                    <span className="ml-2 font-normal text-slate-500">{p.kind === "company" ? "Company" : "Role"}</span>
                  </span>
                  {p.kind === "company" ? (
                    <label className="flex items-center gap-2 text-slate-700">
                      <Switch checked={p.members !== false} onCheckedChange={(on) => setMembers(key, on)} aria-label={`Include the people of ${names[key] || "this company"}`} />
                      Include its people
                    </label>
                  ) : null}
                  <Button variant="ghost" size="sm" onClick={() => removePick(key)}>Remove</Button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <h4 className="text-sm font-medium text-slate-900">People</h4>
        {people.length === 0 && extra.length === 0 ? (
          <p className="text-sm text-slate-600">{NYA_WORDS.noPeople}</p>
        ) : (
          <ul className="flex flex-col divide-y divide-slate-100 rounded-md border border-slate-200">
            {[...people.map((p) => p.key), ...extra].map((key) => {
              const out = removed.has(key);
              const words = added.has(key) ? "Added by hand" : how[key] || "Added by hand";
              return (
                <li key={key} className="flex items-center gap-3 px-3 py-2 text-sm">
                  <span className={`min-w-0 flex-1 ${out ? "text-slate-500 line-through" : "text-slate-900"}`}>{peopleNames[key] || "Unnamed person"}</span>
                  <span className="text-slate-500">{out ? NYA_WORDS.takenOut(removed.get(key)) : words}</span>
                  {out ? (
                    <Button variant="ghost" size="sm" onClick={() => addPerson(key)}>Add back</Button>
                  ) : (
                    <Button variant="ghost" size="sm" onClick={() => takeOut(key)}>Take out</Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <label className="text-sm font-medium text-slate-900" htmlFor="nya-add">Add a company, role or person</label>
        <Input id="nya-add" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Type a name" autoComplete="off" />
        {q && groupMatches.length + personMatches.length === 0 ? <p className="text-sm text-slate-600">No one by that name yet.</p> : null}
        {groupMatches.length + personMatches.length > 0 ? (
          <ul className="flex flex-col rounded-md border border-slate-200">
            {groupMatches.map((o) => (
              <li key={o.key}>
                <button type="button" className="w-full px-3 py-2 text-left text-sm hover:bg-slate-50" onClick={() => { addPick(o); setQuery(""); }}>
                  {o.name} <span className="text-slate-500">{o.kind === "company" ? "Company" : "Role"}</span>
                </button>
              </li>
            ))}
            {personMatches.map((p) => (
              <li key={p.key}>
                <button type="button" className="w-full px-3 py-2 text-left text-sm hover:bg-slate-50" onClick={() => { addPerson(p.key); setQuery(""); }}>
                  {p.name} {p.company ? <span className="text-slate-500">{p.company}</span> : null}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>

      <div className="flex items-start gap-3">
        <Switch
          id="nya-answers"
          className="mt-0.5"
          checked={answersNow}
          onCheckedChange={setAnswers}
          aria-describedby="nya-answers-help"
        />
        <div className="flex min-w-0 flex-col gap-0.5">
          <label htmlFor="nya-answers" className="text-sm font-medium text-slate-900">{NYA_WORDS.answersLabel}</label>
          <p id="nya-answers-help" className="text-sm text-slate-600">{NYA_WORDS.answersHelp}</p>
        </div>
      </div>

      <Note tone="info">{state.note}</Note>

      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={() => setPreviewOpen(true)} disabled={!dirty && state.saved}>Review changes</Button>
        {dirty ? <Button variant="ghost" onClick={() => setDoc(state.doc)}>Discard</Button> : null}
      </div>

      <NyaPartiesPreviewSheet
        open={previewOpen}
        onOpenChange={setPreviewOpen}
        api={api}
        doc={doc}
        version={state.version}
        answers={answersChange}
        onApplied={(out) => {
          setPreviewOpen(false);
          if (out?.setting) {
            setState(out.setting);
            setDoc(out.setting.doc);
          } else load();
          onToast?.(NYA_WORDS.applied);
        }}
      />
    </Section>
  );
}
