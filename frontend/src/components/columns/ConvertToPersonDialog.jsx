import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Loader2, RefreshCw, Search, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import ProblemNote from "@/components/columns/ProblemNote";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import { addProjectPerson, convertColumnsToPerson, peopleCandidates } from "@/lib/api";
import {
  NOT_CONVERTED_HELP, PART_WORDS, RESULT_WORDS, STALE_PREVIEW, WHOLE_PROJECT, addPersonErrorText, convertErrorText,
  convertSentence, dialogTitle, doneSentence, looksLikeInitials, notConvertedCount, previewSentences, sourcesSentence,
} from "@/lib/convertToPerson";
import { cn } from "@/lib/utils";

const TIMEOUT_MS = 30000;

/*
 * "Convert to Person column…" for a Text NYA column: every same-name Text column of the project
 * (`sources`, from `sameNameTextColumns`) becomes one project-wide Person column. Opening runs
 * the preview (writes nothing); Convert sends the preview's `valuesHash`, so a value edited
 * meanwhile re-runs the preview instead of converting what nobody saw. Unmatched initials can
 * be added as outside people, or found in the NYA list, then previewed again.
 *
 *   name          the picked column's name (shown until the preview answers the server's)
 *   sources       [{id, name, version, viewName}] the same-name Text columns, all of them
 *   onConverted   ({column, sources}) after the conversion (merge into the field source)
 *   onOpenArchived  open Project setup's archived columns (null: not offered)
 */
export default function ConvertToPersonDialog({ open, onOpenChange, ...props }) {
  const returnFocus = useReturnFocus(props.focusFallbacks);
  const [busy, setBusy] = useState(false);
  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      {open ? (
        <DialogContent className="max-h-[90dvh] max-w-2xl gap-0 overflow-y-auto rounded-2xl border-slate-200 bg-white p-0" {...returnFocus}>
          <ConvertBody {...props} setBusy={setBusy} onClose={() => onOpenChange(false)} />
        </DialogContent>
      ) : null}
    </Dialog>
  );
}

