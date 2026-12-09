import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Plus } from "lucide-react";
import { BACK_TO_LOG, DEFAULT_KIND, kindParam, kindUi } from "@/lib/itemKinds";
import { Button } from "@/components/ui/button";
import ProjectSwitcher from "@/components/ProjectSwitcher";
import { AppTitle } from "@/components/BrandMark";
import Toaster from "@/components/Toaster";
import { useToast } from "@/hooks/useToast";
import { ConfirmDialog, Note, Section } from "@/components/setup/parts";
import RuleList from "@/components/highlights/RuleList";
// Loaded on demand: keeps the condition editor out of the list's first paint.
const RuleEditor = React.lazy(() => import("@/components/highlights/RuleEditor"));
import {
  REMOVED_TEXT,
  draftBody,
  draftFor,
  duplicateDraft,
  errorText,
  followToggle,
  moveRule,
  ruleRemoved,
  ruleRows,
  writeOutcome,
} from "@/lib/highlightRules";
import { NotFoundError } from "@/lib/api";
import { settingsErrorText } from "@/lib/conditionsSetup";
import { readRememberedView, selectedViewFromUrl } from "@/lib/views";

const TIMEOUT_MS = 8000;
const RULES_PATH = "/highlight-rules";
// (the page's kind: RFIs, or Submittals when "Manage highlights" was opened on them)
const rulePath = (id) => `${RULES_PATH}/${encodeURIComponent(id)}`;

export const READ_ONLY_NOTE = "You can see these rules but not change them.";
const RELOADED_REMOVED = "That rule was removed by someone else. The list is up to date.";
const STALE_REBASED =
  "Their changes are now in the list. Save to replace them with yours, or cancel to keep theirs.";

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/**
 * Highlights: the project's highlight rules (`?page=highlights`, every project member). Editors
 * (`edit_rules`, the server's `canEdit`) add, edit, duplicate, reorder, switch on/off and delete
 * rules in a side panel with the shared condition editor and Try it (over the view last open on
 * the RFI page). Someone else's change is never overwritten silently: a stale save keeps the
 * draft and says who changed the rule; a rule removed meanwhile (404) keeps the draft as a new
 * rule. `onProjectGone(id)` when the project itself answers 404.
 */
