import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { AlertTriangle, ChevronRight, FileUp } from "lucide-react";
import { DEFAULT_KIND, kindParam } from "@/lib/itemKinds";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Input } from "@/components/ui/input";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Badge } from "@/components/Badges";
import { Note, Section } from "@/components/setup/parts";
import { NotFoundError } from "@/lib/api";
import { normalizeCatalog } from "@/lib/fieldCatalog";
import { isTransientError } from "@/lib/setup";
import { FIELDS_UNAVAILABLE } from "@/lib/setupChecklist";
import { cn } from "@/lib/utils";
import {
  IMPORT_ACCEPT,
  importInstructions,
  emptyCustomText,
  MAX_NAME_LENGTH,
  NEEDS_NAME,
  NOT_AVAILABLE,
  STALE_CATALOG,
  builtinRows,
  builtinSummary,
  checkImportFile,
  FIELDS_DESCRIPTION,
  MISSING_NAMES_TITLE,
  errorText,
  importErrorText,
  fieldPath,
  fieldsHeader,
  importPreview,
  isFieldsUnavailable,
  itemLabel,
  missingFacts,
  missingNamesIntro,
  patchCatalog,
  savedText,
  splitCustomRows,
  validateName,
} from "@/lib/fieldsSetup";

const TIMEOUT_MS = 8000; // edits (PATCH)
// the catalog load: Project setup opens ~18 requests at once, so a busy server can need more
const LOAD_TIMEOUT_MS = 20000;
const IMPORT_TIMEOUT_MS = 60000;

/**
 * A field or option name, edited in place: saved on Enter or when focus leaves, Escape
 * restores. Empty clears the hand-given name (the name from ACC or an export applies again).
 * `onSave(text)` resolves to null when saved, or `{message, retry}` (see PeopleSection).
 */
function NameInput({ value, label, placeholder, disabled, onSave }) {
  const errorId = useId();
  const [draft, setDraft] = useState(value);
  const [error, setError] = useState("");
  const [lastSaved, setLastSaved] = useState(value);
  const saving = useRef(false);
  const rejected = useRef(null);
  if (value !== lastSaved) {
    setLastSaved(value);
    setDraft(value);
    setError("");
  }

  const commit = async () => {
    const next = draft.trim();
    if (next === value) {
      setDraft(value);
      setError("");
      return;
    }
    const problem = validateName(next);
    if (problem) {
      setError(problem);
      return;
    }
    if (saving.current) return;
    if (next === rejected.current?.value) {
      setError(rejected.current.message);
      return;
    }
    saving.current = true;
    try {
      const failure = await onSave(next);
      rejected.current = failure && !failure.retry ? { value: next, message: failure.message } : null;
      setError(!failure ? "" : failure.retry ? `${failure.message} Press Enter to try again.` : failure.message);
    } finally {
      saving.current = false;
    }
  };

  return (
    <div className="flex min-w-0 flex-col gap-1">
      <Input
        value={draft}
        maxLength={MAX_NAME_LENGTH}
        autoComplete="off"
        placeholder={placeholder}
        disabled={disabled}
        onChange={(e) => {
          setDraft(e.target.value);
          setError("");
        }}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commit();
          } else if (e.key === "Escape") {
            setDraft(value);
            setError("");
          }
        }}
        aria-label={label}
        aria-invalid={!!error || undefined}
        aria-describedby={error ? errorId : undefined}
        title="Press Enter or click away to save. Clear it to use the name from ACC again."
        className="h-8 w-full max-w-xs bg-white font-medium placeholder:font-normal placeholder:text-slate-400"
      />
      {error ? (
        <p id={errorId} role="alert" className="max-w-xs text-xs text-rose-700">
          {error}
        </p>
      ) : null}
    </div>
  );
}

/**
 * "Show" switch: on = the field or option shows in tables, the RFI panel and exports. `hidden`
 * is the catalog flag; `onHide(hidden)` gets the new flag (switching off hides).
 */
function ShowToggle({ hidden, disabled, label, onHide }) {
  const id = useId();
  return (
    <div className="flex shrink-0 items-center gap-2">
      <label htmlFor={id} className="cursor-pointer select-none text-sm text-slate-600" aria-hidden="true">
        Show
      </label>
      <Switch id={id} checked={!hidden} disabled={disabled} onCheckedChange={(on) => onHide(!on)} aria-label={label} />
    </div>
  );
}

