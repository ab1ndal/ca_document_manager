import React, { useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import Toaster from "@/components/Toaster";
import { toastMsByKind, useToast } from "@/hooks/useToast";
import {
  firmPersonAudit, isAbortError, linkFirmPerson, reviewFirmPeople, setFirmStatus, updateFirmPerson,
} from "@/lib/api";
import { ptText } from "@/lib/admin";
import {
  STATUS_HELP, describeFirmError, entraText, envRoleOf, firmStatusText, initialsConfirmText,
  leftConfirmText, projectLine, suggestionText,
} from "@/lib/firmPeople";
import { ConfirmDialog } from "./parts";

function Block({ title, children, id }) {
  return (
    <section aria-labelledby={id} className="border-t border-nya-rule px-6 py-4">
      <h3 id={id} className="mb-2 text-sm font-semibold text-slate-900">{title}</h3>
      {children}
    </section>
  );
}

function Fact({ label, children }) {
  return (
    <div className="grid grid-cols-[9rem_1fr] gap-3 py-1 text-sm">
      <dt className="text-slate-600">{label}</dt>
      <dd className="min-w-0 break-words text-slate-900">{children || "–"}</dd>
    </div>
  );
}

const ENTRA_STATE = { enabled: "Enabled", disabled: "Disabled", missing: "Not in Entra any more", unknown: "Not known" };
const isMe = (p, me) => {
  const mine = (me?.upn || "").toLowerCase();
  return !!mine && [p?.upn, p?.email].some((e) => (e || "").toLowerCase() === mine);
};

/** The person's last 20 firm-wide changes (worded by the server, never ids); keyed by person + version. */
function RecentChanges({ api, personId }) {
  const [state, setState] = useState({ entries: null, error: null });
  useEffect(() => {
    const ctrl = new AbortController();
    firmPersonAudit(api, personId, { signal: ctrl.signal })
      .then((res) => setState({ entries: res?.entries || [], error: null }))
      .catch((e) => { if (!isAbortError(e)) setState({ entries: null, error: e }); });
    return () => ctrl.abort();
  }, [api, personId]);
  if (state.error) return <p className="text-sm text-slate-600">Couldn&apos;t read the recent changes.</p>;
  if (!state.entries) return <p role="status" className="text-sm text-slate-600">Loading the recent changes…</p>;
  if (!state.entries.length) return <p className="text-sm text-slate-600">No changes recorded yet.</p>;
  return (
    <ol className="flex flex-col gap-2">
      {state.entries.map((e, i) => (
        <li key={`${e.at}-${i}`} className="text-sm">
          <p className="text-slate-900">{e.summary}</p>
          <p className="text-xs text-slate-600 tabular-nums">{ptText(e.at)}{e.by ? ` · ${e.by === "system" ? "the app" : e.by}` : ""}</p>
        </li>
      ))}
    </ol>
  );
}

/**
 * One person on the NYA list (Admins): the name shown in the app, NYA-wide initials, the review
 * decision, the NYA status (staged by the radios, applied by "Save status"), projects, Entra facts
 * and recent changes. Messages show inside the sheet (`Toaster inline`). `onSaved(person)` after a
 * write; `onStale()` when someone changed them meanwhile (the page reloads the list).
 */
export default function FirmPersonSheet({
  api, person, people = [], me, domains = [], envRoles, onClose, onCloseAutoFocus, onSaved, onStale, onOpenProjectSetup,
}) {
  const p = person;
  const { toasts, toast, dismissToast, holdToast } = useToast({ durationMs: toastMsByKind });
  const [name, setName] = useState("");
  const [initials, setInitials] = useState("");
  const [status, setStatus] = useState("active");
  const [busy, setBusy] = useState("");
  const [confirm, setConfirm] = useState(null);
  const ids = { name: useId(), initials: useId(), status: useId(), h: useId() };
  const pid = p?.id;

  // reset on another person / a new version only (during render, so no stale first paint)
  const [formFor, setFormFor] = useState(null);
  if (!formFor || formFor[0] !== pid || formFor[1] !== p?.version) {
    setFormFor([pid, p?.version]);
    setName(p?.nameOverride || "");
    setInitials(p?.initials || "");
    setStatus(p?.firmStatus || "active");
    setConfirm(null);
  }

  const run = async (key, call, done) => {
    setBusy(key);
    try {
      const res = await call();
      const next = res?.people ? res.people.find((x) => x.id === pid) : res;
      if (next) onSaved?.(next);
      toast(done, "success");
    } catch (e) {
      if (e?.body?.error === "stale_person") onStale?.();
      toast(describeFirmError(e, "Couldn't save that change. Please try again.", people), "error");
    } finally {
      setBusy("");
    }
  };

  if (!p) return null;

  const self = isMe(p, me);
  const entraName = p.displayName || [p.givenName, p.surname].filter(Boolean).join(" ");
  const saveName = () => run("name", () => updateFirmPerson(api, p.id, { version: p.version, name: name.trim() }),
    name.trim() ? "Name saved. It shows on every project." : "The Entra name shows again.");
  const saveInitials = () => {
    const next = initials.trim().toUpperCase();
    if (!next || next === p.initials) return;
    setConfirm({
      title: `Change the NYA initials to ${next}?`,
      body: initialsConfirmText(p, next),
      action: "Change initials",
      run: () => run("initials", () => updateFirmPerson(api, p.id, { version: p.version, initials: next }), `Initials changed to ${next}.`),
    });
  };
  const applyStatus = () => run("status", () => setFirmStatus(api, p.id, status, p.version), `${p.name || "They"}: ${firmStatusText(status)}.`);
  const saveStatus = () => {
    if (status === p.firmStatus) return;
    if (status === "left") {
      setConfirm({
        title: `Mark ${p.name || "them"} as left NYA?`,
        body: leftConfirmText(p, { envRole: envRoleOf(p, envRoles) }).join(" "),
        action: "Mark as left NYA",
        run: applyStatus,
      });
      return;
    }
    applyStatus();
  };
  const review = (state, done) => run("review", () => reviewFirmPeople(api, [{ id: p.id, state, version: p.version }]), done);
  const link = (decision) => run("link", () => linkFirmPerson(api, p.id, decision, p.version),
    decision === "same" ? "Linked to their Microsoft Entra account." : "Kept apart. The next refresh adds the new account for review.");
  const reason = suggestionText(p, domains);
  const onProjects = (p.projects || []).length > 0;

  return (
    <Sheet open onOpenChange={(open) => (open ? null : onClose())}>
      <SheetContent closeLabel="Close" onCloseAutoFocus={onCloseAutoFocus} className="overflow-y-auto">
        <SheetHeader className="px-6 pb-3 pt-5">
          <SheetTitle className="pr-10 text-lg">{p.name || "Unnamed person"}{p.initials ? <span className="ml-2 font-normal text-slate-600">{p.initials}</span> : null}</SheetTitle>
          <SheetDescription className="text-slate-600">
            {[firmStatusText(p.firmStatus), p.jobTitle, p.department].filter(Boolean).join(" · ")}
          </SheetDescription>
        </SheetHeader>
        <Toaster toasts={toasts} onDismiss={dismissToast} onHold={holdToast} inline />

        {p.linkCheck ? (
          <Block title="Check: same person?" id={`${ids.h}-link`}>
            <p className="mb-3 text-sm text-slate-700">
              A newer Microsoft Entra account uses this person&apos;s email. Is it the same person?
            </p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" onClick={() => link("same")} disabled={!!busy}>Same person</Button>
              <Button size="sm" variant="outline" onClick={() => link("new")} disabled={!!busy}>New person</Button>
            </div>
          </Block>
        ) : null}

        {p.reviewState !== "kept" ? (
          <Block title={p.reviewState === "new" ? "To review" : "Not NYA staff"} id={`${ids.h}-review`}>
            {reason ? <p className="mb-2 text-sm text-slate-700">Suggested to leave out: {reason}.</p> : null}
            <div className="flex flex-wrap gap-2">
              {p.reviewState === "new" ? (
                <>
                  <Button size="sm" onClick={() => review("kept", "Kept in the NYA list. PMs can add them to projects now.")} disabled={!!busy}>Keep in the NYA list</Button>
                  <Button size="sm" variant="outline" onClick={() => review("excluded", "Marked not NYA staff. Bring them back any time under Not NYA staff.")} disabled={!!busy || onProjects}>Not NYA staff</Button>
                </>
              ) : (
                <Button size="sm" variant="outline" onClick={() => review("new", "Moved back to review.")} disabled={!!busy}>Bring back to review</Button>
              )}
            </div>
            {p.reviewState === "new" && onProjects ? (
              <p className="mt-2 text-xs text-slate-600">On a project, so they can&apos;t be marked not NYA staff. Mark them inactive there instead.</p>
            ) : null}
          </Block>
        ) : null}

        <Block title="Name" id={`${ids.h}-name`}>
          <dl><Fact label="In Microsoft Entra">{entraName}</Fact></dl>
          <div className="mt-2 flex flex-col gap-1">
            <label htmlFor={ids.name} className="text-sm font-medium text-slate-800">Name shown in the app</label>
            <div className="flex gap-2">
              <Input id={ids.name} value={name} onChange={(e) => setName(e.target.value)} placeholder={entraName || "Name"} maxLength={200} />
              <Button size="sm" variant="outline" className="h-9" onClick={saveName} disabled={!!busy || name.trim() === (p.nameOverride || "")}>Save</Button>
            </div>
            <p className="text-xs text-slate-600">Leave it empty to show the Entra name. A change shows on every project and in the activity log.</p>
          </div>
        </Block>

        <Block title="Initials" id={`${ids.h}-initials`}>
          {!p.initials && p.reviewState === "kept" ? <p className="mb-2 text-sm text-amber-900">Initials needed: they show on no project until set.</p> : null}
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.initials} className="text-sm font-medium text-slate-800">NYA-wide initials</label>
            <div className="flex gap-2">
              <Input id={ids.initials} value={initials} onChange={(e) => setInitials(e.target.value)} maxLength={4} className="w-28 uppercase" />
              <Button size="sm" variant="outline" className="h-9" onClick={saveInitials} disabled={!!busy || !initials.trim() || initials.trim().toUpperCase() === (p.initials || "")}>Change…</Button>
            </div>
            <p className="text-xs text-slate-600">Old initials stay reserved for them. Projects with project-only initials keep those.</p>
          </div>
        </Block>

        <Block title="Status at NYA" id={ids.status}>
          <RadioGroup value={status} onValueChange={setStatus} aria-labelledby={ids.status} className="gap-3">
            {["active", "inactive", "left"].map((s) => {
              const locked = self && s !== "active";
              return (
                <div key={s} className="flex items-start gap-3">
                  <RadioGroupItem id={`${ids.status}-${s}`} value={s} disabled={locked} className="mt-0.5" aria-describedby={`${ids.status}-${s}-help`} />
                  <div>
                    <label htmlFor={`${ids.status}-${s}`} className="text-sm font-medium text-slate-900">{firmStatusText(s)}</label>
                    <p id={`${ids.status}-${s}-help`} className="text-xs text-slate-600">{STATUS_HELP[s]}</p>
                  </div>
                </div>
              );
            })}
          </RadioGroup>
          {self ? <p className="mt-2 text-xs text-slate-600">You can&apos;t change your own status.</p> : null}
          <Button size="sm" className="mt-3" onClick={saveStatus} disabled={!!busy || status === p.firmStatus}>Save status</Button>
        </Block>

        <Block title="Projects" id={`${ids.h}-projects`}>
          {onProjects ? (
            <ul className="flex flex-col gap-1">
              {p.projects.map((pr) => (
                <li key={pr.projectId} className="text-sm">
                  {onOpenProjectSetup ? (
                    <Button variant="link" className="h-auto p-0 text-left text-sm text-sky-800" onClick={() => onOpenProjectSetup(pr.projectId)}>
                      {projectLine(pr)}
                    </Button>
                  ) : projectLine(pr)}
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-slate-600">On no project. PMs add people on Project setup.</p>}
        </Block>

        <Block title="Microsoft Entra" id={`${ids.h}-entra`}>
          <dl>
            <Fact label="Account">{entraText(p) || ENTRA_STATE[p.entraState] || "Not known"}</Fact>
            <Fact label="Last seen in Entra">{ptText(p.entraSeenAt)}</Fact>
            <Fact label="Sign-in name">{p.upn}</Fact>
            <Fact label="Email">{p.email}</Fact>
          </dl>
        </Block>

        <Block title="Recent changes" id={`${ids.h}-recent`}>
          <RecentChanges key={`${p.id}:${p.version}`} api={api} personId={p.id} />
        </Block>
        <ConfirmDialog confirm={confirm} onClose={() => setConfirm(null)} />
      </SheetContent>
    </Sheet>
  );
}
