import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Columns3, Save } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import ConditionEditor from "@/components/conditions/ConditionEditor";
import TryItPanel from "@/components/conditions/TryItPanel";
import HowViewsWork from "@/components/views/HowViewsWork";
import { useItemKind } from "@/hooks/useItemKind";
import { BACK_TO_LOG, kindParam } from "@/lib/itemKinds";
import { normalizeViews } from "@/lib/views";
import { describeSetupError } from "@/lib/setup";
import {
  ADVANCED_TITLE,
  COLUMNS_LINE,
  COLUMNS_LINK,
  CHANGE_RULE,
  EDIT_AS_CUSTOM,
  EDIT_AS_CUSTOM_CONFIRM,
  NARROW_TITLE,
  WHAT_TITLE,
  customStartFor,
  draftToCustom,
  labelFormHelp,
  labelChoices,
  labelPlaces,
  placeOffReason,
  presetSentence,
  ruleSentence,
  togglePlace,
  REVIEW_TITLE,
  RULE_TITLE,
  listWhenTitle,
  NO_EDITABLE_VIEWS,
  draftFromView,
  editableViews,
  hasBaseFilter,
  isDraftDirty,
  pickView,
  reconcileListing,
  putBody,
  replaceView,
  saveBarText,
  saveBlockers,
  saveOutcome,
  tryBaseBody,
  tryBody,
  viewListItem,
  visibilityOptions,
} from "@/lib/viewsConfig";
import { emptyCondition } from "@/lib/conditions";
import { cn } from "@/lib/utils";

const TIMEOUT_MS = 10000;

function Section({ title, hint, children }) {
  return (
    <Card className="border-slate-200 bg-white shadow-sm">
      <CardHeader className="pb-2">
        <CardTitle className="text-base">{title}</CardTitle>
        {hint ? <p className="text-sm text-slate-500">{hint}</p> : null}
      </CardHeader>
      <CardContent className="space-y-3">{children}</CardContent>
    </Card>
  );
}

function ConditionWithTry({ api, label, value, onChange, schema, requireLeaf, emptyText, tryTarget, tryBodyValue }) {
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <ConditionEditor
        value={value}
        schema={schema}
        onChange={onChange}
        requireLeaf={requireLeaf}
        label={label}
        emptyText={emptyText}
      />
      <TryItPanel api={api} target={tryTarget} body={tryBodyValue} className="self-start" />
    </div>
  );
}

/**
 * Edit views (ConfigTab's page behind the Columns panel's "More view
 * settings"). Lists the views the user may edit, opening on `initialViewId` (the view shown in
 * the table) when it is one of them; each has a name, who sees it, "Narrow this view", (with
 * edit_settings) "The rule": "List RFIs when" and an optional "Send to Needs review when", and
 * under Advanced its saved search text. Columns are not here: a line links to Table columns
 * (`onOpenColumns(viewId)`, null = the line without the link). The save bar says who the save
 * reaches. Saves with `PUT /views/{id}` + version; if someone else saved first the returned view
 * replaces the draft and the edit is dropped. `api` is project-scoped. Words come from
 * lib/viewsConfig.js.
 */
