import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Trash2, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Badge } from "@/components/Badges";
import { ConfirmDialog, Note, Section } from "@/components/setup/parts";
import { formatDate } from "@/lib/dates";
import { NotFoundError } from "@/lib/api";
import {
  MAX_MEMBER_NAME_LENGTH,
  PROJECT_ROLES,
  addMemberIntent,
  describeSetupError,
  isLastPm,
  isTransientError,
  normalizeInitials,
  roleChangeWarnings,
  roleLabel,
  sameEmail,
  validateEmail,
  validateInitials,
} from "@/lib/setup";

const TIMEOUT_MS = 8000;

function StatusBadge({ status }) {
  return status === "Active" ? (
    <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">Active</Badge>
  ) : (
    <Badge className="border-slate-200 bg-slate-50 text-slate-600" title="Hasn't signed in to this app yet">Invited</Badge>
  );
}

function RoleSelect({ value, onChange, disabled, label, id }) {
  return (
    <Select value={value ?? ""} onValueChange={onChange} disabled={disabled}>
      <SelectTrigger id={id} aria-label={label} className="h-8 w-28 bg-white">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {PROJECT_ROLES.map((r) => (
          <SelectItem key={r.value} value={r.value}>{r.label}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/**
 * A member's initials, edited in place: saved on Enter or when focus leaves, Escape restores
 * the saved value. `onSave(member, initials)` resolves to null when saved, or `{message, retry}`:
 * a refused value (retry false, e.g. taken) isn't resent until the text changes; a transient
 * failure (retry true: offline, timeout, server error) is resent on the next Enter or blur.
 */
function InitialsInput({ member, who, disabled, onSave }) {
  const saved = member.initials || "";
  const errorId = useId();
  const [draft, setDraft] = useState(saved);
  const [error, setError] = useState("");
  const [lastSaved, setLastSaved] = useState(saved);
  const saving = useRef(false);
  const rejected = useRef(null); // {value, message}: the last value the server refused
  if (saved !== lastSaved) {
    // the server value changed (saved here, or reloaded): show it
    setLastSaved(saved);
    setDraft(saved);
    setError("");
  }

  const commit = async () => {
    const next = normalizeInitials(draft);
    if (next === saved) {
      setDraft(saved);
      setError("");
      return;
    }
    const problem = validateInitials(next);
    if (problem) {
      setError(problem);
      return;
    }
    if (saving.current) return; // Enter, then the blur as the field disables: save once
    if (next === rejected.current?.value) {
      setError(rejected.current.message); // just refused: don't resend on every blur
      return;
    }
    saving.current = true;
    setDraft(next);
    try {
      const failure = await onSave(member, next);
      rejected.current = failure && !failure.retry ? { value: next, message: failure.message } : null;
      setError(!failure ? "" : failure.retry ? `${failure.message} Press Enter to try again.` : failure.message);
    } finally {
      saving.current = false;
    }
  };

  return (
    <div className="flex flex-col gap-1">
      <Input
        value={draft}
        maxLength={4}
        autoComplete="off"
        spellCheck={false}
        placeholder="—"
        disabled={disabled}
        onChange={(e) => {
          setDraft(e.target.value.toUpperCase());
          setError("");
        }}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commit();
          } else if (e.key === "Escape") {
            setDraft(saved);
            setError("");
          }
        }}
        aria-label={`Initials for ${who}`}
        aria-invalid={!!error || undefined}
        aria-describedby={error ? errorId : undefined}
        title="Used to suggest who an RFI goes to. Press Enter or click away to save."
        className="h-8 w-[4.5rem] bg-white font-medium uppercase tracking-wide tabular-nums"
      />
      {error ? (
        <p id={errorId} role="alert" className="max-w-[12rem] text-xs text-rose-700">
          {error}
        </p>
      ) : null}
    </div>
  );
}

const LAST_PM_WARNING =
  "They're the only PM on this project. Without a PM, only Admins can manage its people and settings.";

/**
 * The People section as it was before the NYA list (people-directory Task 8): shown only while
 * the API is older than the frontend (GET /people answers 404 during a deploy), so adding by
 * email and role changes keep working against the old routes.
 *
 * Who is on the project. Anyone with `manage_members` adds people by email, changes roles and
 * removes people; the server checks every change. Removing anyone asks first; so does demoting
 * the last PM, or a non-Admin PM demoting themselves (they lose project setup).
 * `onMembers(members)` reports the list after a successful read (the setup checklist's "Add a
 * PM"), null while (re)reading, false when the last read failed.
 */
export default function LegacyMembersSection({ api, me, canManage, onChanged, onToast, onMembers, notice = null, allowRemove = true }) {
  const emailId = useId();
  const nameId = useId();
  const roleId = useId();
  const [members, setMembers] = useState(null); // null = loading
  const [loadError, setLoadError] = useState("");
  // The checklist's view of the last read: "loading" (also a reload after a change), "ok" or
  // "failed". A failed reload keeps the list on screen but no longer counts as checked.
  const [check, setCheck] = useState("loading");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState("staff");
  const [formError, setFormError] = useState("");
  const [adding, setAdding] = useState(false);
  const [pending, setPending] = useState(null); // email being changed
  const [rowError, setRowError] = useState("");
  const [confirm, setConfirm] = useState(null); // {kind: "remove"|"demote", member, role?}
  // what the dialog shows: the last confirm target, kept while it animates closed
  const [shown, setShown] = useState(null);
  if (confirm && confirm !== shown) setShown(confirm);

  // the request and its reply only (state set in the continuation); load shows loading first
  const fetchMembers = useCallback(
    () =>
      api
        .get("/members", { timeoutMs: TIMEOUT_MS })
        .then((res) => {
          setMembers(Array.isArray(res?.members) ? res.members : []);
          setCheck("ok");
        })
        .catch((err) => {
          setCheck("failed");
          setLoadError(describeSetupError(err, "Couldn't load the people on this project."));
        }),
    [api]
  );
  const load = useCallback(() => {
    setLoadError("");
    setCheck("loading");
    return fetchMembers();
  }, [fetchMembers]);

  // a new api: back to loading during render, then the effect fetches
  const [loadFor, setLoadFor] = useState(api);
  if (loadFor !== api) {
    setLoadFor(api);
    setLoadError("");
    setCheck("loading");
  }
  useEffect(() => {
    fetchMembers();
  }, [fetchMembers]);

  useEffect(() => {
    onMembers?.(check === "ok" ? members : check === "failed" ? false : null);
  }, [members, check, onMembers]);

  const isMe = (m) => !!me?.upn && sameEmail(m.email, me.upn);

  const add = async (e) => {
    e.preventDefault();
    const problem = validateEmail(email);
    if (problem) {
      setFormError(problem);
      return;
    }
    const existing = members?.find((m) => sameEmail(m.email, email));
    const intent = addMemberIntent(existing, role, name);
    if (intent === "duplicate") {
      setFormError(
        existing.name
          ? `Already on this project as ${roleLabel(role)}.`
          : `Already on this project as ${roleLabel(role)}. Add a name to save it for them.`
      );
      return;
    }
    if (existing && intent !== "name" && roleChangeWarnings(members, existing, role, me)) {
      setConfirm({ kind: "demote", member: existing, role });
      return;
    }
    setAdding(true);
    setFormError("");
    try {
      const body = { email: email.trim(), role };
      if (name.trim()) body.name = name.trim();
      const saved = await api.post("/members", body, { timeoutMs: TIMEOUT_MS });
      const who = saved.name || saved.email;
      const initials = saved.initials ? ` (${saved.initials})` : "";
      const message = {
        add: `${who} added as ${roleLabel(saved.role)}${initials}.`,
        role: `${who} is now ${roleLabel(saved.role)}.`,
        name: `Name saved for ${who}${initials}.`,
        "role+name": `${who} is now ${roleLabel(saved.role)}${initials}.`,
      }[intent];
      onToast(message, "success");
      setEmail("");
      setName("");
      await load();
    } catch (err) {
      setFormError(describeSetupError(err, "Couldn't add that person — please try again."));
    } finally {
      setAdding(false);
    }
  };

  const changeRole = async (member, nextRole) => {
    setConfirm(null);
    setPending(member.email);
    setRowError("");
    // from the add form (after a confirm): keep the name typed there
    const fromForm = sameEmail(member.email, email);
    const typedName = fromForm && !member.name ? name.trim() : "";
    try {
      const body = { email: member.email, role: nextRole };
      if (typedName) body.name = typedName;
      const saved = await api.post("/members", body, { timeoutMs: TIMEOUT_MS });
      onToast(`${saved.name || member.email} is now ${roleLabel(nextRole)}.`, "success");
      if (fromForm) {
        setEmail("");
        setName("");
      }
      await load();
      if (isMe(member)) await onChanged(); // your own permissions may have changed
    } catch (err) {
      setRowError(describeSetupError(err, "Couldn't change that role — please try again."));
    } finally {
      setPending(null);
    }
  };

  const remove = async (member) => {
    setPending(member.email);
    setRowError("");
    try {
      await api.del(`/members/${encodeURIComponent(member.email)}`, { timeoutMs: TIMEOUT_MS });
      setConfirm(null);
      onToast(`${member.name || member.email} removed from the project.`, "success");
      await load();
      if (isMe(member)) await onChanged();
    } catch (err) {
      setConfirm(null);
      setRowError(
        err instanceof NotFoundError
          ? "They're no longer on this project."
          : describeSetupError(err, "Couldn't remove that person — please try again.")
      );
      load();
    } finally {
      setPending(null);
    }
  };

  /** Save typed initials: null once saved, else `{message, retry}` (retry: worth resending as is). */
  const saveInitials = async (member, initials) => {
    setPending(member.email);
    try {
      const saved = await api.patch(
        `/members/${encodeURIComponent(member.email)}`,
        { initials },
        { timeoutMs: TIMEOUT_MS }
      );
      onToast(`${member.name || member.email} now goes by ${saved.initials}.`, "success");
      await load();
      return null;
    } catch (err) {
      if (err instanceof NotFoundError) {
        load();
        return { message: "They're no longer on this project.", retry: false };
      }
      return {
        message: describeSetupError(err, "Couldn't save those initials."),
        retry: isTransientError(err),
      };
    } finally {
      setPending(null);
    }
  };

  const requestRole = (member, nextRole) => {
    if (nextRole === member.role) return;
    if (roleChangeWarnings(members, member, nextRole, me)) setConfirm({ kind: "demote", member, role: nextRole });
    else changeRole(member, nextRole);
  };

  const confirmMember = shown?.member;
  const confirmRole = shown?.role;
  const confirmName = confirmMember ? confirmMember.name || confirmMember.email : "";
  const lastPm = confirmMember ? isLastPm(members, confirmMember.email) : false;
  const selfLosesAccess = !!confirmMember && isMe(confirmMember) && !me?.isAdmin;
  const demoteWarnings = shown?.kind === "demote" ? roleChangeWarnings(members, confirmMember, confirmRole, me) : null;

  return (
    <Section
      id="people"
      title="People"
      description="Who can open this project. PMs manage people and settings; Staff review RFIs."
    >
      <div className="flex flex-col gap-4">
        {notice}
        {canManage ? (
          <form onSubmit={add} noValidate className="flex flex-wrap items-end gap-3">
            <div className="flex min-w-[16rem] flex-1 flex-col gap-1.5">
              <Label htmlFor={emailId}>Email</Label>
              <Input
                id={emailId}
                type="email"
                autoComplete="off"
                spellCheck={false}
                placeholder="name@company.com"
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  setFormError("");
                }}
                aria-invalid={!!formError || undefined}
                aria-describedby={`${emailId}-help`}
                className="bg-white"
              />
            </div>
            <div className="flex min-w-[12rem] flex-1 flex-col gap-1.5">
              <Label htmlFor={nameId}>
                Name <span className="font-normal text-slate-500">(optional)</span>
              </Label>
              <Input
                id={nameId}
                autoComplete="off"
                placeholder="First Last"
                maxLength={MAX_MEMBER_NAME_LENGTH}
                value={name}
                onChange={(e) => setName(e.target.value)}
                aria-describedby={`${emailId}-help`}
                className="bg-white"
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={roleId}>Role</Label>
              <RoleSelect id={roleId} value={role} onChange={setRole} disabled={adding} label="Role for the new person" />
            </div>
            <Button type="submit" disabled={adding || !email.trim()}>
              <UserPlus aria-hidden="true" />
              {adding ? "Adding…" : "Add person"}
            </Button>
            <p id={`${emailId}-help`} className={`basis-full text-xs ${formError ? "text-rose-700" : "text-slate-500"}`} role={formError ? "alert" : undefined}>
              {formError ||
                "Use the email they sign in with. They show as Invited until their first sign-in. A name sets their initials now; otherwise they're set when they first sign in."}
            </p>
          </form>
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

        {members === null && !loadError ? (
          <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading people">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-9 animate-pulse rounded-lg bg-slate-100 motion-reduce:animate-none" />
            ))}
          </div>
        ) : null}

        {members && members.length === 0 ? (
          <p className="rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-500">
            No one has been added yet. Add a PM first — they can add the rest of the team.
          </p>
        ) : null}

        {members && members.length > 0 ? (
          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full min-w-[46rem] text-sm">
              <thead className="bg-slate-50 text-left text-xs font-semibold text-slate-500">
                <tr>
                  <th scope="col" className="px-3 py-2 font-semibold">Name</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Initials</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Email</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Role</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Status</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Added</th>
                  {canManage && allowRemove ? <th scope="col" className="w-12 px-3 py-2"><span className="sr-only">Actions</span></th> : null}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {members.map((m) => {
                  const who = m.name || m.email;
                  const busy = pending === m.email;
                  return (
                    <tr key={m.email} className={busy ? "opacity-60" : undefined}>
                      <td className="px-3 py-2 font-medium text-slate-800">
                        {m.name || <span className="font-normal text-slate-500">—</span>}
                        {isMe(m) ? <span className="ml-1.5 text-xs font-normal text-slate-500">(you)</span> : null}
                      </td>
                      <td className="px-3 py-1.5 align-top">
                        {canManage ? (
                          <InitialsInput member={m} who={who} disabled={busy} onSave={saveInitials} />
                        ) : (
                          <span className="font-medium tracking-wide text-slate-700">
                            {m.initials || <span className="font-normal text-slate-500">—</span>}
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-slate-700">{m.email}</td>
                      <td className="px-3 py-1.5">
                        {canManage ? (
                          <RoleSelect value={m.role} onChange={(r) => requestRole(m, r)} disabled={busy} label={`Role for ${who}`} />
                        ) : (
                          roleLabel(m.role)
                        )}
                      </td>
                      <td className="px-3 py-2"><StatusBadge status={m.status} /></td>
                      <td className="px-3 py-2 text-slate-600">
                        <span>{formatDate(m.addedAt)}</span>
                        {m.addedBy ? <span className="block text-xs text-slate-500">by {m.addedBy}</span> : null}
                      </td>
                      {canManage && allowRemove ? (
                        <td className="px-2 py-1.5 text-right">
                          <Button
                            variant="ghost"
                            size="icon"
                            className="h-8 w-8 text-slate-500 hover:bg-rose-50 hover:text-rose-700"
                            onClick={() => setConfirm({ kind: "remove", member: m })}
                            disabled={busy}
                            aria-label={`Remove ${who}`}
                            title={`Remove ${who}`}
                          >
                            <Trash2 aria-hidden="true" />
                          </Button>
                        </td>
                      ) : null}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>

      <ConfirmDialog
        open={confirm?.kind === "remove"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`Remove ${confirmName}?`}
        confirmLabel={pending ? "Removing…" : "Remove"}
        destructive
        busy={!!pending}
        onConfirm={() => remove(confirmMember)}
      >
        <p>They lose access to this project. You can add them again later.</p>
        {lastPm ? <p className="font-medium text-amber-800">{LAST_PM_WARNING}</p> : null}
        {selfLosesAccess ? <p className="font-medium text-amber-800">This is you — you'll lose access to this project.</p> : null}
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm?.kind === "demote"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`Make ${confirmName} ${roleLabel(confirmRole)}?`}
        confirmLabel={`Make ${roleLabel(confirmRole)}`}
        busy={!!pending}
        onConfirm={() => changeRole(confirmMember, confirmRole)}
      >
        {demoteWarnings?.lastPm ? <p className="font-medium text-amber-800">{LAST_PM_WARNING}</p> : null}
        {demoteWarnings?.self ? (
          <p className="font-medium text-amber-800">
            This is you — as Staff you won't be able to open project setup or manage people here.
          </p>
        ) : null}
      </ConfirmDialog>
    </Section>
  );
}
