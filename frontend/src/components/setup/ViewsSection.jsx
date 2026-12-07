import React, { useCallback, useEffect, useId, useState } from "react";
import { ArrowRight, ListChecks } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Note, Section } from "@/components/setup/parts";
import {
  DEFAULT_FORM,
  NO_VIEWS_TEXT,
  VIEWS_DESCRIPTION,
  VIEWS_TITLE,
  createdToast,
  describeRebuildError,
  describeStarterError,
  firstSyncDone,
  incrementRulesNotice,
  legacyModeNote,
  rebuiltToast,
  sharedViewRows,
  starterCards,
  starterRequest,
  tagSetSlug,
  validateStarterForm,
} from "@/lib/starterViews";
import { cn } from "@/lib/utils";

const TIMEOUT_MS = 15000;
const fieldClass = "h-9 border-slate-300 bg-white text-sm shadow-sm";
const selectClass =
  "h-9 w-full rounded-md border border-slate-300 bg-white px-2.5 text-sm text-slate-800 shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 disabled:opacity-50";

function Field({ label, children, className }) {
  const id = useId();
  return (
    <div className={cn("flex min-w-0 flex-col gap-1", className)}>
      <label htmlFor={id} className="text-xs font-medium text-slate-600">
        {label}
      </label>
      {React.cloneElement(children, { id })}
    </div>
  );
}