export default function ViewsConfig({ api, initialListing, initialViewId = null, onCancel, onSaved, onOpenColumns = null }) {
  const ui = useItemKind();
  const kind = ui.kind;
  const [listing, setListing] = useState(() => initialListing || null);
  const [loadError, setLoadError] = useState("");
  const [schema, setSchema] = useState(null);
  const [selectedId, setSelectedId] = useState(initialViewId);
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState([]);
  const [notice, setNotice] = useState("");
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [formOpen, setFormOpen] = useState(false);

  const views = useMemo(() => editableViews(listing), [listing]);
  const view = pickView(views, selectedId);
  const canEditBase = view?.canEditBase === true;
  const opts = { canEditBase, noun: ui.countMany };

  // Latest values for the async load and the parent's callbacks: new function identities on a
  // parent render must not re-run effects, and a reply must see the current draft state.
  const latest = useRef({});
  const dirty = !!(view && draft && isDraftDirty(draft, view, opts));
  useEffect(() => {
    latest.current = { listing, selectedId: view?.id ?? null, dirty, initialListing };
  });

  // `withViews` false: the page already holds the listing, so only the schema is fetched.
  const load = useCallback(
    async (withViews = true) => {
      setLoadError("");
      try {
        const [rawViews, rawSchema] = await Promise.all([
          withViews ? api.get(`/views?${kindParam(kind)}`, { timeoutMs: TIMEOUT_MS }) : Promise.resolve(null),
          api.get(`/conditions/schema?${kindParam(kind)}`, { timeoutMs: TIMEOUT_MS }),
        ]);
        if (withViews) {
          const next = normalizeViews(rawViews);
          if (!next) throw new Error("bad views");
          const { listing: l, notice: n } = reconcileListing(
            latest.current.listing,
            next,
            latest.current.selectedId,
            latest.current.dirty
          );
          setListing(l);
          if (n) setNotice(n);
        }
        setSchema(rawSchema);
      } catch (err) {
        console.error("Failed to load views:", err);
        setLoadError(describeSetupError(err, "Couldn't load the views."));
      }
    },
    [api, kind]
  );

  useEffect(() => {
    load(!latest.current.initialListing);
  }, [load]);

  // The draft follows the selected view; a saved or adopted copy (new version) restarts it.
  // Adjusted during render (not in an effect), so no paint pairs a new view with the old draft.
  const stamp = view ? `${view.id}@${view.version}` : "";
  const [draftStamp, setDraftStamp] = useState(null);
  if (draftStamp !== stamp) {
    setDraftStamp(stamp);
    setDraft(view ? draftFromView(view) : null);
    // Advanced starts open when it holds something (a saved search).
    setAdvancedOpen(!!view?.query);
    setFormOpen(false);
  }

  const set = (patch) => setDraft((d) => ({ ...d, ...patch }));
  const blockers = view && draft ? saveBlockers(draft, view, schema, opts) : [];

  const select = (id) => {
    if (id === view?.id) return;
    if (dirty && !window.confirm(`You have unsaved changes to ${view.name}. Discard them and switch?`)) return;
    setProblem([]);
    setNotice("");
    setSelectedId(id);
  };

  const cancel = () => {
    if (!dirty || window.confirm(`You have unsaved changes. Discard them and go back to the ${ui.noun} list?`)) onCancel();
  };
  // Leaving for Table columns drops unsaved edits too: same check as Cancel.
  const openColumns = onOpenColumns && view
    ? () => {
        if (!dirty || window.confirm("You have unsaved changes. Discard them and open Table columns?")) onOpenColumns(view.id);
      }
    : null;

  const save = async () => {
    if (!view || !draft || blockers.length || !dirty) return;
    setSaving(true);
    setProblem([]);
    setNotice("");
    try {
      const saved = await api.put(`/views/${encodeURIComponent(view.id)}`, putBody(draft, view, opts), { timeoutMs: TIMEOUT_MS });
      setListing((l) => replaceView(l, saved));
      onSaved?.(saved);
    } catch (err) {
      const out = saveOutcome(err);
      if (out.kind === "stale") {
        if (out.view) setListing((l) => replaceView(l, out.view));
        setNotice(out.text);
      } else {
        setProblem(out.lines);
      }
    } finally {
      setSaving(false);
    }
  };

  if (!listing) {
    return (
      <div className="flex h-full flex-col gap-4 rounded-2xl border border-slate-200 bg-slate-50 p-6">
        <Header onCancel={cancel} showBack />
        {loadError ? (
          <div role="alert" className="flex items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-900">
            <p className="flex-1">{loadError}</p>
            <Button size="sm" variant="outline" onClick={() => load(true)}>Retry</Button>
          </div>
        ) : (
          <p className="text-sm text-slate-500">Loading views…</p>
        )}
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col gap-5 rounded-2xl border border-slate-200 bg-slate-50 p-6">
      <Header onCancel={cancel} showBack={!dirty} />

      {loadError ? (
        <div role="alert" className="flex items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2 text-sm text-rose-900">
          <p className="flex-1">{loadError}</p>
          <Button size="sm" variant="outline" onClick={() => load(true)}>Retry</Button>
        </div>
      ) : null}

      {views.length === 0 ? (
        <p className="py-12 text-center text-sm text-slate-500">{NO_EDITABLE_VIEWS}</p>
      ) : (
        <div className="flex min-h-0 flex-1 gap-5">
          <nav aria-label="Views" className="w-60 shrink-0 space-y-1 overflow-y-auto">
            {views.map((v) => {
              const item = viewListItem(v);
              const on = v.id === view?.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => select(item.id)}
                  aria-current={on ? "true" : undefined}
                  className={cn(
                    "flex w-full flex-col items-start rounded-lg border px-3 py-2 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600",
                    on ? "border-sky-300 bg-white shadow-sm" : "border-transparent hover:bg-white/70"
                  )}
                >
                  <span className="w-full truncate text-sm font-medium text-slate-900">{item.name}</span>
                  <span className="text-xs text-slate-500">
                    {item.badge}
                    {item.hint ? ` · ${item.hint}` : ""}
                  </span>
                </button>
              );
            })}
          </nav>

          {view && draft ? (
            <div className="flex min-w-0 flex-1 flex-col gap-4">
              <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
                <Section title="Details">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <Label htmlFor="view-name">Name</Label>
                      <Input id="view-name" value={draft.name} onChange={(e) => set({ name: e.target.value })} className="bg-white" />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="view-visibility">Who sees it</Label>
                      <Select value={draft.visibility ?? ""} onValueChange={(v) => set({ visibility: v })}>
                        <SelectTrigger id="view-visibility" className="bg-white">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {visibilityOptions(listing, view).map((o) => (
                            <SelectItem key={o.value} value={o.value} disabled={o.disabled} title={o.reason || undefined}>
                              {o.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  </div>
                </Section>

                <Section title={NARROW_TITLE} hint={`Extra conditions: the view lists only its ${ui.countMany} that also match them.`}>
                  <ConditionWithTry
                    key={`filter:${view.id}`}
                    api={api}
                    label={NARROW_TITLE}
                    value={draft.filter}
                    onChange={(filter) => set({ filter })}
                    schema={schema}
                    emptyText={`No extra conditions: the view lists every ${ui.countOne} its rule finds.`}
                    tryTarget="filter"
                    tryBodyValue={tryBody("filter", draft.filter, schema, { viewId: view.id, kind })}
                  />
                </Section>

                <Section title={WHAT_TITLE}>
                  <p className="text-sm leading-relaxed text-slate-800" data-testid="rule-sentence">
                    {draft.preset && !draft.custom && JSON.stringify(draft.preset) !== JSON.stringify(view.rulePreset)
                      ? presetSentence(draft.preset, ui, schema)
                      : ruleSentence({ ...view, filter: null }, ui, schema)}
                  </p>
                  {canEditBase && draft.preset && !draft.custom ? (
                    formOpen ? (
                      <LabelForm
                        preset={draft.preset}
                        schema={schema}
                        kind={kind}
                        noun={ui.countMany}
                        onChange={(preset) => set({ preset })}
                        custom={customStartFor(view, draft.preset)}
                        onCustom={(start) => {
                          if (window.confirm(EDIT_AS_CUSTOM_CONFIRM)) setDraft((d) => draftToCustom(d, start));
                        }}
                      />
                    ) : (
                      <Button variant="outline" size="sm" onClick={() => setFormOpen(true)}>
                        {CHANGE_RULE}
                      </Button>
                    )
                  ) : null}
                </Section>

                {canEditBase && hasBaseFilter(view) && draft.custom ? (
                  <Section
                    title={RULE_TITLE}
                    hint={`Which ${ui.countMany} NYA took part in belong to this view, before anyone accepts or rejects them.`}
                  >
                    <div className="space-y-4">
                      <div className="space-y-2">
                        <h4 className="text-sm font-semibold text-slate-900">{listWhenTitle(ui.countMany)}</h4>
                        <ConditionEditor
                          key={`include:${view.id}`}
                          value={draft.include}
                          schema={schema}
                          onChange={(include) => set({ include })}
                          requireLeaf
                          label={listWhenTitle(ui.countMany)}
                          emptyText="No conditions yet."
                        />
                      </div>
                      <div className="flex items-center gap-2">
                        <Checkbox
                          id="view-use-review"
                          checked={draft.usesReview}
                          onCheckedChange={(on) => set({ usesReview: on === true, review: draft.review ?? emptyCondition(kind) })}
                        />
                        <Label htmlFor="view-use-review" className="text-sm">{REVIEW_TITLE}…</Label>
                      </div>
                      {draft.usesReview ? (
                        <ConditionEditor
                          key={`review:${view.id}`}
                          value={draft.review}
                          schema={schema}
                          onChange={(review) => set({ review })}
                          requireLeaf
                          label={REVIEW_TITLE}
                          emptyText="No conditions yet."
                        />
                      ) : null}
                      <TryItPanel api={api} target="base" body={tryBaseBody(draft, schema, view.id, kind)} />
                    </div>
                  </Section>
                ) : null}

                <p className="flex flex-wrap items-center gap-x-2 gap-y-1 px-1 text-sm text-slate-600">
                  <Columns3 className="h-4 w-4 text-slate-400" aria-hidden="true" />
                  <span>{COLUMNS_LINE}</span>
                  {openColumns ? (
                    <button
                      type="button"
                      onClick={openColumns}
                      className="font-medium text-sky-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
                    >
                      {COLUMNS_LINK}
                    </button>
                  ) : null}
                </p>

                <Collapsible open={advancedOpen} onOpenChange={setAdvancedOpen} className="rounded-xl border border-slate-200 bg-white shadow-sm">
                  <CollapsibleTrigger className="group flex w-full items-center justify-between rounded-xl px-6 py-3 text-left text-base font-semibold text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600">
                    {ADVANCED_TITLE}
                    <ChevronDown className="h-4 w-4 text-slate-500 transition-transform group-data-[state=open]:rotate-180 motion-reduce:transition-none" aria-hidden="true" />
                  </CollapsibleTrigger>
                  <CollapsibleContent className="space-y-1.5 px-6 pb-5">
                    <Label htmlFor="view-query">Saved search</Label>
                    <Input
                      id="view-query"
                      value={draft.query}
                      onChange={(e) => set({ query: e.target.value })}
                      placeholder='Example: "embed plate" OR anchor'
                      className="bg-white font-mono text-sm"
                      aria-describedby="view-query-hint"
                    />
                    <p id="view-query-hint" className="text-xs text-slate-600">
                      Matches {ui.searchMatches}. Filled into Search when this view is opened.
                    </p>
                  </CollapsibleContent>
                </Collapsible>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
                <div className="min-w-0 text-sm text-slate-600" aria-live="polite">
                  <span className={cn(dirty && !blockers.length && "text-amber-700", blockers.length && "text-rose-700")}>
                    {saveBarText({ dirty, saving, blockers, scope: { name: draft.name.trim() || view.name, visibility: draft.visibility } })}
                  </span>
                  {notice ? <span role="alert" className="ml-2 text-rose-700">{notice}</span> : null}
                  {problem.map((line) => (
                    <span key={line} role="alert" className="ml-2 text-rose-700">{line}</span>
                  ))}
                </div>
                <div className="flex gap-3">
                  {dirty ? <Button variant="outline" onClick={cancel}>Cancel</Button> : null}
                  <Button onClick={save} disabled={saving || !dirty || blockers.length > 0}>
                    <Save className="h-4 w-4" aria-hidden="true" />
                    {saving ? "Saving…" : "Save view"}
                  </Button>
                </div>
              </div>
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}

/**
 * The label form (Admin / PM): which label (the tag set's range, in the project's word) and
 * where it may appear (ticks in the fixed order label field -> type -> title; at least one),
 * plus "Edit as custom conditions" when the stored rule has conditions to start from.
 */
function LabelForm({ preset, schema, kind, noun, onChange, custom, onCustom }) {
  const { start, off } = custom;
  const options = labelChoices(preset.tagSet, preset.value, schema);
  const places = labelPlaces(kind);
  const helpId = "label-form-help";
  return (
    <div className="space-y-4 rounded-lg border border-slate-200 bg-slate-50/60 p-4">
      <div className="max-w-xs space-y-1.5">
        <Label htmlFor="label-value">Label</Label>
        <Select
          value={Number.isInteger(preset.value) ? String(preset.value) : ""}
          onValueChange={(v) => onChange({ ...preset, value: Number(v) })}
        >
          <SelectTrigger id="label-value" className="bg-white">
            <SelectValue placeholder="Pick a label" />
          </SelectTrigger>
          <SelectContent>
            {options.map((o) => (
              <SelectItem key={o.value} value={String(o.value)}>{o.label}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <fieldset className="space-y-2" aria-describedby={helpId}>
        <legend className="text-sm font-medium text-slate-900">Where the label may appear</legend>
        {places.map((p) => {
          const on = preset.where.includes(p.id);
          const last = on && preset.where.length === 1;
          const off = placeOffReason(p.id, schema, on);
          const reasonId = `label-where-${p.id}-off`;
          return (
            <div key={p.id} className="flex flex-wrap items-center gap-2">
              <Checkbox
                id={`label-where-${p.id}`}
                checked={on}
                disabled={last || !!off}
                aria-describedby={off ? reasonId : undefined}
                onCheckedChange={(v) => onChange(togglePlace(preset, p.id, v === true))}
              />
              <Label
                htmlFor={`label-where-${p.id}`}
                className={off ? "text-sm font-normal text-slate-400" : "text-sm font-normal"}
              >
                {p.label}
              </Label>
              {off ? <span id={reasonId} className="text-xs text-slate-500">{off}</span> : null}
            </div>
          );
        })}
        <p id={helpId} className="text-xs text-slate-600">{labelFormHelp(noun)}</p>
      </fieldset>
      <div className="flex flex-wrap items-center gap-3 border-t border-slate-200 pt-3">
        <Button variant="ghost" size="sm" disabled={!start} onClick={() => start && onCustom(start)}>
          {EDIT_AS_CUSTOM}
        </Button>
        {off ? <p className="text-xs text-slate-500">{off}</p> : null}
      </div>
    </div>
  );
}

// "Back to CA Log" only while nothing is unsaved; otherwise the save bar's Cancel / Save.
function Header({ onCancel, showBack }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-4">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight text-slate-900">Edit views</h2>
        <p className="mt-1 text-sm text-slate-500">The name, who sees it and what each view you can edit lists.</p>
        <div className="mt-1.5">
          <HowViewsWork />
        </div>
      </div>
      {showBack ? <Button variant="outline" onClick={onCancel}>{BACK_TO_LOG}</Button> : null}
    </div>
  );
}
