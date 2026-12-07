import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { Search, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Badge } from "@/components/Badges";
import { ConfirmDialog, Note, Section } from "@/components/setup/parts";
import AddPeopleDialog from "@/components/setup/AddPeopleDialog";
import LegacyMembersSection from "@/components/setup/LegacyMembersSection";
import PersonRowMenu from "@/components/setup/PersonRowMenu";
import { EditPersonDialog, ProjectInitialsDialog } from "@/components/setup/PersonEditDialogs";
import { usePeople } from "@/hooks/usePeople";
import { setPersonActive } from "@/lib/api";
import { fold, searchKey, sortPeople } from "@/lib/people";
import {
  PEOPLE_FILTERS,
  PEOPLE_SEARCH_FROM,
  PROJECT_ROLES,
  describePeopleError,
  filterPeople,
  isLastPm,
  markInactiveText,
  markedInactiveToast,
  peopleFilterCounts,
  personName,
  personStatusWords,
  personTag,
  roleChangeWarnings,
  roleLabel,
  sameEmail,
} from "@/lib/setup";

const TIMEOUT_MS = 8000;
export const OLD_API_NOTE = "People is being updated. Reload in a minute to add people from the NYA list.";
const LAST_PM_WARNING =
  "They're the only active PM on this project. Without a PM, only Admins can manage its people and settings.";
const EMPTY_TEXT = {
  active: "No one is active on this project yet. Add a PM first — they can add the rest of the team.",
  inactive: "No one is inactive. People marked inactive keep their name and initials and show here.",
  all: "No one has been added yet. Add a PM first — they can add the rest of the team.",
};
const NO_OUTSIDE = "No outside people yet. Add consultants or companies you assign RFIs to.";

/** Staff (and old-API members) in the shape the setup checklist counts (`role`). */
const asMembers = (people) =>
  people.filter((p) => (p.kind === "staff" || p.kind === "member") && (p.status || "active") === "active").map((p) => ({ email: p.email, role: p.role }));

function InitialsChip({ person }) {
  const staff = person.kind === "staff";
  const scope = staff ? (person.initialsOverride ? "project only" : "NYA-wide") : null;
  return (
    <span className="inline-flex items-center">
      <span
        aria-hidden="true"
        className="inline-flex h-7 min-w-[2.25rem] items-center justify-center rounded-md bg-slate-100 px-1.5 text-xs font-semibold tracking-wide text-slate-700 tabular-nums"
      >
        {person.initials || "—"}
      </span>
      <span className="sr-only">
        {person.initials ? `Initials ${person.initials}${scope ? `, ${scope}` : ""}` : "No initials yet"}
      </span>
    </span>
  );
}

