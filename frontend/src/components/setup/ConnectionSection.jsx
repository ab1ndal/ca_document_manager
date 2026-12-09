import React, { useCallback, useEffect, useState } from "react";
import { LogIn, RefreshCw, Unplug } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Block, ConfirmDialog, CopyValue, Facts, Note, StatusDot } from "@/components/setup/parts";
import { API_BASE } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { INTEGRATION_REMINDER, RECONNECT_WARNING, describeSetupError, describeSyncError } from "@/lib/setup";

const TIMEOUT_MS = 8000;

function account(conn, hasPlatformProject) {
  if (!conn.connected) return null;
  if (conn.accountName || conn.accountEmail) {
    return (
      <span>
        {conn.accountName || conn.accountEmail}
        {conn.accountName && conn.accountEmail ? <span className="text-slate-500"> · {conn.accountEmail}</span> : null}
      </span>
    );
  }
  return (
    <span className="text-slate-600">
      {hasPlatformProject
        ? "Not confirmed for this ACC project yet — reconnect to confirm it."
        : "Confirmed once an ACC project is chosen."}
    </span>
  );
}

/**
 * The project's ACC connection (OAuth only — no ACC username or password is ever asked for).
 * Admins (`connect`) can connect, reconnect and disconnect; PMs see the status.
 */
