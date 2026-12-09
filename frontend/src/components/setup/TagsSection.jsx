import React, { useEffect, useId, useMemo, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import SettingsFrame from "@/components/setup/SettingsFrame";
import { ConfirmDialog } from "@/components/setup/parts";
import { MOVES_CONFIRM, MOVES_HELP, moveGroups, movedToastText, movesTitle } from "@/lib/tagMoves";
import useSettingsDoc from "@/components/setup/useSettingsDoc";
import {
  MAX_TAG_SETS,
  PARSE_DELAY_MS,
  assignTagSetIds,
  misspellingsFromText,
  misspellingsToText,
  newTagSet,
  parseBoxText,
  settingsErrorText,
  tagSetErrors,
  tagSetsOf,
  tagSetsProblem,
  withTagSets,
} from "@/lib/conditionsSetup";
import { cn } from "@/lib/utils";

const fieldClass = "h-9 border-slate-300 bg-white text-sm shadow-sm";

function Labeled({ label, error, children, className }) {
  const id = useId();
  return (
    <div className={cn("flex min-w-0 flex-col gap-1", className)}>
      <label htmlFor={id} className="text-xs font-medium text-slate-600">
        {label}
      </label>
      {React.cloneElement(children, { id, "aria-invalid": error ? true : undefined })}
      {error ? <p className="text-xs text-rose-700">{error}</p> : null}
    </div>
  );
}

/** Type text, see which tags this set finds (POST /conditions/tags/parse, 400 ms after typing stops). */
function ParseBox({ api, tagSetId }) {
  const [text, setText] = useState("");
  const [reply, setReply] = useState({ key: "", findings: null, error: "" });
  const trimmed = text.trim();
  const key = tagSetId && trimmed ? `${tagSetId}\u0000${trimmed}` : "";

  useEffect(() => {
    if (!key) return undefined;
    const ctrl = new AbortController();
    const timer = setTimeout(() => {
      api
        .post("/conditions/tags/parse", { tagSet: tagSetId, text: trimmed }, { signal: ctrl.signal })
        .then((r) => setReply({ key, findings: r?.findings ?? [], error: "" }))
        .catch((err) => {
          if (err?.name !== "AbortError") setReply({ key, findings: null, error: settingsErrorText(err) });
        });
    }, PARSE_DELAY_MS);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [api, key, tagSetId, trimmed]);

  const current = reply.key === key ? reply : { findings: null, error: "" };
  const lines = parseBoxText(text, !!tagSetId, current.findings);
  return (
    <div className="flex flex-col gap-2 rounded-xl border border-slate-200 bg-slate-50/70 px-4 py-3">
      <Labeled label="Try the saved tag set on some text">
        <Input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="e.g. INC2/INC.3 slab penetrations"
          className={fieldClass}
          disabled={!tagSetId}
        />
      </Labeled>
      <div aria-live="polite" className="text-sm text-slate-700">
        {current.error ? (
          <p className="text-rose-800">{current.error}</p>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {lines.map((line, i) => (
              <li key={i} className={cn("tabular-nums", !tagSetId || !trimmed ? "text-slate-500" : "")}>
                {line}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function TagSetCard({ api, set, saved, editable, onChange, onRemove }) {
  const errors = tagSetErrors(set);
  const setValues = (part) => (e) => {
    const n = e.target.value === "" ? NaN : Number(e.target.value);
    onChange({ ...set, values: { ...set.values, [part]: n } });
  };
  const num = (v) => (Number.isFinite(v) ? v : "");
  return (
    <li className="flex flex-col gap-4 rounded-xl border border-slate-200 px-4 py-4">
      <div className="flex items-start justify-between gap-3">
        <h4 className="text-sm font-semibold text-slate-900">{set.name.trim() || "New tag set"}</h4>
        {editable ? (
          <Button variant="ghost" size="sm" onClick={onRemove} aria-label={`Remove ${set.name.trim() || "this tag set"}`}>
            <Trash2 aria-hidden="true" />
            Remove
          </Button>
        ) : null}
      </div>
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_8rem_6rem_6rem]">
        <Labeled label="Name" error={editable ? errors.name : null}>
          <Input value={set.name} onChange={(e) => onChange({ ...set, name: e.target.value })} className={fieldClass} readOnly={!editable} />
        </Labeled>
        <Labeled label="Tag word" error={editable ? errors.word : null}>
          <Input value={set.word} onChange={(e) => onChange({ ...set, word: e.target.value })} className={fieldClass} readOnly={!editable} />
        </Labeled>
        <Labeled label="From">
          <Input type="number" inputMode="numeric" value={num(set.values.from)} onChange={setValues("from")} className={fieldClass} readOnly={!editable} />
        </Labeled>
        <Labeled label="To">
          <Input type="number" inputMode="numeric" value={num(set.values.to)} onChange={setValues("to")} className={fieldClass} readOnly={!editable} />
        </Labeled>
      </div>
      {editable && errors.values ? <p className="-mt-2 text-xs text-rose-700">{errors.values}</p> : null}
      <Labeled label="Misspellings (one per line)" error={editable ? errors.misspellings : null}>
        <textarea
          rows={3}
          value={misspellingsToText(set.misspellings)}
          onChange={(e) => onChange({ ...set, misspellings: misspellingsFromText(e.target.value) })}
          readOnly={!editable}
          className="min-h-[4.5rem] w-full resize-y rounded-md border border-slate-300 bg-white px-3 py-2 text-sm shadow-sm focus:border-sky-600 focus:outline-none focus:ring-2 focus:ring-sky-600/30"
        />
      </Labeled>
      <ParseBox api={api} tagSetId={saved ? set.id : null} />
    </li>
  );
}

/** Setup → Tags: the word, value range and misspellings behind "has tag" filters. */
export default function TagsSection({ api, canEdit, context, onToast }) {
  const settings = useSettingsDoc(api, "tags");
  const [draft, setDraft] = useState(null); // null = untouched
  const savedSets = useMemo(() => tagSetsOf(settings.doc?.value), [settings.doc]);
  const sets = draft ?? savedSets;
  const dirty = draft !== null && JSON.stringify(draft) !== JSON.stringify(savedSets);
  const savedIds = useMemo(() => new Set(savedSets.map((s) => s.id)), [savedSets]);
  const problem = useMemo(() => tagSetsProblem(sets), [sets]);

  const update = (index, next) => setDraft(sets.map((s, i) => (i === index ? next : s)));
  const [pending, setPending] = useState(null); // {body, value, error}: a save waiting on its confirm
  const [confirming, setConfirming] = useState(false);

  const confirmMoves = async () => {
    if (!pending) return;
    setConfirming(true);
    let moved = null;
    const failure = await settings.save(pending.value, { confirm: true, onSaved: (r) => (moved = r?.moved) });
    setConfirming(false);
    if (!failure) {
      setPending(null);
      setDraft(null);
      onToast?.(movedToastText(moved), "success");
    } else if (failure.pending) {
      setPending({ ...pending, body: failure.pending, error: "" }); // the moves changed meanwhile
    } else if (failure.stale) {
      setPending(null);
      setDraft(null);
      onToast?.(failure.message, "error");
    } else {
      setPending({ ...pending, error: failure.message });
    }
  };

  return (
    <>
    <ConfirmDialog
      open={!!pending}
      onOpenChange={(open) => !open && setPending(null)}
      title={pending ? movesTitle(pending.body) : ""}
      confirmLabel={confirming ? "Saving…" : MOVES_CONFIRM}
      busy={confirming}
      onConfirm={confirmMoves}
    >
      <p>{MOVES_HELP}</p>
      <div className="max-h-72 space-y-3 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
        {(pending ? moveGroups(pending.body) : []).map((g) => (
          <section key={g.view} aria-label={g.view}>
            <h4 className="text-sm font-semibold text-slate-900">
              {g.view} <span className="font-normal text-slate-500">({g.count})</span>
            </h4>
            <ul className="mt-1 space-y-0.5 text-sm text-slate-700 tabular-nums">
              {g.lines.map((line) => (
                <li key={line}>{line}</li>
              ))}
              {g.more ? <li className="text-slate-500">and {g.more.toLocaleString("en-US")} more</li> : null}
            </ul>
          </section>
        ))}
      </div>
      {pending?.error ? <p role="alert" className="text-rose-700">{pending.error}</p> : null}
    </ConfirmDialog>
    <SettingsFrame
      title="Tags"
      description="A tag set teaches the app to read a label such as “INC 3” (a word, a number range and common misspellings) in titles and fields. View rules use it, e.g. “title has tag INC 3”; views are the saved lists people open. A project without such labels needs no tag set."
      context={context}
      settings={settings}
      canEdit={canEdit}
      dirty={dirty}
      problem={problem}
      onSave={async () => {
        const value = withTagSets(settings.doc?.value, assignTagSetIds(sets, savedSets));
        let moved = null;
        const failure = await settings.save(value, { onSaved: (r) => (moved = r?.moved) });
        if (failure?.pending) {
          // the dialog says what would move; nothing is saved until Confirm
          setPending({ body: failure.pending, value, error: "" });
          return { message: "", stale: false };
        }
        if (failure) return failure;
        setDraft(null);
        return { saved: true, toast: movedToastText(moved) };
      }}
      onDiscard={() => setDraft(null)}
      onToast={onToast}
    >
      {(editable) => (
        <>
          {sets.length === 0 ? <p className="text-sm text-slate-500">No tag sets yet.</p> : null}
          <ul className="flex flex-col gap-3">
            {sets.map((set, i) => (
              <TagSetCard
                key={set.id ?? `new-${i}`}
                api={api}
                set={set}
                saved={!!set.id && savedIds.has(set.id)}
                editable={editable}
                onChange={(next) => update(i, next)}
                onRemove={() => setDraft(sets.filter((_, j) => j !== i))}
              />
            ))}
          </ul>
          {editable ? (
            <div>
              <Button variant="outline" disabled={sets.length >= MAX_TAG_SETS} onClick={() => setDraft([...sets, newTagSet()])}>
                <Plus aria-hidden="true" />
                Add a tag set
              </Button>
            </div>
          ) : null}
        </>
      )}
    </SettingsFrame>
    </>
  );
}