function RoleSelect({ value, onChange, disabled, label }) {
  return (
    <Select value={value ?? ""} onValueChange={onChange} disabled={disabled}>
      <SelectTrigger aria-label={label} className="h-8 w-24 bg-white">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {PROJECT_ROLES.map((r) => (
          <SelectItem key={r.value} value={r.value}>
            {r.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/**
 * The project's people: NYA staff assigned from the NYA list, outside people and companies, every
 * status. Managers add people ("Add people"), change a staff role, mark people inactive (never
 * removed: their name and initials stay on RFIs) and make them active again; the server checks
 * every change. While the API is older than this page (GET /people 404), the old members section
 * shows with a note. `onMembers(members)` reports the active staff after a read that succeeded
 * (the setup checklist's "Add a PM"), null while (re)reading, false when the read failed.
 * `onOpenFirmList(person)` (Admins): "Open in the NYA list".
 */
export default function PeopleSection({ api, me, canManage, onChanged, onToast, onMembers, onOpenFirmList }) {
  const headingId = useId();
  const listHeadingRef = useRef(null);
  const directory = usePeople(api, { canManage });
  const people = useMemo(() => (directory.people ? sortPeople(directory.people) : null), [directory.people]);
  const [filter, setFilter] = useState("active");
  const [query, setQuery] = useState("");
  const [pending, setPending] = useState(null); // person id being changed
  const [rowError, setRowError] = useState("");
  const [announce, setAnnounce] = useState("");
  const [confirm, setConfirm] = useState(null); // {kind: "inactive"|"demote", person, role?}
  const [shown, setShown] = useState(null); // what the confirm shows while it animates closed
  if (confirm && confirm !== shown) setShown(confirm);
  const [dialog, setDialog] = useState(null); // {kind: "add"|"initials"|"edit", person?}
  // after a row left the filter: {id} of the person whose menu gets focus, or "#heading" (U11)
  const [focusTarget, setFocusTarget] = useState(null);
  const afterRef = useRef(null);
  const confirmRef = useRef(null);
  useEffect(() => {
    confirmRef.current = confirm;
  }, [confirm]);

  const { reload } = directory;
  const loading = directory.loading || directory.people === null;
  const failed = !!directory.error;
  useEffect(() => {
    if (directory.oldServer) return; // the old section reports itself
    onMembers?.(loading ? null : failed ? false : asMembers(directory.people || []));
  }, [directory.people, directory.oldServer, loading, failed, onMembers]);

  // focus after a row left the filter: the next row's menu, else the list heading (U11)
  useEffect(() => {
    if (!focusTarget) return undefined;
    const { id } = focusTarget;
    // after the closing confirm's own focus return (Radix restores focus as the dialog unmounts)
    const timer = setTimeout(() => {
      const target = id === "#heading" ? null : document.querySelector(`[data-person-menu="${id}"]`);
      (target || listHeadingRef.current)?.focus?.();
    }, 0);
    return () => clearTimeout(timer);
  }, [focusTarget]);

  if (directory.oldServer) {
    return (
      <LegacyMembersSection
        api={api}
        me={me}
        canManage={canManage}
        onChanged={onChanged}
        onToast={onToast}
        onMembers={onMembers}
        allowRemove={false}
        notice={<Note>{OLD_API_NOTE}</Note>}
      />
    );
  }

  const counts = peopleFilterCounts(people);
  const folded = fold(query);
  const rows = filterPeople(people, filter, folded, searchKey);
  const isMe = (p) => p.kind === "staff" && !!me?.upn && sameEmail(p.email, me.upn);
  const taken = (people || []).flatMap((p) => [p.initials, ...(p.initialsHistory || [])]);
  const needInitials = (people || []).filter((p) => p.kind === "staff" && p.initialsConflict && !p.initials);
  const hasOutside = (people || []).some((p) => p.kind !== "staff");

  /** The row to focus after `person` leaves the shown list: the next one, else the one before. */
  const nextFocus = (person) => {
    const i = rows.findIndex((r) => r.id === person.id);
    if (i < 0) return null; // not shown: nothing leaves
    const next = rows[i + 1] ?? rows[i - 1];
    return next ? next.id : "#heading";
  };

  const setActive = async (person, active, { undo = false } = {}) => {
    setPending(person.id);
    setRowError("");
    try {
      const saved = await setPersonActive(api, person.id, active, person.version, { timeoutMs: TIMEOUT_MS });
      const after = filter !== "all" ? nextFocus(person) : null;
      afterRef.current = after;
      if (!active) {
        const said = markedInactiveToast(person);
        setAnnounce(said);
        onToast(said, "success", {
          action: { label: "Undo", ariaLabel: `Undo: ${personName(person)} marked inactive`, onClick: () => setActive(saved, true, { undo: true }) },
        });
      } else {
        const said = undo ? `${personName(person)} is active again.` : `${personName(person)} is active on this project again.`;
        setAnnounce(said);
        onToast(said, "success");
      }
      await reload();
      // the confirm (still open, busy) closes once the list is fresh: its return focus takes the
      // next row (focusFallbacks); without a confirm (Undo, Make active again) the effect does
      if (confirmRef.current) setConfirm(null);
      if (after) setFocusTarget({ id: after }); // a new object: the effect runs for each move
      if (isMe(person)) await onChanged?.();
    } catch (err) {
      setConfirm(null);
      setRowError(describePeopleError(err, "Couldn't change that — please try again."));
      reload();
    } finally {
      setPending(null);
    }
  };

  const changeRole = async (person, nextRole) => {
    setConfirm(null);
    setPending(person.id);
    setRowError("");
    try {
      await api.post("/members", { email: person.memberEmail || person.email, role: nextRole }, { timeoutMs: TIMEOUT_MS });
      onToast(`${personName(person)} is now ${roleLabel(nextRole)}.`, "success");
      await reload();
      if (isMe(person)) await onChanged?.();
    } catch (err) {
      setRowError(describePeopleError(err, "Couldn't change that role — please try again."));
    } finally {
      setPending(null);
    }
  };

  const requestRole = (person, nextRole) => {
    if (nextRole === person.role) return;
    if (roleChangeWarnings(people, person, nextRole, me)) setConfirm({ kind: "demote", person, role: nextRole });
    else changeRole(person, nextRole);
  };

  const onAction = (kind, person) => {
    if (kind === "inactive") setConfirm({ kind: "inactive", person });
    else if (kind === "active") setActive(person, true);
    else if (kind === "firm") onOpenFirmList?.(person);
    else setDialog({ kind, person });
  };

  const saved = (verb) => async (person) => {
    onToast(`${verb} ${personName(person)}.`, "success");
    await reload();
  };

  const cPerson = shown?.person;
  const lastPm = cPerson && cPerson.role === "pm" ? isLastPm(people, cPerson.email) : false;
  const selfLosesAccess = !!cPerson && isMe(cPerson) && !me?.isAdmin;
  const demoteWarnings = shown?.kind === "demote" ? roleChangeWarnings(people, cPerson, shown.role, me) : null;

  return (
    <Section
      id="people"
      title="People"
      description="NYA staff from the NYA list, and the outside people and companies RFIs are assigned to. PMs manage people and settings; Staff review RFIs."
      actions={
        canManage ? (
          <Button onClick={() => setDialog({ kind: "add" })} disabled={loading && !people}>
            <UserPlus aria-hidden="true" />
            Add people
          </Button>
        ) : null
      }
    >
      <div className="flex flex-col gap-4">
        <p className="sr-only" role="status" aria-live="polite">
          {announce}
        </p>
        {rowError ? (
          <Note tone="error" onDismiss={() => setRowError("")}>
            {rowError}
          </Note>
        ) : null}
        {failed ? (
          <Note tone="error">
            {describePeopleError(directory.error, "Couldn't load the people on this project.")}{" "}
            <button type="button" className="font-medium underline underline-offset-2" onClick={reload}>
              Try again
            </button>
          </Note>
        ) : null}
        {needInitials.length && canManage ? (
          <Note tone="warning">
            <p className="font-medium">Initials needed</p>
            <ul className="mt-1 space-y-1">
              {needInitials.map((p) => (
                <li key={p.id}>
                  {personName(p)}&apos;s NYA initials are used by someone else on this project.{" "}
                  <button type="button" className="font-medium underline underline-offset-2" onClick={() => setDialog({ kind: "initials", person: p })}>
                    Pick project-only initials
                  </button>
                </li>
              ))}
            </ul>
          </Note>
        ) : null}

        {people === null && !failed ? (
          <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading people">
            {[0, 1, 2].map((i) => (
              <div key={i} className="h-10 animate-pulse rounded-lg bg-slate-100 motion-reduce:animate-none" />
            ))}
          </div>
        ) : null}

        {people ? (
          <>
            <div className="flex flex-wrap items-center gap-3">
              <h3 id={headingId} ref={listHeadingRef} tabIndex={-1} className="sr-only">
                People on this project
              </h3>
              <div role="group" aria-label="Show" className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5">
                {PEOPLE_FILTERS.map((f) => (
                  <button
                    key={f.value}
                    type="button"
                    aria-pressed={filter === f.value}
                    onClick={() => setFilter(f.value)}
                    className={
                      "rounded-md px-3 py-1 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600 " +
                      (filter === f.value ? "bg-white text-slate-900 shadow-sm ring-1 ring-slate-200" : "text-slate-600 hover:text-slate-900")
                    }
                  >
                    {f.label} <span className="tabular-nums text-slate-500">{counts[f.value]}</span>
                  </button>
                ))}
              </div>
              {people.length > PEOPLE_SEARCH_FROM ? (
                <div className="relative min-w-[14rem] flex-1 sm:max-w-xs">
                  <Search aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                  <Input
                    type="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Name, initials or company"
                    aria-label="Search people"
                    className="h-8 bg-white pl-7"
                  />
                </div>
              ) : null}
            </div>

            {rows.length === 0 ? (
              <p className="rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-500">
                {folded ? `Nobody here matches "${query.trim()}".` : EMPTY_TEXT[filter]}
              </p>
            ) : (
              <div className="overflow-x-auto rounded-xl border border-slate-200">
                <table className="w-full min-w-[40rem] text-sm" aria-labelledby={headingId}>
                  <thead className="bg-slate-50 text-left text-xs font-semibold text-slate-500">
                    <tr>
                      <th scope="col" className="w-16 px-3 py-2 font-semibold">Initials</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Name</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Role</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Status</th>
                      {canManage ? <th scope="col" className="w-12 px-3 py-2"><span className="sr-only">Actions</span></th> : null}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {rows.map((p) => {
                      const busy = pending === p.id;
                      const words = personStatusWords(p);
                      const active = !words;
                      const staff = p.kind === "staff";
                      return (
                        <tr key={p.id} className={busy ? "opacity-60" : undefined}>
                          <td className="px-3 py-2">
                            <InitialsChip person={p} />
                          </td>
                          <td className="px-3 py-2">
                            <span className={active ? "font-medium text-slate-900" : "font-medium text-slate-600"}>{personName(p)}</span>
                            {isMe(p) ? <span className="ml-1.5 text-xs text-slate-500">(you)</span> : null}
                            <span className="block text-xs text-slate-500">{personTag(p)}</span>
                          </td>
                          <td className="px-3 py-1.5">
                            {staff && canManage && active && p.memberEmail ? (
                              <RoleSelect value={p.role} onChange={(r) => requestRole(p, r)} disabled={busy} label={`Role for ${personName(p)}`} />
                            ) : staff ? (
                              <span className="text-slate-700">{roleLabel(p.role)}</span>
                            ) : (
                              <span className="text-slate-400" aria-label="No role">—</span>
                            )}
                          </td>
                          <td className="px-3 py-2">
                            {words ? <span className="text-slate-700">{words}</span> : null}
                            {staff && p.signIn === "invited" ? (
                              <Badge className={`${words ? "ml-2 " : ""}border-slate-200 bg-slate-50 text-slate-600`} title="Hasn't signed in to this app yet">
                                Invited
                              </Badge>
                            ) : null}
                          </td>
                          {canManage ? (
                            <td className="px-2 py-1.5 text-right">
                              <PersonRowMenu
                                person={p}
                                disabled={busy}
                                isAdmin={!!me?.isAdmin && !!onOpenFirmList}
                                onAction={onAction}
                              />
                            </td>
                          ) : null}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {canManage && !hasOutside && filter !== "inactive" ? <p className="text-xs text-slate-500">{NO_OUTSIDE}</p> : null}
          </>
        ) : null}
      </div>

      {canManage ? (
        <AddPeopleDialog
          open={dialog?.kind === "add"}
          onOpenChange={(open) => !open && setDialog(null)}
          api={api}
          taken={taken}
          onOpenFirmList={me?.isAdmin && onOpenFirmList ? () => onOpenFirmList(null) : undefined}
          onAdded={async (person, how) => {
            onToast(
              how === "reactivated"
                ? `${personName(person)} is active on this project again.`
                : `${personName(person)} added${person.initials ? ` (${person.initials})` : ""}.`,
              "success"
            );
            setFilter((f) => (f === "inactive" ? "active" : f));
            await reload();
            if (isMe(person)) await onChanged?.();
          }}
        />
      ) : null}
      {dialog?.kind === "initials" ? (
        <ProjectInitialsDialog
          key={dialog.person.id}
          api={api}
          person={dialog.person}
          open
          onOpenChange={(open) => !open && setDialog(null)}
          onSaved={saved("Initials saved for")}
        />
      ) : null}
      {dialog?.kind === "edit" ? (
        <EditPersonDialog
          key={dialog.person.id}
          api={api}
          person={dialog.person}
          open
          onOpenChange={(open) => !open && setDialog(null)}
          onSaved={saved("Saved")}
        />
      ) : null}

      <ConfirmDialog
        open={confirm?.kind === "inactive"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`Mark ${personName(cPerson)} inactive on this project?`}
        confirmLabel={pending ? "Marking inactive…" : "Mark inactive"}
        busy={!!pending}
        onConfirm={() => setActive(cPerson, false)}
        focusFallbacks={() => {
          const id = afterRef.current;
          return [id && id !== "#heading" ? document.querySelector(`[data-person-menu="${id}"]`) : null, listHeadingRef.current];
        }}
      >
        <p>{markInactiveText(cPerson)}</p>
        {lastPm ? <p className="font-medium text-amber-800">{LAST_PM_WARNING}</p> : null}
        {selfLosesAccess ? <p className="font-medium text-amber-800">This is you — you&apos;ll lose access to this project.</p> : null}
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm?.kind === "demote"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title={`Make ${personName(cPerson)} ${roleLabel(shown?.role)}?`}
        confirmLabel={`Make ${roleLabel(shown?.role)}`}
        busy={!!pending}
        onConfirm={() => changeRole(cPerson, shown.role)}
      >
        {demoteWarnings?.lastPm ? <p className="font-medium text-amber-800">{LAST_PM_WARNING}</p> : null}
        {demoteWarnings?.self ? (
          <p className="font-medium text-amber-800">
            This is you — as Staff you won&apos;t be able to open project setup or manage people here.
          </p>
        ) : null}
      </ConfirmDialog>
    </Section>
  );
}