/** The increments card's inputs: a saved tag set, or a word and a range for a new one. */
function IncrementForm({ card, form, setForm, disabled }) {
  const warnId = useId();
  return (
    <div className="flex flex-col gap-3">
      {card.form === "select" ? (
        <Field label="Tag set">
          <select
            className={selectClass}
            value={form.tagSetId}
            onChange={(e) => setForm((f) => ({ ...f, tagSetId: e.target.value }))}
            disabled={disabled}
          >
            {card.tagSetOptions.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </Field>
      ) : (
        <div className="grid grid-cols-[minmax(0,1fr)_4.5rem_4.5rem] gap-2">
          <Field label="Word">
            <Input
              value={form.word}
              onChange={(e) => setForm((f) => ({ ...f, word: e.target.value }))}
              className={fieldClass}
              disabled={disabled}
              autoComplete="off"
            />
          </Field>
          <Field label="From">
            <Input
              value={form.from}
              inputMode="numeric"
              onChange={(e) => setForm((f) => ({ ...f, from: e.target.value }))}
              className={cn(fieldClass, "tabular-nums")}
              disabled={disabled}
            />
          </Field>
          <Field label="To">
            <Input
              value={form.to}
              inputMode="numeric"
              onChange={(e) => setForm((f) => ({ ...f, to: e.target.value }))}
              className={cn(fieldClass, "tabular-nums")}
              disabled={disabled}
            />
          </Field>
        </div>
      )}
      <div className="flex flex-col gap-1">
        <label className="flex items-start gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 shrink-0 rounded border-slate-300 accent-sky-700"
            checked={form.withAll}
            onChange={(e) => setForm((f) => ({ ...f, withAll: e.target.checked }))}
            disabled={disabled}
            aria-describedby={card.warning ? warnId : undefined}
          />
          <span className="text-pretty">{card.allLabel}</span>
        </label>
        {card.warning ? (
          <p id={warnId} className="pl-6 text-xs text-amber-800">
            {card.warning}
          </p>
        ) : null}
      </div>
    </div>
  );
}

/** One starter preset: what you get, its inputs, its own errors and its button. */
function StarterCard({ card, busy, otherBusy, error, onCreate, onConfirmWithout, form, setForm }) {
  const disabled = card.disabled || otherBusy || busy;
  return (
    <div
      className={cn(
        "flex min-w-0 flex-col gap-3 rounded-xl border px-4 py-4",
        card.disabled ? "border-slate-200 bg-slate-50/70" : "border-slate-200 bg-white"
      )}
    >
      <div>
        <h4 className={cn("text-sm font-semibold", card.disabled ? "text-slate-500" : "text-slate-900")}>{card.title}</h4>
        <p className="mt-1 text-sm text-pretty text-slate-500">{card.text}</p>
      </div>
      {card.key === "increments" ? <IncrementForm card={card} form={form} setForm={setForm} disabled={disabled} /> : null}
      {card.disabledText ? <p className="text-sm text-slate-600">{card.disabledText}</p> : null}
      {error ? (
        <Note tone={error.action === "withoutField" ? "warning" : "error"}>
          <p>{error.message}</p>
          {error.action === "withoutField" ? (
            <Button type="button" variant="outline" size="sm" className="mt-2" onClick={onConfirmWithout} disabled={otherBusy || busy}>
              {error.actionLabel}
            </Button>
          ) : null}
        </Note>
      ) : null}
      <div className="mt-auto pt-1">
        <Button type="button" onClick={onCreate} disabled={disabled} aria-busy={busy || undefined}>
          {busy ? "Creating…" : card.button}
        </Button>
      </div>
    </div>
  );
}

/**
 * Setup page "Views": the project's shared views with "Edit views" (`edit_rules`), or, while
 * there are none, the two starter presets (`edit_settings`; POST /views/starter). `listing`:
 * {state: "loading" | "error" | "ready", listing}. `onChanged` re-reads the listing (resolves
 * when it is back); `onEditViews` opens the RFI page with the views editor.
 */
export default function ViewsSection({ api, project, listingState, canEditSettings, canEditRules, onChanged, onEditViews, onToast }) {
  const listing = listingState?.listing ?? null;
  const rows = sharedViewRows(listing);
  const legacyNote = legacyModeNote(listing);
  const showStarters = listingState?.state === "ready" && !legacyNote && rows.length === 0;
  const [tagSets, setTagSets] = useState(null); // [{id, name, word}] | null while loading
  const [form, setForm] = useState(DEFAULT_FORM);
  const [busy, setBusy] = useState(null); // card key
  const [errors, setErrors] = useState({}); // card key -> {message, action, actionLabel}
  const [rebuild, setRebuild] = useState({ busy: false, error: "" });

  const loadTagSets = useCallback(async () => {
    const doc = await api.get("/settings/tags", { timeoutMs: TIMEOUT_MS });
    const sets = Array.isArray(doc?.value) ? doc.value.filter((t) => t && typeof t.id === "string") : [];
    setTagSets(sets);
    setForm((f) => (sets.length && !sets.some((t) => t.id === f.tagSetId) ? { ...f, tagSetId: sets[0].id } : f));
    return sets;
  }, [api]);

  useEffect(() => {
    if (!showStarters || !canEditSettings) return;
    loadTagSets().catch(() => setTagSets([])); // unknown: offer the inline form; the server checks
  }, [showStarters, canEditSettings, loadTagSets]);

  const cards = starterCards({
    canEditSettings,
    tagSets: tagSets || [],
    syncDone: firstSyncDone(project),
    withAll: form.withAll,
  });

  const create = async (card, { withoutIncrementField = false } = {}) => {
    if (busy) return;
    if (card.key === "increments") {
      const problems = validateStarterForm(form, { hasTagSets: card.form === "select" });
      if (problems.length) {
        setErrors((e) => ({ ...e, [card.key]: { message: problems.join(" "), action: null } }));
        return;
      }
    }
    setBusy(card.key);
    setErrors((e) => ({ ...e, [card.key]: null }));
    const send = (body) => api.post("/views/starter", body, { timeoutMs: TIMEOUT_MS });
    try {
      let res;
      try {
        res = await send(starterRequest(card, form, { withoutIncrementField }));
      } catch (err) {
        // A tag set with this word was saved meanwhile: re-read the sets and use it, once.
        if (err?.body?.error !== "tag_set_exists" || card.form === "select") throw err;
        const sets = await loadTagSets();
        const slug = tagSetSlug(form.word);
        const match = sets.find((t) => t.id === slug) || sets.find((t) => String(t.word || "").trim().toLowerCase() === String(form.word || "").trim().toLowerCase());
        if (!match) throw err;
        res = await send(starterRequest(card, { ...form, tagSetId: match.id }, { withoutIncrementField }));
      }
      const n = Array.isArray(res?.views) ? res.views.length : 0;
      onToast(createdToast(n), "success");
      for (const notice of res?.notices || []) onToast(notice, "warning");
      await onChanged();
      document.getElementById("views")?.focus(); // keyboard users continue from the section
    } catch (err) {
      const described = describeStarterError(err);
      if (described.action === "reload") onChanged();
      setErrors((e) => ({ ...e, [card.key]: described }));
    } finally {
      setBusy(null);
    }
  };

  const notice = incrementRulesNotice(listing, canEditSettings);
  const rebuildRules = async () => {
    if (!notice || rebuild.busy) return;
    setRebuild({ busy: true, error: "" });
    try {
      const res = await api.post("/views/increment-rules", { views: notice.views }, { timeoutMs: TIMEOUT_MS });
      const n = Array.isArray(res?.views) ? res.views.length : notice.views.length;
      onToast(rebuiltToast(n, res?.decisionsToRecheck), "success");
      setRebuild({ busy: false, error: "" });
      await onChanged();
    } catch (err) {
      setRebuild({ busy: false, error: describeRebuildError(err) });
    }
  };

  return (
    <Section
      id="views"
      title={VIEWS_TITLE}
      description={VIEWS_DESCRIPTION}
      actions={
        rows.length && canEditRules && onEditViews ? (
          <Button variant="outline" onClick={onEditViews}>
            Edit views
            <ArrowRight aria-hidden="true" />
          </Button>
        ) : null
      }
    >
      {listingState?.state === "loading" ? (
        <div className="flex flex-col gap-2.5" aria-busy="true" aria-label="Loading the views">
          {[0, 1].map((i) => (
            <div key={i} className="h-4 w-1/2 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" />
          ))}
        </div>
      ) : listingState?.state === "error" ? (
        <Note tone="error">
          Couldn't load the views.{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={onChanged}>
            Try again
          </button>
        </Note>
      ) : legacyNote ? (
        <Note tone="warning">{legacyNote}</Note>
      ) : rows.length ? (
        <div className="flex flex-col gap-3">
          {notice ? (
            <Note tone="warning">
              <p>{notice.text}</p>
              {notice.recheck ? <p className="mt-1">{notice.recheck}</p> : null}
              {rebuild.error ? <p className="mt-1 text-rose-800">{rebuild.error}</p> : null}
              {notice.button ? (
                <Button type="button" variant="outline" size="sm" className="mt-2" onClick={rebuildRules} disabled={rebuild.busy} aria-busy={rebuild.busy || undefined}>
                  {rebuild.busy ? "Updating…" : notice.button}
                </Button>
              ) : null}
            </Note>
          ) : null}
          <ul className="divide-y divide-slate-100 rounded-xl border border-slate-200">
            {rows.map((v) => (
              <li key={v.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-4 py-2.5">
                <span className="min-w-0 truncate text-sm font-medium text-slate-800">{v.name}</span>
                {v.hasReview ? (
                  <span className="inline-flex items-center gap-1 rounded-full border border-sky-200 bg-sky-50 px-2 py-0.5 text-[11px] font-semibold leading-4 text-sky-800">
                    <ListChecks className="h-3 w-3" aria-hidden="true" />
                    Review rules
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : cards.length ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {cards.map((card) => (
            <StarterCard
              key={card.key}
              card={card}
              busy={busy === card.key}
              otherBusy={!!busy && busy !== card.key}
              error={errors[card.key]}
              onCreate={() => create(card)}
              onConfirmWithout={() => create(card, { withoutIncrementField: true })}
              form={form}
              setForm={setForm}
            />
          ))}
        </div>
      ) : (
        <p className="text-sm text-slate-500">{NO_VIEWS_TEXT}</p>
      )}
    </Section>
  );
}
