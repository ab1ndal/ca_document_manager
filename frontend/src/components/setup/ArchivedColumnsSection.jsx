import React, { useCallback, useEffect, useState } from "react";
import { Download, RotateCcw, Archive } from "lucide-react";
import { DEFAULT_KIND, kindUi, normalizeKind } from "@/lib/itemKinds";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Note, Section } from "@/components/setup/parts";
import {
  archiveInternalColumn,
  internalColumnValues,
  listInternalColumns,
  restoreInternalColumn,
  updateInternalColumn,
} from "@/lib/api";
import {
  EMPTY_TEXT,
  LOAD_FAILED,
  ORPHANED_HELP,
  RESTORE_HELP,
  actionErrorText,
  archivedWords,
  buildValuesWorkbook,
  columnFacts,
  exportFileName,
  restoreBlock,
  splitColumns,
} from "@/lib/archivedColumns";
import { downloadXlsx } from "@/lib/download";
import { loadExcel as defaultLoadExcel } from "@/lib/loadExcel";
import { loadFieldSource } from "@/lib/fieldCatalog";
import { nameError } from "@/lib/internalColumnsPanel";

const VALUES_TIMEOUT_MS = 30000;
const EXPORT_FAILED = "The values couldn't be exported. Try again.";

/**
 * Project setup (edit_settings): archived NYA columns, plus columns whose view was deleted but
 * that were never archived. Restore brings a column back with its values; Export values saves
 * every value of one column to a one-sheet workbook (the server audits the read).
 * `loadExcel` / `save` are injectable for tests.
 */
