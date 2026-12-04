import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, GripVertical, Plus, Save } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import ConditionEditor from "@/components/conditions/ConditionEditor";
import TryItPanel from "@/components/conditions/TryItPanel";
import { sourceColumns, sourcePickerFields } from "@/lib/fieldCatalog";
import { normalizeViews } from "@/lib/views";
import { describeSetupError } from "@/lib/setup";
import {
  NO_EDITABLE_VIEWS,
  addColumn,
  draftFromView,
  editableViews,
  hasBaseFilter,
  isDraftDirty,
  moveColumn,
  nudgeColumn,
  pickView,
  reconcileListing,
  putBody,
  removeColumn,
  replaceView,
  saveBarText,
  saveBlockers,
  saveOutcome,
  toggleColumn,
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

function ColumnList({ columns, onChange, fieldSource }) {
  const [dragged, setDragged] = useState(null);
  const shown = useMemo(() => sourceColumns(columns, fieldSource), [columns, fieldSource]);
  const available = useMemo(() => {
    const have = new Set(columns.map((c) => c.key));
    return sourcePickerFields(fieldSource).filter((f) => !have.has(f.key));
  }, [columns, fieldSource]);

  return (
    <div className="space-y-2">
      {shown.length === 0 ? <p className="text-sm text-slate-500">No columns yet. Add one below.</p> : null}
      <ul className="space-y-1.5">
        {shown.map((col, index) => (
          <li
            key={col.key}
            draggable
            onDragStart={() => setDragged(col.key)}
            onDragOver={(e) => {
              e.preventDefault();
              if (dragged && dragged !== col.key) onChange(moveColumn(columns, dragged, col.key));
            }}
            onDragEnd={() => setDragged(null)}
            className={cn(
              "group flex items-center gap-3 rounded-lg border border-slate-200 bg-white px-3 py-1.5 hover:border-sky-300",
              dragged === col.key && "opacity-50"
            )}
          >
            <GripVertical className="h-4 w-4 shrink-0 cursor-grab text-slate-400" aria-hidden="true" />
            <Checkbox
              id={`view-col-${index}`}
              checked={col.enabled}
              onCheckedChange={() => onChange(toggleColumn(columns, col.key))}
            />
            <label
              htmlFor={`view-col-${index}`}
              className={cn("min-w-0 flex-1 truncate text-sm", col.enabled ? "text-slate-800" : "text-slate-500")}
              title={col.label}
            >
              {col.label}
            </label>
            <div className="flex items-center gap-1 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                disabled={index === 0}
                onClick={() => onChange(nudgeColumn(columns, shown, index, -1))}
                aria-label={`Move ${col.label} up`}
              >
                <ArrowUp aria-hidden="true" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-7 w-7"
                disabled={index === shown.length - 1}
                onClick={() => onChange(nudgeColumn(columns, shown, index, 1))}
                aria-label={`Move ${col.label} down`}
              >
                <ArrowDown aria-hidden="true" />
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 text-rose-700 hover:bg-rose-50 hover:text-rose-800"
                onClick={() => onChange(removeColumn(columns, col.key))}
                aria-label={`Remove ${col.label}`}
              >
                Remove
              </Button>
            </div>
          </li>
        ))}
      </ul>
      {available.length ? (
        <div className="flex items-center gap-2 pt-1">
          <Plus className="h-4 w-4 text-slate-500" aria-hidden="true" />
          <Select value="" onValueChange={(key) => {
            const f = available.find((a) => a.key === key);
            if (f) onChange(addColumn(columns, f));
          }}>
            <SelectTrigger aria-label="Add a column" className="h-8 w-64 bg-white text-sm">
              <SelectValue placeholder="Add a column…" />
            </SelectTrigger>
            <SelectContent>
              {available.map((f) => (
                <SelectItem key={f.key} value={f.key}>{f.label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      ) : null}
    </div>
  );
}

/**
 * ConfigTab's Views tab (conditions mode). Lists the views the user may edit; each has a name,
 * who sees it, its columns, its filter and saved search text, and (with edit_settings) its base
 * filter: "Include" and an optional "Send to review". Saves with `PUT /views/{id}` + version;
 * if someone else saved first the returned view replaces the draft and the edit is dropped.
 * `api` is project-scoped. Words come from lib/viewsConfig.js.
 */
export default function ViewsConfig({ api, initialListing, fieldSource, onReloadFields, onCancel, onSaved }) {
  const [listing, setListing] = useState(() => initialListing || null);
  const [loadError, setLoadError] = useState("");
  const [schema, setSchema] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState([]);
  const [notice, setNotice] = useState("");

  const views = useMemo(() => editableViews(listing), [listing]);
  const view = pickView(views, selectedId);
  const canEditBase = view?.canEditBase === true;
  const opts = { canEditBase };

  // Latest values for the async load and the parent's callbacks: new function identities on a
  // parent render must not re-run effects, and a reply must see the current draft state.
  const latest = useRef({});
  const dirty = !!(view && draft && isDraftDirty(draft, view, opts));
  latest.current = { listing, selectedId: view?.id ?? null, dirty, onReloadFields, initialListing };

  useEffect(() => {
    latest.current.onReloadFields?.();
  }, []);

  // `withViews` false: the page already holds the listing, so only the schema is fetched.
  const load = useCallback(
    async (withViews = true) => {
      setLoadError("");
      try {
        const [rawViews, rawSchema] = await Promise.all([
          withViews ? api.get("/views?kind=rfi", { timeoutMs: TIMEOUT_MS }) : Promise.resolve(null),
          api.get("/conditions/schema?kind=rfi", { timeoutMs: TIMEOUT_MS }),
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
    [api]
  );

  useEffect(() => {
    load(!latest.current.initialListing);
  }, [load]);

  // The draft follows the selected view; a saved or adopted copy (new version) restarts it.
  const stamp = view ? `${view.id}@${view.version}` : "";
  useEffect(() => {
    if (!view) {
      setDraft(null);
      return;
    }
    setDraft(draftFromView(view));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stamp]);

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
    if (!dirty || window.confirm("You have unsaved changes. Discard them and go back to the RFI list?")) onCancel();
  };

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
        <Header onCancel={cancel} />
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
      <Header onCancel={cancel} />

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
                  <div className="space-y-1.5">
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
                      Matches title, question and RFI#. Filled into Search when this view is opened.
                    </p>
                  </div>
                </Section>

                <Section title="Filter" hint="Which RFIs this view shows, on top of the project scope.">
                  <ConditionWithTry
                    api={api}
                    label="Filter"
                    value={draft.filter}
                    onChange={(filter) => set({ filter })}
                    schema={schema}
                    emptyText="No conditions — every RFI in scope is shown."
                    tryTarget="filter"
                    tryBodyValue={tryBody("filter", draft.filter, schema, { viewId: view.id })}
                  />
                </Section>

                {canEditBase && hasBaseFilter(view) ? (
                  <Section
                    title="Base filter"
                    hint="Which RFIs count as part of this view, before anyone decides on them."
                  >
                    <div className="space-y-4">
                      <div className="space-y-2">
                        <h4 className="text-sm font-semibold text-slate-900">Include</h4>
                        <ConditionEditor
                          value={draft.include}
                          schema={schema}
                          onChange={(include) => set({ include })}
                          requireLeaf
                          label="Include"
                          emptyText="No conditions yet."
                        />
                      </div>
                      <div className="flex items-center gap-2">
                        <Checkbox
                          id="view-use-review"
                          checked={draft.usesReview}
                          onCheckedChange={(on) => set({ usesReview: on === true, review: draft.review ?? emptyCondition() })}
                        />
                        <Label htmlFor="view-use-review" className="text-sm">Use a review pile</Label>
                      </div>
                      {draft.usesReview ? (
                        <div className="space-y-2">
                          <h4 className="text-sm font-semibold text-slate-900">Send to review</h4>
                          <ConditionEditor
                            value={draft.review}
                            schema={schema}
                            onChange={(review) => set({ review })}
                            requireLeaf
                            label="Send to review"
                            emptyText="No conditions yet."
                          />
                        </div>
                      ) : null}
                      <TryItPanel api={api} target="base" body={tryBaseBody(draft, schema, view.id)} />
                    </div>
                  </Section>
                ) : null}

                <Section title={`Columns (${draft.columns.length})`} hint="Drag or use the arrows to reorder. Untick to hide a column.">
                  <ColumnList columns={draft.columns} onChange={(columns) => set({ columns })} fieldSource={fieldSource} />
                </Section>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
                <div className="min-w-0 text-sm text-slate-600" aria-live="polite">
                  <span className={cn(dirty && !blockers.length && "text-amber-700", blockers.length && "text-rose-700")}>
                    {saveBarText({ dirty, saving, blockers })}
                  </span>
                  {notice ? <span role="alert" className="ml-2 text-rose-700">{notice}</span> : null}
                  {problem.map((line) => (
                    <span key={line} role="alert" className="ml-2 text-rose-700">{line}</span>
                  ))}
                </div>
                <div className="flex gap-3">
                  <Button variant="outline" onClick={cancel}>Cancel</Button>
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

function Header({ onCancel }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-4">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight text-slate-900">Views</h2>
        <p className="mt-1 text-sm text-slate-500">Name, filter, search text and columns of each view you can edit.</p>
      </div>
      <Button variant="outline" onClick={onCancel}>Back to RFIs</Button>
    </div>
  );
}
