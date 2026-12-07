import React, { useCallback, useEffect, useState } from "react";
import { Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { isAbortError } from "@/lib/api";
import { describeAdminError, fetchSettings, hoursText } from "@/lib/admin";
import { ErrorLine, Loading, Section } from "./parts";

const yesNo = (v) => (v ? "Yes" : "No");
const seconds = (v) => (v == null ? "–" : `${v} s`);
const list = (v) => (Array.isArray(v) && v.length ? v.join(", ") : "None");

/** [section, [[label, (settings) => text, copy?], ...]]: an explicit allow-list of what is shown. */
const GROUPS = [
  ["Server", [
    ["App version", (s) => s.appVersion],
    ["Environment", (s) => (s.appEnv === "dev" ? "Development" : "Production")],
    ["Sign-in", (s) => (s.authMode === "dev" ? "Development sign-in" : "Microsoft Entra")],
    ["Frontend origins", (s) => list(s.frontendOrigins)],
  ]],
  ["Database", [
    ["Kind", (s) => (s.databaseKind === "local" ? "Local" : "Azure")],
    ["Host", (s) => `${s.databaseHost}${s.databasePort ? `:${s.databasePort}` : ""}`],
    ["Database", (s) => s.databaseName],
  ]],
  ["Autodesk (APS)", [
    ["Client id", (s) => s.apsClientId, true],
    ["Redirect URI", (s) => s.apsRedirectUri],
  ]],
  ["Firm roles", [
    ["Admins", (s) => list(s.firmAdmins)],
    ["Principals", (s) => list(s.firmPrincipals)],
  ]],
  ["NYA list", [
    ["Source", (s) => (s.firmDirectorySource === "graph" ? "Microsoft Entra (daily refresh)" : "Off (users file and manual adds)")],
    ["Daily refresh at", (s) => (s.firmDirectoryRefreshHourPt == null ? "–" : `${String(s.firmDirectoryRefreshHourPt).padStart(2, "0")}:00 PT`)],
    ["NYA email domains", (s) => list(s.firmEmailDomains)],
  ]],
  ["Token encryption", [
    ["Keys configured", (s) => String(s.tokenEncryptionKeys ?? 0)],
    ["Plaintext tokens allowed", (s) => yesNo(s.tokenPlaintextAllowed)],
  ]],
  ["Sync scheduler", [
    ["Enabled", (s) => yesNo(s.schedulerEnabled)],
    ["Incremental every", (s) => seconds(s.syncEverySeconds)],
    ["Full sync every", (s) => seconds(s.fullSyncEverySeconds)],
    ["Incremental hours", (s) => hoursText(s.incrementalSyncHoursPt) || "–"],
    ["Full sync hours", (s) => hoursText(s.fullSyncHoursPt) || "–"],
    ["Syncs at once (max)", (s) => (s.maxConcurrentSyncs == null ? "–" : String(s.maxConcurrentSyncs))],
  ]],
  ["Views", [
    ["Background warm-up", (s) => yesNo(s.viewPrewarm)],
    ["Warm-up connections", (s) => String(s.prewarmPoolSize ?? "–")],
    ["Wait for a group build", (s) => seconds(s.groupBuildWaitSeconds)],
    ["FIELD_CATALOG_SOURCE set (ignored)", (s) => yesNo(s.fieldCatalogSourceIgnored)],
  ]],
];

/** Settings tab: the server's effective settings (never secrets: the server sends an allow-list). */
export default function SettingsOverview({ api, toast }) {
  const [state, setState] = useState({ data: null, error: null });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    fetchSettings(api, { signal: ctrl.signal })
      .then((data) => setState({ data, error: null }))
      .catch((e) => { if (!isAbortError(e)) setState({ data: null, error: e }); });
    return () => ctrl.abort();
  }, [api, attempt]);

  const copy = useCallback(async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      toast("Copied the client id.", "success");
    } catch {
      toast("Couldn't copy; select the text and copy it instead.", "error");
    }
  }, [toast]);

  if (state.error) {
    return <ErrorLine message={describeAdminError(state.error, "the settings")} onRetry={() => { setState({ data: null, error: null }); setAttempt((n) => n + 1); }} />;
  }
  if (!state.data) return <Loading label="Loading the settings…" />;
  const s = state.data;

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      {GROUPS.map(([title, rows]) => (
        <Section key={title} title={title}>
          <dl className="px-4 py-2">
            {rows.map(([label, get, canCopy]) => {
              const value = get(s);
              return (
                <div key={label} className="grid grid-cols-1 gap-x-4 py-1.5 text-sm sm:grid-cols-[13rem_1fr]">
                  <dt className="text-slate-600">{label}</dt>
                  <dd className="flex min-w-0 items-center gap-2 break-words text-slate-900">
                    <span className="min-w-0 break-all">{value ?? "–"}</span>
                    {canCopy && value ? (
                      <Button variant="ghost" size="sm" className="h-7 px-2" onClick={() => copy(value)} aria-label="Copy the client id">
                        <Copy aria-hidden="true" />
                      </Button>
                    ) : null}
                  </dd>
                </div>
              );
            })}
          </dl>
        </Section>
      ))}
    </div>
  );
}