export default function ArchivedColumnsSection({
  api,
  projectId,
  kind = DEFAULT_KIND,
  onToast,
  loadExcel = defaultLoadExcel,
  save = downloadXlsx,
}) {
  const [state, setState] = useState({ status: "loading", columns: [] });
  const [busy, setBusy] = useState(null); // `${action}:${id}`
  const [problems, setProblems] = useState({}); // id -> {text, rename}

  const load = useCallback(async () => {
    try {
      const columns = await listInternalColumns(api, { all: true, kind }, { timeoutMs: 15000 });
      setState({ status: "ready", columns });
    } catch (err) {
      console.error("Failed to load archived NYA columns:", err);
      setState((s) => ({ ...s, status: "error" }));
    }
  }, [api, kind]);

  useEffect(() => {
    load();
  }, [load]);

  const refreshFieldSource = () => {
    // the main page reads its NYA columns from this cache: a restored one shows up there
    loadFieldSource(api, projectId, undefined, kind).catch((err) => console.warn("Field source reload failed:", err));
  };

  const run = async (action, column, fn) => {
    setBusy(`${action}:${column.id}`);
    setProblems((p) => {
      const next = { ...p };
      delete next[column.id];
      return next;
    });
    try {
      await fn();
      return true;
    } catch (err) {
      const code = err?.body?.error;
      setProblems((p) => ({ ...p, [column.id]: { text: action === "export" ? EXPORT_FAILED : actionErrorText(err), rename: code === "duplicate_name" } }));
      if (code === "conflict" || code === "stale_internal_column") load();
      return false;
    } finally {
      setBusy(null);
    }
  };

  const restore = (column) =>
    run("restore", column, async () => {
      await restoreInternalColumn(api, column.id, column.version);
      onToast?.(`${column.name} is back, with its values.`, "success");
      await load();
      refreshFieldSource();
    });

  const archive = (column) =>
    run("archive", column, async () => {
      await archiveInternalColumn(api, column.id, column.version);
      onToast?.(`${column.name} archived. Its values are kept.`, "success");
      await load();
      refreshFieldSource();
    });

  const rename = (column, name) =>
    run("rename", column, async () => {
      await updateInternalColumn(api, column.id, { version: column.version, name });
      onToast?.(`Renamed to ${name}.`, "success");
      await load();
    });

  const exportValues = (column) =>
    run("export", column, async () => {
      const out = await internalColumnValues(api, column.id, { timeoutMs: VALUES_TIMEOUT_MS });
      const Excel = await loadExcel();
      const wb = buildValuesWorkbook(Excel, out?.column ?? column, out?.values);
      save(await wb.xlsx.writeBuffer(), exportFileName(column.name));
    });

  const { archived, orphaned } = splitColumns(state.columns);
  const rowProps = { busy, problems, onExport: exportValues, onRename: rename };

  return (
    <Section
      id="archived-columns"
      title={normalizeKind(kind) === DEFAULT_KIND ? "Archived NYA columns" : `Archived NYA columns · ${kindUi(kind).countOne} columns`}
      description={RESTORE_HELP}
    >
      {state.status === "loading" ? (
        <p className="text-sm text-slate-500">Loading archived NYA columns…</p>
      ) : state.status === "error" ? (
        <Note tone="error">
          {LOAD_FAILED}{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={load}>
            Try again
          </button>
        </Note>
      ) : (
        <div className="space-y-6">
          {archived.length ? (
            <ul className="divide-y divide-slate-100" aria-label="Archived NYA columns">
              {archived.map((c) => (
                <ColumnRow key={c.id} column={c} {...rowProps} primary={{ kind: "restore", onClick: restore }} />
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-500">{EMPTY_TEXT}</p>
          )}
          {orphaned.length ? (
            <div>
              <h4 className="text-sm font-semibold text-slate-900">View deleted, not archived</h4>
              <p className="mt-0.5 text-sm text-slate-500">{ORPHANED_HELP}</p>
              <ul className="mt-2 divide-y divide-slate-100" aria-label="View deleted, not archived">
                {orphaned.map((c) => (
                  <ColumnRow key={c.id} column={c} {...rowProps} primary={{ kind: "archive", onClick: archive }} />
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      )}
    </Section>
  );
}

function ColumnRow({ column, busy, problems, primary, onExport, onRename }) {
  const blocked = primary.kind === "restore" ? restoreBlock(column) : null;
  const problem = problems[column.id];
  const working = busy?.endsWith(`:${column.id}`);
  const reasonId = `restore-reason-${column.id}`;
  return (
    <li className="py-3 first:pt-0 last:pb-0">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-6">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-slate-900">{column.name}</p>
          <p className="mt-0.5 text-sm tabular-nums text-slate-500">{columnFacts(column)}</p>
          {column.archivedAt ? <p className="text-xs text-slate-500">{archivedWords(column)}</p> : null}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={working}
            onClick={() => onExport(column)}
          >
            <Download aria-hidden="true" />
            {busy === `export:${column.id}` ? "Exporting…" : "Export values"}
          </Button>
          {primary.kind === "restore" ? (
            <Button
              size="sm"
              disabled={working || !!blocked}
              aria-describedby={blocked ? reasonId : undefined}
              onClick={() => primary.onClick(column)}
            >
              <RotateCcw aria-hidden="true" />
              {busy === `restore:${column.id}` ? "Restoring…" : "Restore"}
            </Button>
          ) : (
            <Button size="sm" variant="outline" disabled={working} onClick={() => primary.onClick(column)}>
              <Archive aria-hidden="true" />
              {busy === `archive:${column.id}` ? "Archiving…" : "Archive"}
            </Button>
          )}
        </div>
      </div>
      {blocked ? (
        <p id={reasonId} className="mt-1 text-xs text-slate-500">
          {blocked}; Restore is off. Export keeps its values reachable.
        </p>
      ) : null}
      {problem ? (
        <Note tone="error" className="mt-2">
          {problem.text}
          {problem.rename ? <RenameForm column={column} busy={working} onRename={onRename} /> : null}
        </Note>
      ) : null}
    </li>
  );
}

function RenameForm({ column, busy, onRename }) {
  const [name, setName] = useState(column.name);
  const error = nameError(name);
  const inputId = `rename-${column.id}`;
  return (
    <form
      className="mt-2 flex flex-wrap items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!error && name.trim() !== column.name) onRename(column, name.trim());
      }}
    >
      <label htmlFor={inputId} className="sr-only">New name for {column.name}</label>
      <Input id={inputId} value={name} onChange={(e) => setName(e.target.value)} className="h-8 w-56 bg-white" />
      <Button type="submit" size="sm" variant="outline" disabled={busy || !!error || name.trim() === column.name}>
        Rename
      </Button>
    </form>
  );
}
