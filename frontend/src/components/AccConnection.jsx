import React, { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { API_BASE } from "@/lib/api";

const TIMEOUT_MS = 8000;

/**
 * ACC connection state. Admins can Connect/Reconnect (server-side OAuth start URL) and
 * Disconnect; everyone else sees status only. Reports `connected` upward for the banner.
 */
export default function AccConnection({ api, isAdmin, onStatus, onToast, refreshKey }) {
  const [status, setStatus] = useState(null); // {connected, accountName} | null (unknown)
  const [busy, setBusy] = useState(false);

  const loadStatus = useCallback(async () => {
    try {
      const s = await api.get("/api/acc/status", { timeoutMs: TIMEOUT_MS });
      setStatus(s);
      onStatus?.(!!s?.connected);
    } catch {
      setStatus(null); // unknown: don't claim disconnected when the API is just unreachable
    }
  }, [api, onStatus]);

  useEffect(() => {
    loadStatus();
  }, [loadStatus, refreshKey]);

  const connect = async () => {
    setBusy(true);
    try {
      const { startUrl } = await api.post("/api/acc/connect", {}, { timeoutMs: TIMEOUT_MS });
      window.location.assign(`${API_BASE}${startUrl}`);
    } catch {
      onToast?.("Couldn't start the ACC connection — please try again.", "error");
      setBusy(false);
    }
  };

  const disconnect = async () => {
    if (!window.confirm("Disconnect ACC? Syncing stops until an admin reconnects.")) return;
    setBusy(true);
    try {
      await api.post("/api/acc/disconnect", {}, { timeoutMs: TIMEOUT_MS });
      await loadStatus();
    } catch {
      onToast?.("Couldn't disconnect ACC — please try again.", "error");
    } finally {
      setBusy(false);
    }
  };

  const connected = !!status?.connected;
  const label = status === null ? "ACC status unknown" : connected ? `ACC: ${status.accountName || "connected"}` : "ACC disconnected";

  return (
    <div className="flex items-center gap-2">
      <div className="flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1.5 text-sm" role="status">
        <span className={`h-2.5 w-2.5 rounded-full ${status === null ? "bg-slate-300" : connected ? "bg-emerald-500" : "bg-rose-500"}`} aria-hidden="true" />
        <span className="max-w-[220px] truncate font-medium" title={label}>{label}</span>
      </div>
      {isAdmin ? (
        <>
          <Button variant="outline" size="sm" onClick={connect} disabled={busy}>
            {connected ? "Reconnect" : "Connect ACC"}
          </Button>
          {connected ? (
            <Button variant="ghost" size="sm" onClick={disconnect} disabled={busy}>
              Disconnect
            </Button>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