function ConvertBody({ api, name: picked, sources, onConverted, onOpenArchived, setBusy, onClose }) {
  const [preview, setPreview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [converting, setConverting] = useState(false);
  const [problem, setProblem] = useState(null); // {text}
  const [note, setNote] = useState("");
  const [done, setDone] = useState(null); // the conversion's answer
  const convertDescId = useId();
  // the server's name (the first source's: project scope, else the oldest), else the picked one
  const name = done?.name ?? preview?.name ?? picked ?? sources[0]?.name ?? "";
  const seq = useRef(0);

  const body = useCallback(
    (extra = {}) => ({
      columnIds: sources.map((c) => c.id),
      versions: Object.fromEntries(sources.map((c) => [c.id, c.version])),
      ...extra,
    }),
    [sources]
  );

  // the request and its reply only (state set in the continuation); runPreview shows loading first
  const fetchPreview = useCallback(() => {
    const mine = ++seq.current;
    return convertColumnsToPerson(api, body(), { timeoutMs: TIMEOUT_MS })
      .then(
        (out) => {
          if (mine === seq.current) setPreview(out);
        },
        (err) => {
          if (mine === seq.current) {
            setPreview(null);
            setProblem({ text: convertErrorText(err) });
          }
        }
      )
      .finally(() => {
        if (mine === seq.current) setLoading(false);
      });
  }, [api, body]);
  const runPreview = useCallback(() => {
    setLoading(true);
    setProblem(null);
    return fetchPreview();
  }, [fetchPreview]);

  // new sources: back to loading during render (state starts there), then the effect fetches
  const [previewFor, setPreviewFor] = useState({ api, body });
  if (previewFor.api !== api || previewFor.body !== body) {
    setPreviewFor({ api, body });
    setLoading(true);
    setProblem(null);
  }
  useEffect(() => {
    fetchPreview();
  }, [fetchPreview]);

  const convert = async () => {
    if (!preview?.valuesHash || converting) return;
    setConverting(true);
    setBusy(true);
    setProblem(null);
    setNote("");
    try {
      const out = await convertColumnsToPerson(api, body({ valuesHash: preview.valuesHash, confirm: true }), { timeoutMs: TIMEOUT_MS });
      setDone(out);
      onConverted?.({ column: out.column, sources });
    } catch (err) {
      if (err?.body?.error === "stale_preview") {
        setNote(STALE_PREVIEW);
        await runPreview();
      } else {
        setProblem({ text: convertErrorText(err) });
      }
    } finally {
      setConverting(false);
      setBusy(false);
    }
  };

  if (done) return <DoneState name={name} done={done} onOpenArchived={onOpenArchived} onClose={onClose} />;

  const counts = preview?.counts;
  const canConvert = !!preview?.valuesHash && !loading && !converting;

  return (
    <div>
      <DialogHeader className="border-b border-slate-100 px-6 pb-4 pt-5 text-left">
        <DialogTitle className="text-base">{dialogTitle(name)}</DialogTitle>
        <DialogDescription className="text-pretty text-slate-600">{sourcesSentence(name, sources)}</DialogDescription>
      </DialogHeader>

      <div className="flex flex-col gap-5 px-6 py-5">
        <ul aria-label="Columns converted together" className="flex flex-wrap gap-1.5">
          {sources.map((s) => {
            const values = preview?.sources?.find((p) => (p.viewName ?? null) === (s.viewName ?? null))?.values;
            return (
              <li key={s.id} className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs text-slate-700">
                <span className="font-medium text-slate-900">{s.viewName ?? WHOLE_PROJECT}</span>
                {typeof values === "number" ? <span className="tabular-nums"> · {values.toLocaleString()} {values === 1 ? "value" : "values"}</span> : null}
              </li>
            );
          })}
        </ul>

        <div aria-live="polite" aria-busy={loading || undefined} className="space-y-3">
          {note ? <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-pretty text-amber-900">{note}</p> : null}
          {loading ? (
            <p className="flex items-center gap-2 text-sm text-slate-600">
              <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
              Matching the texts to the project's people…
            </p>
          ) : preview ? (
            <div className="space-y-1 text-sm text-slate-800">
              {previewSentences(preview).map((line) => (
                <p key={line} className="text-pretty">{line}</p>
              ))}
            </div>
          ) : null}
        </div>

        {preview && !loading && preview.unmatchedTexts?.length ? (
          <UnmatchedList api={api} items={preview.unmatchedTexts} onAdded={runPreview} />
        ) : null}

        {preview && !loading && preview.rows?.length ? <RowsTable rows={preview.rows} more={preview.rowsMore} /> : null}

        <ProblemNote problem={problem} />

        {!loading ? (
          <div>
            <Button type="button" variant="outline" size="sm" onClick={runPreview} disabled={converting}>
              <RefreshCw aria-hidden="true" />
              Preview again
            </Button>
          </div>
        ) : null}
      </div>

      <DialogFooter className="flex-col gap-3 border-t border-slate-100 px-6 py-4 sm:flex-col sm:space-x-0">
        {counts ? <p id={convertDescId} className="text-sm text-pretty text-slate-600">{convertSentence(name, counts)}</p> : null}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose} disabled={converting}>Cancel</Button>
          <Button type="button" onClick={convert} disabled={!canConvert} aria-busy={converting || undefined} aria-describedby={counts ? convertDescId : undefined}>
            {converting ? "Converting…" : "Convert"}
          </Button>
        </div>
      </DialogFooter>
    </div>
  );
}

function Texts({ texts }) {
  return (
    <ul className="space-y-0.5">
      {(texts || []).map((t, i) => (
        <li key={`${t.viewName}-${i}`}>
          <span className="text-slate-500">{t.viewName ?? WHOLE_PROJECT}:</span> <span className="text-slate-900">{t.text}</span>
        </li>
      ))}
    </ul>
  );
}

function why(row) {
  const parts = (row.failedParts || []).map((p) => `${p.text} ${PART_WORDS[p.result] ?? PART_WORDS.unmatched}`);
  return parts.length && row.result !== "too_many" ? parts.join("; ") : RESULT_WORDS[row.result] ?? "";
}

function RowsTable({ rows, more = 0 }) {
  return (
    <section className="space-y-2" aria-label="RFIs that get no Person value">
      <h3 className="text-xs font-semibold text-slate-600">Not converted ({(rows.length + more).toLocaleString()})</h3>
      <div className="max-h-64 overflow-auto rounded-lg border border-slate-200">
        <table className="w-full text-left text-sm">
          <thead className="sticky top-0 bg-slate-50 text-xs text-slate-600">
            <tr>
              <th scope="col" className="px-3 py-2 font-semibold">RFI</th>
              <th scope="col" className="px-3 py-2 font-semibold">Text</th>
              <th scope="col" className="px-3 py-2 font-semibold">Why</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={`${row.rfiNumber}-${i}`} className="border-t border-slate-100 align-top">
                <td className="whitespace-nowrap px-3 py-2 tabular-nums text-slate-900">{row.rfiNumber || "No number"}</td>
                <td className="px-3 py-2"><Texts texts={row.texts} /></td>
                <td className="px-3 py-2 text-slate-700">{why(row)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {more ? <p className="text-xs text-slate-500">And {more.toLocaleString()} more, listed in the audit log after the conversion.</p> : null}
    </section>
  );
}

function UnmatchedList({ api, items, onAdded }) {
  const [open, setOpen] = useState(null); // {text, mode: "outside" | "staff"}
  return (
    <section className="space-y-2" aria-label="Texts that match nobody">
      <h3 className="text-xs font-semibold text-slate-600">Match nobody yet</h3>
      <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
        {items.map((u) => {
          const isOpen = open?.text === u.text;
          return (
            <li key={u.text} className="px-3 py-2">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                <span className="min-w-0 flex-1 text-sm">
                  <span className="font-medium text-slate-900">{u.text}</span>
                  <span className="tabular-nums text-slate-500"> · {u.count.toLocaleString()} {u.count === 1 ? "value" : "values"}</span>
                </span>
                <Button type="button" variant="ghost" size="sm" onClick={() => setOpen({ text: u.text, mode: "outside" })} aria-expanded={isOpen && open.mode === "outside"}>
                  <UserPlus aria-hidden="true" />
                  Add as outside person…
                </Button>
                {looksLikeInitials(u) ? (
                  <Button type="button" variant="ghost" size="sm" onClick={() => setOpen({ text: u.text, mode: "staff" })} aria-expanded={isOpen && open.mode === "staff"}>
                    <Search aria-hidden="true" />
                    Find in the NYA list…
                  </Button>
                ) : null}
              </div>
              {isOpen ? (
                open.mode === "outside" ? (
                  <OutsideForm api={api} text={u.text} onCancel={() => setOpen(null)} onAdded={() => { setOpen(null); onAdded(); }} />
                ) : (
                  <StaffFind api={api} text={u.text} onCancel={() => setOpen(null)} onAdded={() => { setOpen(null); onAdded(); }} />
                )
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function OutsideForm({ api, text, onCancel, onAdded }) {
  const ids = { name: useId(), company: useId(), initials: useId() };
  const typedInitials = /^[A-Za-z]{1,4}$/.test(text);
  const [name, setName] = useState(typedInitials ? "" : text);
  const [company, setCompany] = useState("");
  const [initials, setInitials] = useState(typedInitials ? text.toUpperCase() : "");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);
  const submit = async (e) => {
    e.preventDefault();
    if (!name.trim() || busy) return;
    setBusy(true);
    setProblem(null);
    try {
      await addProjectPerson(api, { kind: "outside_person", name: name.trim(), company: company.trim() || null, initials: initials.trim() || null }, { timeoutMs: TIMEOUT_MS });
      onAdded();
    } catch (err) {
      setProblem({ text: addPersonErrorText(err) });
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} noValidate className="mt-2 grid gap-2 rounded-lg bg-slate-50 p-3 sm:grid-cols-[1fr_1fr_6rem]">
      <div className="space-y-1">
        <Label htmlFor={ids.name} className="text-xs font-semibold text-slate-600">Name</Label>
        <Input id={ids.name} value={name} onChange={(e) => setName(e.target.value)} autoFocus className="h-8 bg-white" />
      </div>
      <div className="space-y-1">
        <Label htmlFor={ids.company} className="text-xs font-semibold text-slate-600">Company (optional)</Label>
        <Input id={ids.company} value={company} onChange={(e) => setCompany(e.target.value)} className="h-8 bg-white" />
      </div>
      <div className="space-y-1">
        <Label htmlFor={ids.initials} className="text-xs font-semibold text-slate-600">Initials</Label>
        <Input id={ids.initials} value={initials} maxLength={4} onChange={(e) => setInitials(e.target.value)} className="h-8 bg-white uppercase" />
      </div>
      <div className="flex flex-wrap items-center gap-2 sm:col-span-3">
        <Button type="submit" size="sm" disabled={busy || !name.trim()} aria-busy={busy || undefined}>{busy ? "Adding…" : "Add and preview again"}</Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel} disabled={busy}>Cancel</Button>
      </div>
      <div className="sm:col-span-3"><ProblemNote problem={problem} /></div>
    </form>
  );
}

function StaffFind({ api, text, onCancel, onAdded }) {
  const queryId = useId();
  const [q, setQ] = useState(text);
  const [found, setFound] = useState(null); // {kept, new, truncated} | null
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);

  useEffect(() => {
    let live = true;
    const t = setTimeout(() => {
      peopleCandidates(api, q, { timeoutMs: TIMEOUT_MS })
        .then((out) => live && setFound(out))
        .catch(() => live && setProblem({ text: "Couldn't search the NYA list — please try again." }));
    }, 200);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [api, q]);

  const add = async (person) => {
    setBusy(true);
    setProblem(null);
    try {
      await addProjectPerson(api, { kind: "staff", firmPersonId: person.firmPersonId, role: "staff", reactivate: person.onProject === "inactive" }, { timeoutMs: TIMEOUT_MS });
      onAdded();
    } catch (err) {
      setProblem({ text: addPersonErrorText(err) });
      setBusy(false);
    }
  };

  const people = [...(found?.kept || []), ...(found?.new || [])];
  return (
    <div className="mt-2 space-y-2 rounded-lg bg-slate-50 p-3">
      <div className="space-y-1">
        <Label htmlFor={queryId} className="text-xs font-semibold text-slate-600">Search the NYA list</Label>
        <Input id={queryId} value={q} onChange={(e) => setQ(e.target.value)} autoFocus className="h-8 bg-white" />
      </div>
      {found && !people.length ? <p className="text-sm text-slate-600">Nobody in the NYA list matches “{q}”.</p> : null}
      {people.length ? (
        <ul className="max-h-48 space-y-1 overflow-auto" aria-label="NYA staff">
          {people.map((p) => (
            <li key={p.firmPersonId} className="flex items-center gap-3 rounded-md bg-white px-2.5 py-1.5 text-sm">
              <span className="min-w-0 flex-1">
                <span className="font-medium text-slate-900">{p.name || "Name not set"}</span>
                {p.initials ? <span className="text-slate-500"> ({p.initials})</span> : null}
                {p.jobTitle ? <span className="block truncate text-xs text-slate-500">{p.jobTitle}</span> : null}
              </span>
              <Button type="button" size="sm" variant="outline" onClick={() => add(p)} disabled={busy}>
                {p.onProject === "inactive" ? "Make active and add" : "Add to project"}
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
      <div className="flex items-center gap-2">
        <Button type="button" size="sm" variant="ghost" onClick={onCancel} disabled={busy}>Cancel</Button>
      </div>
      <ProblemNote problem={problem} />
    </div>
  );
}

function DoneState({ name, done, onOpenArchived, onClose }) {
  const left = notConvertedCount(done.counts);
  return (
    <div>
      <DialogHeader className="border-b border-slate-100 px-6 pb-4 pt-5 text-left">
        <DialogTitle className="text-base">“{name}” converted</DialogTitle>
        <DialogDescription className="text-pretty text-slate-600">{doneSentence(name, done.counts)}</DialogDescription>
      </DialogHeader>
      <div className="flex flex-col gap-4 px-6 py-5">
        {left ? (
          <>
            {done.rows?.length ? <RowsTable rows={done.rows} more={done.rowsMore} /> : null}
            <p className="text-sm text-pretty text-slate-600">{NOT_CONVERTED_HELP}</p>
          </>
        ) : (
          <p className="text-sm text-slate-700">Every RFI with a text got its team.</p>
        )}
      </div>
      <DialogFooter className={cn("gap-2 border-t border-slate-100 px-6 py-4", onOpenArchived && left ? "sm:justify-between" : "")}>
        {onOpenArchived && left ? (
          <Button type="button" variant="outline" onClick={onOpenArchived}>Open archived Text columns</Button>
        ) : null}
        <Button type="button" onClick={onClose}>Done</Button>
      </DialogFooter>
    </div>
  );
}