export default function HighlightsPage({
  api,
  me,
  project,
  projects,
  onSelectProject,
  onShowProjects,
  onNewProject,
  onOpenAdmin,
  onBack,
  onProjectGone,
  onLogout,
  kind = DEFAULT_KIND,
}) {
  const ui = kindUi(kind);
  const kindQs = kindParam(ui.kind);
  const [payload, setPayload] = useState(null);
  const [loadState, setLoadState] = useState("loading"); // loading | ready | error
  const [loadError, setLoadError] = useState("");
  const [schema, setSchema] = useState(null);
  const [schemaError, setSchemaError] = useState("");
  const [schemaTick, setSchemaTick] = useState(0);
  const [tryView, setTryView] = useState(null); // {id, name} of the RFI page's view
  const [editor, setEditor] = useState(null); // {draft, saved, title, note, error, saving}
  const [busyId, setBusyId] = useState(null);
  const [listNote, setListNote] = useState(null); // {tone, text, reload?}
  const [confirm, setConfirm] = useState(null); // {kind: "delete", row} | {kind: "discard", then}
  const [deleting, setDeleting] = useState(false);
  const [announce, setAnnounce] = useState("");
  const { toasts, toast, dismissToast, holdToast } = useToast();
  const nameRef = useRef(null);
  const openerRef = useRef(null);
  const lastOpenerRef = useRef(null); // focus target when a dialog closes over a closed editor
  const newRuleRef = useRef(null);
  const deletedAtRef = useRef(0);
  const openedRef = useRef(0);
  const listRef = useRef(null);
  const focusAfterMove = useRef(null);
  const alive = useRef(true);
  const loadedRef = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const canEdit = payload?.canEdit === true;
  const rules = useMemo(() => (Array.isArray(payload?.rules) ? payload.rules : []), [payload]);
  const palette = useMemo(() => (Array.isArray(payload?.palette) ? payload.palette : []), [payload]);
  const rows = useMemo(() => ruleRows(payload), [payload]);


  /** Re-read the rules; resolves to the fresh payload (null on failure). */
  const reload = useCallback(async () => {
    try {
      const fresh = await api.get(`${RULES_PATH}?${kindQs}`, { timeoutMs: TIMEOUT_MS });
      if (!alive.current) return null;
      loadedRef.current = true;
      setPayload(fresh);
      setLoadState("ready");
      return fresh;
    } catch (err) {
      if (!alive.current) return null;
      if (err instanceof NotFoundError) {
        onProjectGone?.(project.id);
        return null;
      }
      // a failed first load shows the error in place; a failed reload keeps the list and says so
      if (loadedRef.current) setListNote({ tone: "error", text: `Couldn't reload the rules. ${errorText(err)}` });
      else {
        setLoadError(errorText(err));
        setLoadState("error");
      }
      return null;
    }
  }, [api, onProjectGone, project.id, kindQs]);

  const firstLoad = useRef(false);
  useEffect(() => {
    if (firstLoad.current) return;
    firstLoad.current = true;
    reload();
  }, [reload]);

  // The condition schema (editors only) and the view open on the RFI page, for Try it.
  // a new request clears the error during render (not in the effect)
  const [schemaFor, setSchemaFor] = useState([api, canEdit, schemaTick, kindQs]);
  if (schemaFor[0] !== api || schemaFor[1] !== canEdit || schemaFor[2] !== schemaTick || schemaFor[3] !== kindQs) {
    setSchemaFor([api, canEdit, schemaTick, kindQs]);
    if (canEdit) setSchemaError("");
  }
  useEffect(() => {
    if (!canEdit) return undefined;
    let live = true;
    api.get(`/conditions/schema?${kindQs}&use=highlight`, { timeoutMs: TIMEOUT_MS }).then(
      (s) => live && setSchema(s),
      (err) => live && setSchemaError(settingsErrorText(err))
    );
    return () => {
      live = false;
    };
  }, [api, canEdit, schemaTick, kindQs]);

  useEffect(() => {
    if (!canEdit) return undefined;
    let live = true;
    api.get(`/views?${kindQs}`, { timeoutMs: TIMEOUT_MS }).then(
      (listing) => {
        if (!live) return;
        const id = selectedViewFromUrl(listing, window.location.search, readRememberedView(project.id, ui.kind));
        const view = id ? listing.views.find((v) => v.id === id) : null;
        setTryView(view ? { id: view.id, name: view.name || "" } : null);
      },
      () => {} // Try it then runs over all items in scope
    );
    return () => {
      live = false;
    };
  }, [api, canEdit, project.id, kindQs, ui.kind]);

  useEffect(() => {
    const previous = document.title;
    document.title = `Highlights · ${project.name || "Project"}`;
    return () => {
      document.title = previous;
    };
  }, [project.name]);

  // Focus: the editor's Name on open; the moved row's same arrow after a move.
  // `opened` changes only when an editor is opened, never on a save failure (focus stays put)
  const editorKey = editor ? String(editor.opened) : "";
  useEffect(() => {
    if (editorKey) setTimeout(() => nameRef.current?.focus(), 0);
  }, [editorKey]);
  useEffect(() => {
    const key = focusAfterMove.current;
    if (!key || !listRef.current) return;
    focusAfterMove.current = null;
    // keys are "<position>:up|down"; at either end the arrow is disabled, so take the other one
    const [at, dir] = key.split(":");
    const buttons = [...listRef.current.querySelectorAll("[data-focus-key]")];
    const target =
      buttons.find((b) => b.dataset.focusKey === key && !b.disabled) ??
      buttons.find((b) => b.dataset.focusKey === `${at}:${dir === "up" ? "down" : "up"}`);
    target?.focus();
  });

  const dirty = !!editor && !same(editor.draft, editor.saved);
  const guard = (then) => (dirty ? setConfirm({ kind: "discard", then }) : then());

  const closeEditor = () => {
    setEditor(null);
    const opener = openerRef.current;
    openerRef.current = null;
    lastOpenerRef.current = opener;
    if (opener?.isConnected) setTimeout(() => opener.focus(), 0);
  };

  const openEditor = (draft, title, opener) =>
    guard(() => {
      openerRef.current = opener ?? null;
      openedRef.current += 1;
      setEditor({ draft, saved: draft, title, note: null, error: "", saving: false, opened: openedRef.current });
    });

  const patchEditor = (patch) => setEditor((e) => (e ? { ...e, ...patch } : e));

  const save = async () => {
    if (!editor || editor.saving) return;
    const { draft } = editor;
    patchEditor({ saving: true, error: "" });
    try {
      const body = draftBody(draft, ui.kind);
      const rule = draft.id
        ? await api.put(rulePath(draft.id), body, { timeoutMs: TIMEOUT_MS })
        : await api.post(RULES_PATH, body, { timeoutMs: TIMEOUT_MS });
      if (!alive.current) return;
      toast(`Saved "${rule?.name ?? body.name}".`, "success");
      closeEditor();
      setListNote(null);
      reload();
    } catch (err) {
      if (!alive.current) return;
      const out = writeOutcome(err, { ruleWrite: !!draft.id });
      if (out.kind === "removed") {
        // a gone project answers 404 too: only a reloaded list without the rule says "removed"
        const fresh = await reload();
        if (!alive.current) return;
        if (ruleRemoved(fresh, draft.id)) asNewRule(REMOVED_TEXT);
        else patchEditor({ saving: false, error: errorText(err) });
      } else if (out.kind === "gone") {
        patchEditor({ saving: false, error: out.text });
        onProjectGone?.(project.id);
      } else if (out.kind === "stale") {
        setEditor((e) =>
          e && {
            ...e,
            saving: false,
            note: { tone: "warning", text: out.text, action: { label: "Reload", run: () => rebase(draft.id) } },
          }
        );
      } else {
        patchEditor({ saving: false, error: out.text });
      }
    }
  };

  /** The open draft's rule is gone: keep the draft; it can only be saved as a new rule now. */
  const asNewRule = (text) =>
    setEditor((e) =>
      e && {
        ...e,
        saving: false,
        draft: { ...e.draft, id: null, version: null },
        title: "New highlight rule",
        note: { tone: "warning", text },
      }
    );

  /** After a stale save: reload, then base the kept draft on the version now stored. */
  const rebase = async (id) => {
    const fresh = await reload();
    if (!alive.current || !fresh) return;
    const current = (fresh.rules || []).find((r) => r?.id === id);
    if (!current) {
      asNewRule(REMOVED_TEXT);
      return;
    }
    // the draft stays; saving now replaces their version, knowingly
    setEditor((x) =>
      x && x.draft.id === id
        ? { ...x, draft: { ...x.draft, version: current.version }, note: { tone: "info", text: STALE_REBASED } }
        : x
    );
  };

  /** A list action failed: say so in words; reload when the list is out of date. */
  const listFailure = async (err, ruleId = null) => {
    const out = writeOutcome(err, { ruleWrite: !!ruleId });
    if (out.kind === "removed") {
      const fresh = await reload();
      if (!alive.current || !fresh) return;
      setListNote(
        ruleRemoved(fresh, ruleId) ? { tone: "warning", text: RELOADED_REMOVED } : { tone: "error", text: errorText(err) }
      );
    } else if (out.kind === "gone") {
      setListNote({ tone: "error", text: out.text });
      onProjectGone?.(project.id);
    } else if (out.kind === "stale") {
      setListNote({ tone: "warning", text: out.text, reload: true });
    } else if (out.kind === "list_changed") {
      if (out.rules) setPayload((p) => ({ ...p, rules: out.rules }));
      else reload();
      setListNote({ tone: "warning", text: out.text });
    } else {
      setListNote({ tone: "error", text: out.text });
    }
  };

  const move = async (from, to) => {
    if (busyId) return;
    const ids = moveRule(rules.map((r) => r.id), from, to);
    const moved = rules[from];
    // optimistic: the list moves at once, the server confirms
    setPayload((p) => ({ ...p, rules: ids.map((id) => rules.find((r) => r.id === id)) }));
    focusAfterMove.current = `${Math.min(Math.max(to, 0), ids.length - 1)}:${to < from ? "up" : "down"}`;
    setAnnounce(`Moved "${rows[from]?.name}" to position ${to + 1} of ${ids.length}.`);
    setBusyId(moved.id);
    setListNote(null);
    try {
      const res = await api.put(`${RULES_PATH}/order`, { kind: ui.kind, ids }, { timeoutMs: TIMEOUT_MS });
      if (alive.current && Array.isArray(res?.rules)) setPayload((p) => ({ ...p, rules: res.rules }));
    } catch (err) {
      if (!alive.current) return;
      // the order on screen is unconfirmed (a timeout may still have saved it): read it back
      if (writeOutcome(err).kind === "error") reload();
      listFailure(err);
    } finally {
      if (alive.current) setBusyId(null);
    }
  };

  const toggle = async (row) => {
    const rule = rules.find((r) => r.id === row.id);
    if (!rule || busyId) return;
    setBusyId(row.id);
    setListNote(null);
    try {
      const fresh = await api.put(rulePath(row.id), { version: rule.version, enabled: !rule.enabled }, { timeoutMs: TIMEOUT_MS });
      if (!alive.current) return;
      setPayload((p) => ({ ...p, rules: p.rules.map((r) => (r.id === row.id ? fresh : r)) }));
      // an open editor on the version just switched follows the switch (a later Save must not
      // switch it back); a draft of an older version is left to meet the stale warning
      setEditor((e) =>
        e ? { ...e, draft: followToggle(e.draft, rule, fresh), saved: followToggle(e.saved, rule, fresh) } : e
      );
      setAnnounce(`"${row.name}" is ${fresh.enabled ? "on" : "off"}.`);
    } catch (err) {
      if (alive.current) listFailure(err, row.id);
    } finally {
      if (alive.current) setBusyId(null);
    }
  };

  const remove = async () => {
    const row = confirm?.row;
    const rule = rules.find((r) => r.id === row?.id);
    if (!rule) {
      setConfirm(null);
      return;
    }
    setDeleting(true);
    deletedAtRef.current = rules.indexOf(rule);
    try {
      await api.del(`${rulePath(rule.id)}?version=${encodeURIComponent(rule.version)}`, { timeoutMs: TIMEOUT_MS });
      if (!alive.current) return;
      toast(`Deleted "${row.name}".`, "success");
      setListNote(null);
      if (editor?.draft.id === rule.id) setEditor(null);
      // reloaded before the dialog closes, so its focus fallback finds the next row
      await reload();
    } catch (err) {
      if (alive.current) await listFailure(err, rule.id);
    } finally {
      if (alive.current) {
        setDeleting(false);
        setConfirm(null);
      }
    }
  };

  const ruleById = (id) => rules.find((r) => r.id === id);
  // after a delete: the row now at the deleted position (else the last), else "New rule"
  const afterDeleteFocus = () => {
    const edits = [...(listRef.current?.querySelectorAll('[data-focus-key$=":edit"]') ?? [])];
    return [edits[Math.min(deletedAtRef.current, edits.length - 1)], newRuleRef.current];
  };
  const atLimit = rules.length >= 30;

  const header = (
    <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-2xl border border-slate-200 bg-white/80 px-6 py-4 shadow-sm backdrop-blur">
      <div className="flex min-w-0 items-center gap-3">
        <AppTitle />
        <span className="h-6 w-px shrink-0 bg-slate-200" aria-hidden="true" />
        <ProjectSwitcher
          projects={projects}
          projectId={project.id}
          onChange={(id) => guard(() => onSelectProject(id))}
          onShowAll={() => guard(onShowProjects)}
          onNewProject={onNewProject}
          isAdmin={!!me?.isAdmin}
          onOpenAdmin={onOpenAdmin}
        />
      </div>
      <div className="flex flex-wrap items-center justify-end gap-3">
        <Button variant="outline" onClick={() => guard(onBack)}>
          <ArrowLeft aria-hidden="true" />
          {BACK_TO_LOG}
        </Button>
        {me?.name ? <span className="hidden text-sm text-slate-500 md:inline">{me.name}</span> : null}
        <Button variant="outline" onClick={onLogout} className="shadow-sm">
          Sign out
        </Button>
      </div>
    </header>
  );

  const newRuleButton =
    canEdit && loadState === "ready" ? (
      <Button
        ref={newRuleRef}
        onClick={(e) => openEditor(draftFor(null, palette), "New highlight rule", e.currentTarget)}
        disabled={atLimit}
        title={atLimit ? "A project can have up to 30 highlight rules." : undefined}
      >
        <Plus aria-hidden="true" />
        New rule
      </Button>
    ) : null;

  let body;
  if (loadState === "loading") {
    body = (
      <div className="flex flex-col gap-3" aria-busy="true" aria-label="Loading highlight rules">
        {[0, 1, 2].map((i) => (
          <div key={i} className="h-16 w-full animate-pulse rounded-xl bg-slate-100 motion-reduce:animate-none" />
        ))}
      </div>
    );
  } else if (loadState === "error") {
    body = (
      <Note tone="error">
        Couldn't load the highlight rules. {loadError}{" "}
        <button
          type="button"
          className="font-medium underline underline-offset-2"
          onClick={() => {
            setLoadState("loading");
            reload();
          }}
        >
          Try again
        </button>
      </Note>
    );
  } else if (!rows.length) {
    body = (
      <div className="rounded-xl border border-dashed border-slate-300 px-6 py-8 text-center">
        <p className="text-sm font-medium text-slate-800">No highlight rules yet.</p>
        <p className="mx-auto mt-1 max-w-md text-sm text-pretty text-slate-500">
          {canEdit
            ? `A rule picks out ${ui.countMany} that need attention — for example open ${ui.countMany} that affect work on site — and marks them with a named color in the table and the export.`
            : `When someone adds a rule, the ${ui.countMany} it picks out are marked with its name and color in the table and the export.`}
        </p>
      </div>
    );
  } else {
    body = (
      <div ref={listRef}>
        <RuleList
          rows={rows}
          busyId={busyId}
          moving={!!busyId}
          editingId={editor?.draft.id ?? null}
          onMove={move}
          onToggle={toggle}
          onEdit={(row, opener) => openEditor(draftFor(ruleById(row.id)), `Edit "${row.name}"`, opener)}
          onDuplicate={(row, opener) => openEditor(duplicateDraft(ruleById(row.id), rules), `Duplicate "${row.name}"`, opener)}
          onDelete={(row) => setConfirm({ kind: "delete", row })}
        />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
      <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
        {header}

        <main
          className={
            editor
              ? "mx-auto grid w-full max-w-7xl grid-cols-1 items-start gap-4 pb-10 pt-2 xl:grid-cols-[minmax(0,1fr)_minmax(0,40rem)]"
              : "mx-auto flex w-full max-w-4xl flex-col gap-4 pb-10 pt-2"
          }
        >
          <div className="flex min-w-0 flex-col gap-4">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-1">
              <h2 className="text-2xl font-semibold tracking-tight text-balance">Highlights</h2>
              <span className="min-w-0 truncate text-base text-slate-500">{project.name || "Untitled project"}</span>
            </div>

            <Section
              title="Highlight rules"
              description={`Each rule marks the ${ui.countMany} it matches with its name and color. When ${ui.kind === DEFAULT_KIND ? "an" : "a"} ${ui.countOne} matches several, the rule higher in the list is shown first.`}
              actions={newRuleButton}
            >
              <div className="flex flex-col gap-3">
                {loadState === "ready" && !canEdit ? <Note tone="info">{READ_ONLY_NOTE}</Note> : null}
                {listNote ? (
                  <Note tone={listNote.tone} onDismiss={() => setListNote(null)}>
                    {listNote.text}
                    {listNote.reload ? (
                      <>
                        {" "}
                        <button
                          type="button"
                          className="font-medium underline underline-offset-2"
                          onClick={() => {
                            setListNote(null);
                            reload();
                          }}
                        >
                          Reload
                        </button>
                      </>
                    ) : null}
                  </Note>
                ) : null}
                {body}
              </div>
            </Section>
          </div>

          {editor ? (
            <div className="min-w-0 xl:sticky xl:top-4">
              <React.Suspense fallback={<div className="h-64 animate-pulse rounded-2xl bg-white/70 motion-reduce:animate-none" />}>
                <RuleEditor
                  draft={editor.draft}
                  title={editor.title}
                  palette={palette}
                  rules={rules}
                  schema={schema}
                  schemaError={schemaError}
                  onRetrySchema={() => setSchemaTick((n) => n + 1)}
                  api={api}
                  tryViewId={tryView?.id ?? null}
                  tryViewName={tryView?.name ?? ""}
                  note={editor.note}
                  error={editor.error}
                  saving={editor.saving}
                  onChange={(draft) => patchEditor({ draft, error: "" })}
                  onSave={save}
                  onCancel={() => guard(closeEditor)}
                  nameRef={nameRef}
                />
              </React.Suspense>
            </div>
          ) : null}
        </main>
      </div>

      <p className="sr-only" aria-live="polite">
        {announce}
      </p>

      <ConfirmDialog
        open={confirm?.kind === "delete"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`Delete "${confirm?.row?.name ?? ""}"?`}
        confirmLabel="Delete rule"
        destructive
        busy={deleting}
        onConfirm={remove}
        focusFallbacks={afterDeleteFocus}
      >
        <p>{ui.nounPlural} it matches will no longer be highlighted with it. This can't be undone.</p>
        {confirm?.kind === "delete" && editor?.draft.id === confirm.row?.id && dirty ? (
          <p className="font-medium text-slate-800">Your unsaved changes to this rule in the editor will be lost too.</p>
        ) : null}
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm?.kind === "discard"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title="Discard your changes?"
        confirmLabel="Discard changes"
        destructive
        onConfirm={() => {
          const then = confirm?.then;
          setConfirm(null);
          // `then` opens the next editor, closes this one (focus back to its opener) or leaves
          then?.();
        }}
        focusFallbacks={() => [lastOpenerRef.current, newRuleRef.current]}
      >
        <p>The rule you are editing has changes that are not saved.</p>
      </ConfirmDialog>
      <Toaster toasts={toasts} onDismiss={dismissToast} onHold={holdToast} />
    </div>
  );
}