export default function ConnectionSection({ api, project, canConnect: canConnectRole, refreshKey, onChanged, onToast }) {
  const archived = project.status === "archived";
  const canConnect = canConnectRole && !archived; // the ACC sign-in refuses archived projects
  const [conn, setConn] = useState(null); // null = loading
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [confirm, setConfirm] = useState(null); // "reconnect" | "disconnect" | null

  // the request and its reply only (state set in the continuation); load clears the error first
  const fetchConn = useCallback(
    () =>
      api.get("/connection", { timeoutMs: TIMEOUT_MS }).then(
        (res) => {
          setConn(res);
        },
        (err) => {
          setConn(null);
          setLoadError(describeSetupError(err, "Couldn't load the ACC connection."));
        }
      ),
    [api]
  );
  const load = useCallback(() => {
    setLoadError("");
    return fetchConn();
  }, [fetchConn]);

  // a new api / refreshKey clears the error during render, then the effect fetches
  const [loadFor, setLoadFor] = useState({ api, refreshKey });
  if (loadFor.api !== api || !Object.is(loadFor.refreshKey, refreshKey)) {
    setLoadFor({ api, refreshKey });
    setLoadError("");
  }
  useEffect(() => {
    fetchConn();
  }, [fetchConn, refreshKey]);

  const startConnect = async () => {
    setBusy(true);
    setActionError("");
    try {
      const { startUrl } = await api.post("/connection/connect", {}, { timeoutMs: TIMEOUT_MS });
      window.location.assign(`${API_BASE}${startUrl}`); // ACC sign-in, back to this page
    } catch (err) {
      setActionError(describeSetupError(err, "Couldn't start the ACC sign-in — please try again."));
      setBusy(false);
      setConfirm(null);
    }
  };

  const disconnect = async () => {
    setBusy(true);
    setActionError("");
    try {
      await api.post("/connection/disconnect", {}, { timeoutMs: TIMEOUT_MS });
      setConfirm(null);
      onToast("ACC disconnected.", "success");
      await Promise.all([load(), onChanged()]);
    } catch (err) {
      setConfirm(null);
      setActionError(describeSetupError(err, "Couldn't disconnect ACC — please try again."));
    } finally {
      setBusy(false);
    }
  };

  const connected = !!conn?.connected;
  const hasPlatformProject = !!project.platformProject;
  const errorText = describeSyncError(conn?.lastError);
  // older servers send no id: the Copy field is hidden, the reminder text stays
  const clientId = typeof conn?.apsClientId === "string" && conn.apsClientId ? conn.apsClientId : "";
  const copyId = clientId ? <CopyValue value={clientId} name="Client id" label="App client id to allow in ACC" onToast={onToast} /> : null;
  // The one "allow our app in ACC" note: while connecting is still to do (not connected, or
  // connected but no ACC project picked yet), and whenever the account is not confirmed for the
  // picked ACC project or the last error says the app isn't allowed (`integration_required`).
  const identified = !!(conn?.accountName || conn?.accountEmail);
  const integrationError = String(conn?.lastError ?? "").includes("integration_required");
  const showAllowNote = canConnect && (!connected || !hasPlatformProject || !identified || integrationError);

  // Archived projects can still be disconnected (clean-up), never connected.
  const actions = canConnectRole && conn ? (
    connected ? (
      <>
        {canConnect ? (
          <Button variant="outline" size="sm" onClick={() => setConfirm("reconnect")} disabled={busy}>
            <RefreshCw aria-hidden="true" />
            Reconnect
          </Button>
        ) : null}
        <Button
          variant="ghost"
          size="sm"
          className="text-rose-700 hover:bg-rose-50 hover:text-rose-800"
          onClick={() => setConfirm("disconnect")}
          disabled={busy}
        >
          <Unplug aria-hidden="true" />
          Disconnect
        </Button>
      </>
    ) : canConnect ? (
      <Button size="sm" onClick={startConnect} disabled={busy}>
        <LogIn aria-hidden="true" />
        {busy ? "Opening ACC…" : "Connect ACC"}
      </Button>
    ) : null
  ) : null;

  return (
    <Block
      id="connection"
      title="Connection"
      description="The Autodesk account this project syncs through. Sign-in happens on Autodesk's site; we never ask for ACC passwords."
      actions={actions}
    >
      {conn === null && !loadError ? (
        <div className="flex flex-col gap-2.5" aria-busy="true" aria-label="Loading the ACC connection">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-4 w-2/3 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" />
          ))}
        </div>
      ) : null}

      {loadError ? (
        <Note tone="error">
          {loadError}{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={load}>
            Try again
          </button>
        </Note>
      ) : null}

      {conn ? (
        <div className="flex flex-col gap-4">
          <Facts
            rows={[
              {
                label: "Status",
                value: connected ? <StatusDot tone="emerald">Connected</StatusDot> : <StatusDot tone="rose">Not connected</StatusDot>,
              },
              { label: "Account", value: account(conn, hasPlatformProject) },
              {
                label: "Connected by",
                value: conn.connectedBy
                  ? `${conn.connectedBy}${conn.connectedAt ? ` · ${formatDateTime(conn.connectedAt)}` : ""}`
                  : null,
              },
              { label: "Last sync", value: conn.lastSyncAt ? formatDateTime(conn.lastSyncAt) : <span className="text-slate-500">Not synced yet</span> },
              {
                label: "Sync problems",
                value: errorText ? (
                  <span className="text-amber-800">{errorText}</span>
                ) : conn.lastSyncAt ? (
                  <StatusDot tone="emerald">No problems in the latest syncs</StatusDot>
                ) : (
                  <span className="text-slate-500">Waiting for the first sync</span>
                ),
              },
            ]}
          />
          {showAllowNote ? (
            <Note tone="info">
              <div className="flex flex-col gap-2">
                <span className="font-medium text-slate-900">App to allow in ACC</span>
                <span>{INTEGRATION_REMINDER}</span>
                {copyId}
              </div>
            </Note>
          ) : null}
          {canConnectRole && archived ? (
            <p className="text-sm text-slate-500">Archived projects don't sync. Set the status back to Setting up or Active to connect ACC.</p>
          ) : null}
        </div>
      ) : null}

      {actionError ? <Note tone="error" className="mt-4">{actionError}</Note> : null}

      <ConfirmDialog
        open={confirm === "reconnect"}
        onOpenChange={(open) => setConfirm(open ? "reconnect" : null)}
        title="Reconnect ACC?"
        confirmLabel={busy ? "Opening ACC…" : "Continue to ACC sign-in"}
        busy={busy}
        onConfirm={startConnect}
      >
        <p>{RECONNECT_WARNING}</p>
        <p>You'll sign in on Autodesk's site and come back here.</p>
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm === "disconnect"}
        onOpenChange={(open) => setConfirm(open ? "disconnect" : null)}
        title="Disconnect ACC?"
        confirmLabel={busy ? "Disconnecting…" : "Disconnect"}
        destructive
        busy={busy}
        onConfirm={disconnect}
      >
        <p>Syncing for this project stops until an Admin connects again. RFIs already synced stay visible.</p>
      </ConfirmDialog>
    </Block>
  );
}