/** The name, badges and where-it-came-from lines shared by field and option rows. */
function ItemBody({ row, canEdit, busy, nameLabel, placeholder, onRename }) {
  // An unnamed row says what it is called meanwhile ("Unnamed field 2") and what it holds.
  const meta = row.unnamed ? missingFacts(row) : [row.source, row.usage].filter(Boolean).join(" · ");
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1">
      {canEdit && row.unnamed ? <span className="text-sm font-medium text-slate-800">{row.title}</span> : null}
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        {canEdit ? (
          <div className="min-w-[12rem] flex-1">
            <NameInput value={row.name} label={nameLabel} placeholder={placeholder} disabled={busy} onSave={onRename} />
          </div>
        ) : (
          <span className={cn("text-sm font-medium", row.unnamed ? "text-slate-500 italic" : "text-slate-800")}>{row.title}</span>
        )}
        {row.needsName ? <Badge className="border-amber-200 bg-amber-50 text-amber-800">{NEEDS_NAME}</Badge> : null}
        {row.hidden ? <Badge className="border-slate-200 bg-slate-100 text-slate-600">Hidden</Badge> : null}
      </div>
      {meta ? <p className="text-xs text-slate-500 tabular-nums">{meta}</p> : null}
      {row.samples ? <p className="truncate text-xs text-slate-500">{row.samples}</p> : null}
    </div>
  );
}

function CustomFieldRow({ row, canEdit, pending, onRename, onHide }) {
  const [open, setOpen] = useState(() => row.options.some((o) => o.needsName));
  const busy = pending === row.key;
  const listId = useId();
  const who = itemLabel(row);
  return (
    <li className={cn("px-4 py-3", busy && "opacity-60")}>
      <div className="flex items-start gap-4">
        <ItemBody
          row={row}
          canEdit={canEdit}
          busy={busy}
          nameLabel={`Name for ${who}`}
          placeholder="Add a name"
          onRename={(name) => onRename(row, null, name)}
        />
        {canEdit ? (
          <ShowToggle hidden={row.hidden} disabled={busy} label={`Show ${who}`} onHide={(h) => onHide(row, null, h)} />
        ) : null}
      </div>
      {row.options.length ? (
        <div className="mt-2">
          <button
            type="button"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
            aria-controls={listId}
            className="inline-flex items-center gap-1 rounded-md px-1 py-0.5 -ml-1 text-xs font-medium text-sky-800 hover:bg-sky-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
          >
            <ChevronRight
              aria-hidden="true"
              className={cn("h-3.5 w-3.5 transition-transform duration-150 motion-reduce:transition-none", open && "rotate-90")}
            />
            {row.optionsSummary}
          </button>
          {open ? (
            <ul id={listId} className="mt-2 divide-y divide-slate-100 rounded-lg border border-slate-200 bg-slate-50/60">
              {row.options.map((o) => {
                const optBusy = pending === `${row.key}\u0000${o.id}`;
                const optWho = itemLabel(o, row);
                return (
                  <li key={o.id} className={cn("flex items-start gap-4 px-3 py-2.5", optBusy && "opacity-60")}>
                    <ItemBody
                      row={o}
                      canEdit={canEdit}
                      busy={optBusy}
                      nameLabel={`Name for ${optWho}`}
                      placeholder="Add a name"
                      onRename={(name) => onRename(row, o, name)}
                    />
                    {canEdit ? (
                      <ShowToggle hidden={o.hidden} disabled={optBusy} label={`Show ${optWho}`} onHide={(h) => onHide(row, o, h)} />
                    ) : null}
                  </li>
                );
              })}
            </ul>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

function ImportPreview({ fileName, preview, busy, onApply, onCancel }) {
  const words = importPreview(preview);
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-sky-200 bg-sky-50/60 px-4 py-3.5" role="region" aria-label="Import preview">
      <div className="min-w-0">
        <p className="text-sm font-medium text-slate-900">{words.line}</p>
        <p className="mt-0.5 truncate text-xs text-slate-600">
          {fileName}
          {words.detail ? ` · ${words.detail}` : ""}
        </p>
      </div>
      {words.kept.length ? (
        <ul className="list-disc space-y-0.5 pl-5 text-sm text-slate-700">
          {words.kept.map((k) => (
            <li key={k}>{k}</li>
          ))}
        </ul>
      ) : null}
      {words.conflicts.length ? (
        <Note tone="warning">
          <p className="font-medium">Check before applying:</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {words.conflicts.map((c, i) => (
              <li key={i}>{c}</li>
            ))}
          </ul>
        </Note>
      ) : null}
      {words.fieldsLine || words.fieldNotes.length ? (
        <div className="text-sm text-slate-700">
          {words.fieldsLine ? <p>{words.fieldsLine}</p> : null}
          {words.fieldNotes.length ? (
            <ul className="mt-1 list-disc space-y-0.5 pl-5 text-slate-600" aria-label="Custom field checks">
              {words.fieldNotes.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={onApply} disabled={busy} aria-busy={busy || undefined}>
          {busy ? "Applying…" : "Apply names"}
        </Button>
        <Button variant="outline" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
        <span className="text-xs text-slate-500">{words.keepNote}</span>
      </div>
    </div>
  );
}

/**
 * The project's fields of one document kind: name custom fields and their options, choose which
 * show, and import names from that kind's ACC export (RFI log: field / option / people names;
 * Submittals log: company / role / people names, custom columns checked). Editable with `edit_settings`; others with setup access read the
 * visible list. Before the fields API is on the server (404) it shows a neutral note.
 * `onMissingNames(n)` reports how many fields hold values but have no name (the "Fields missing
 * names" list; the setup checklist) after a successful read; undefined while (re)reading, null
 * when the last read failed, FIELDS_UNAVAILABLE on a server without the fields API.
 */
export default function FieldsSection({ api, canEdit, onToast, onMissingNames, kind = DEFAULT_KIND }) {
  const fileRef = useRef(null);
  const [catalog, setCatalog] = useState(null);
  const [loadState, setLoadState] = useState("loading"); // loading | ready | error | unavailable
  const [loadError, setLoadError] = useState("");
  // The checklist's view of the last read: "loading" (a read in flight, also a reload),
  // "ok" or "failed". A failed reload keeps the list on screen but no longer counts as checked.
  const [check, setCheck] = useState("loading");
  const [pending, setPending] = useState(null); // key, or key\0optionId, being saved
  const [rowError, setRowError] = useState("");
  const [upload, setUpload] = useState(null); // {file, preview, busy, error}
  const [builtinsOpen, setBuiltinsOpen] = useState(false);
  const versionRef = useRef(null);
  const missingId = useId();

  const adopt = useCallback((next) => {
    if (!next) return;
    versionRef.current = next.version;
    setCatalog(next);
  }, []);

  // the request and its reply only (state set in the continuation); load shows loading first
  const fetchCatalog = useCallback(
    () =>
      api
        .get(canEdit ? `/fields?${kindParam(kind)}&all=1` : `/fields?${kindParam(kind)}`, { timeoutMs: LOAD_TIMEOUT_MS })
        .then((raw) => {
          const next = normalizeCatalog(raw);
          if (!next) throw new Error("bad catalog");
          adopt(next);
          setLoadState("ready");
          setCheck("ok");
        })
        .catch((err) => {
          if (isFieldsUnavailable(err)) {
            setLoadState("unavailable");
            return;
          }
          setCheck("failed");
          setLoadState((s) => (s === "ready" ? s : "error"));
          setLoadError(errorText(err, "Couldn't load this project's fields."));
        }),
    [api, canEdit, adopt, kind]
  );
  const load = useCallback(() => {
    setLoadError("");
    setCheck("loading");
    return fetchCatalog();
  }, [fetchCatalog]);

  // a new api / kind / edit right: back to loading during render, then the effect fetches
  const [loadFor, setLoadFor] = useState({ api, canEdit, kind });
  if (loadFor.api !== api || loadFor.canEdit !== canEdit || loadFor.kind !== kind) {
    setLoadFor({ api, canEdit, kind });
    setLoadError("");
    setCheck("loading");
  }
  useEffect(() => {
    fetchCatalog();
  }, [fetchCatalog]);

  /** Save one change; null when saved, else `{message, retry}`. */
  const save = async (field, option, change) => {
    const title = (option || field).title;
    setPending(option ? `${field.key}\u0000${option.id}` : field.key);
    setRowError("");
    try {
      const res = await patchCatalog(api, fieldPath(field.key, option?.id, kind), change, versionRef.current, {
        timeoutMs: TIMEOUT_MS,
        onStale: adopt,
      });
      if (res.catalog) adopt(res.catalog);
      else await load();
      onToast(res.retried ? STALE_CATALOG : savedText(change, title), res.retried ? "info" : "success");
      return null;
    } catch (err) {
      if (err instanceof NotFoundError) load();
      return { message: errorText(err), retry: isTransientError(err) };
    } finally {
      setPending(null);
    }
  };

  const rename = (field, option, name) => save(field, option, { name: name || null });

  const hide = async (field, option, hidden) => {
    const failure = await save(field, option, { hidden });
    if (failure) setRowError(failure.message);
  };

  const pickFile = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = ""; // picking the same file again re-runs the preview
    if (!file) return;
    const problem = checkImportFile(file);
    if (problem) {
      setUpload({ file, preview: null, busy: false, error: problem });
      return;
    }
    setUpload({ file, preview: null, busy: true, error: "" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("dryRun", "true");
      const preview = await api.postForm(`/fields/import?${kindParam(kind)}`, form, { timeoutMs: IMPORT_TIMEOUT_MS });
      setUpload({ file, preview: { ...preview, dryRun: true }, busy: false, error: "" });
    } catch (err) {
      setUpload({ file, preview: null, busy: false, error: importErrorText(err, "Couldn't read that file — please try again.") });
    }
  };

  const apply = async () => {
    const { file, preview } = upload;
    setUpload({ ...upload, busy: true, error: "" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("dryRun", "false");
      const result = await api.postForm(`/fields/import?${kindParam(kind)}`, form, { timeoutMs: IMPORT_TIMEOUT_MS });
      setUpload(null);
      onToast(importPreview({ ...result, dryRun: false }).line, "success");
      await load();
    } catch (err) {
      setUpload({ file, preview, busy: false, error: importErrorText(err, "Couldn't apply those names — please try again.") });
    }
  };

  const description = FIELDS_DESCRIPTION;
  const missingCount = catalog ? splitCustomRows(catalog).missing.length : undefined;
  const reportedMissing =
    loadState === "unavailable"
      ? FIELDS_UNAVAILABLE
      : check === "ok"
        ? missingCount
        : check === "loading"
          ? undefined
          : null;
  useEffect(() => {
    onMissingNames?.(reportedMissing);
  }, [onMissingNames, reportedMissing]);

  if (loadState === "unavailable") {
    return (
      <Section id="fields" title="Fields" description={description}>
        <p className="text-sm text-slate-500">{NOT_AVAILABLE}</p>
      </Section>
    );
  }

  const { missing, rest: rows } = catalog ? splitCustomRows(catalog) : { missing: [], rest: [] };
  const builtins = catalog ? builtinRows(catalog) : [];

  return (
    <Section
      id="fields"
      title="Fields"
      description={description}
      actions={
        canEdit && catalog ? (
          <>
            <input ref={fileRef} type="file" accept={IMPORT_ACCEPT} className="sr-only" tabIndex={-1} aria-hidden="true" onChange={pickFile} />
            <Button variant="outline" onClick={() => fileRef.current?.click()} disabled={!!upload?.busy}>
              <FileUp aria-hidden="true" />
              {upload?.busy && !upload.preview ? "Reading…" : "Import ACC export"}
            </Button>
          </>
        ) : null
      }
    >
      <div className="flex flex-col gap-4">
        {catalog ? (
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <p className="text-sm font-medium text-slate-700 tabular-nums">{fieldsHeader(catalog)}</p>
            {canEdit ? <p className="text-xs text-slate-500">{importInstructions(kind)}</p> : null}
          </div>
        ) : null}

        {upload?.error ? (
          <Note tone="error" onDismiss={() => setUpload(upload.preview ? { ...upload, error: "" } : null)}>
            {upload.error}
          </Note>
        ) : null}
        {upload?.preview ? (
          <ImportPreview fileName={upload.file.name} preview={upload.preview} busy={upload.busy} onApply={apply} onCancel={() => setUpload(null)} />
        ) : null}

        {rowError ? <Note tone="error" onDismiss={() => setRowError("")}>{rowError}</Note> : null}

        {loadError ? (
          <Note tone="error">
            {loadError}{" "}
            <button type="button" className="font-medium underline underline-offset-2" onClick={load}>
              Try again
            </button>
          </Note>
        ) : null}

        {loadState === "loading" ? (
          <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading fields">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-12 animate-pulse rounded-lg bg-slate-100 motion-reduce:animate-none" />
            ))}
          </div>
        ) : null}

        {missing.length ? (
          <section
            aria-labelledby={`${missingId}-title`}
            className="overflow-hidden rounded-xl border border-amber-200 bg-amber-50/60"
          >
            <div className="flex items-start gap-3 px-4 pt-3.5 pb-3">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" aria-hidden="true" />
              <div className="min-w-0">
                <h4 id={`${missingId}-title`} className="text-sm font-semibold text-amber-950">
                  {MISSING_NAMES_TITLE} <span className="font-normal tabular-nums text-amber-900">· {missing.length}</span>
                </h4>
                <p className="mt-0.5 max-w-[72ch] text-sm text-amber-900">{missingNamesIntro(missing.length)}</p>
              </div>
            </div>
            <ul className="divide-y divide-amber-100 border-t border-amber-200 bg-white/70">
              {missing.map((row) => (
                <CustomFieldRow key={row.key} row={row} canEdit={canEdit} pending={pending} onRename={rename} onHide={hide} />
              ))}
            </ul>
          </section>
        ) : null}

        {catalog && rows.length === 0 && missing.length === 0 ? (
          <p className="rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-500">
            {canEdit
              ? emptyCustomText(kind)
              : "No custom fields to show."}
          </p>
        ) : null}

        {rows.length ? (
          <div>
            <h4 className="mb-2 text-sm font-semibold text-slate-800">{missing.length ? "Other custom fields" : "Custom fields"}</h4>
            <ul className="divide-y divide-slate-100 rounded-xl border border-slate-200">
              {rows.map((row) => (
                <CustomFieldRow key={row.key} row={row} canEdit={canEdit} pending={pending} onRename={rename} onHide={hide} />
              ))}
            </ul>
          </div>
        ) : null}

        {builtins.length ? (
          <Collapsible open={builtinsOpen} onOpenChange={setBuiltinsOpen}>
            <CollapsibleTrigger className="inline-flex items-center gap-1.5 rounded-md px-1 py-0.5 -ml-1 text-sm font-semibold text-slate-800 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600">
              <ChevronRight
                aria-hidden="true"
                className={cn("h-4 w-4 text-slate-500 transition-transform duration-150 motion-reduce:transition-none", builtinsOpen && "rotate-90")}
              />
              Built-in fields
              <span className="font-normal text-slate-500 tabular-nums">· {builtinSummary(catalog)}</span>
            </CollapsibleTrigger>
            <CollapsibleContent>
              <ul className="mt-2 grid grid-cols-1 divide-y divide-slate-100 rounded-xl border border-slate-200 sm:grid-cols-2 sm:divide-y-0">
                {builtins.map((b) => {
                  const busy = pending === b.key;
                  return (
                    <li
                      key={b.key}
                      className={cn("flex items-center justify-between gap-4 px-4 py-2 sm:border-b sm:border-slate-100", busy && "opacity-60")}
                    >
                      <span className={cn("min-w-0 truncate text-sm", b.hidden ? "text-slate-500 line-through decoration-slate-300" : "text-slate-800")}>
                        {b.title}
                      </span>
                      {canEdit ? (
                        <ShowToggle hidden={b.hidden} disabled={busy} label={`Show ${b.title}`} onHide={(h) => hide(b, null, h)} />
                      ) : b.hidden ? (
                        <Badge className="border-slate-200 bg-slate-100 text-slate-600">Hidden</Badge>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </CollapsibleContent>
          </Collapsible>
        ) : null}
      </div>
    </Section>
  );
}
