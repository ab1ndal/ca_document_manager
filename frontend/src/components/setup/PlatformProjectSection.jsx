import React, { useCallback, useId, useMemo, useState } from "react";
import { Lock } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Block, Facts, Note } from "@/components/setup/parts";
import { LOCKED_NOTE, NO_HUBS_NOTE, describeSetupError, isPlatformLocked } from "@/lib/setup";

const TIMEOUT_MS = 15000; // ACC listings page through every project of a hub
const FILTER_FROM = 12; // show a filter box above longer project lists
// ACC hubs normally carry their region; the server needs one, and US is ACC's default.
const DEFAULT_REGION = "US";

const errorCode = (err) => err?.body?.error ?? null;

/**
 * Which ACC project this project syncs. Admins (`connect`) pick hub -> project -> Save; it is
 * locked once the project has synced data. Saving a different project clears the confirmed ACC
 * account until it is confirmed against the new pick (the server tries straight away). After a
 * save `onPicked()` runs the document types' ACC read checks.
 */
export default function PlatformProjectSection({ api, project, canEdit: canEditRole, connected, onSaved, onPicked, onToast }) {
  const hubId = useId();
  const projectSelectId = useId();
  const filterId = useId();
  const archived = project.status === "archived";
  const canEdit = canEditRole && !archived; // the server refuses to sync archived projects
  const chosen = !!project.platformProject;
  // projects registered before setup existed may have a platform project without a stored name
  const current = project.platformProject?.name || null;
  const [lockedByServer, setLockedByServer] = useState(false);
  const locked = lockedByServer || isPlatformLocked(project);

  const [editingRaw, setEditing] = useState(false);
  const editing = editingRaw && !locked;
  const [hubs, setHubs] = useState(null); // null = not loaded
  const [hub, setHub] = useState("");
  const [platformProjects, setPlatformProjects] = useState(null);
  const [choice, setChoice] = useState("");
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState(null); // {tone, text}

  const fail = useCallback((err, fallback) => {
    const code = errorCode(err);
    if (code === "platform_project_locked") {
      setLockedByServer(true); // the section's own Locked line says it; no second note
      setProblem(null);
      return;
    }
    setProblem({ tone: code === "integration_required" ? "warning" : "error", text: describeSetupError(err, fallback) });
  }, []);

  const loadProjects = useCallback(
    async (id) => {
      setPlatformProjects(null);
      setChoice("");
      setFilter("");
      setLoading(true);
      setProblem(null);
      try {
        const res = await api.get(`/platform/hubs/${encodeURIComponent(id)}/projects`, { timeoutMs: TIMEOUT_MS });
        const list = (res?.projects || []).filter((p) => p.name).sort((a, b) => a.name.localeCompare(b.name));
        setPlatformProjects(list);
      } catch (err) {
        fail(err, "Couldn't load the ACC projects — please try again.");
      } finally {
        setLoading(false);
      }
    },
    [api, fail]
  );

  const chooseHub = useCallback(
    (id) => {
      setHub(id);
      loadProjects(id);
    },
    [loadProjects]
  );

  const startEditing = async () => {
    setEditing(true);
    setProblem(null);
    if (hubs) return;
    setLoading(true);
    try {
      const res = await api.get("/platform/hubs", { timeoutMs: TIMEOUT_MS });
      const list = (res?.hubs || []).filter((h) => h.name);
      setHubs(list);
      setLoading(false);
      if (list.length === 1) chooseHub(list[0].id);
    } catch (err) {
      setLoading(false);
      fail(err, "Couldn't load the ACC accounts — please try again.");
    }
  };

  const shown = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const list = platformProjects || [];
    return q ? list.filter((p) => p.name.toLowerCase().includes(q) || p.id === choice) : list;
  }, [platformProjects, filter, choice]);

  const save = async () => {
    const picked = platformProjects?.find((p) => p.id === choice);
    const pickedHub = hubs?.find((h) => h.id === hub);
    if (!picked || !pickedHub) return;
    setSaving(true);
    setProblem(null);
    try {
      await api.put(
        "/platform-project",
        { hubId: pickedHub.id, projectId: picked.id, name: picked.name, region: pickedHub.region || DEFAULT_REGION },
        { timeoutMs: TIMEOUT_MS }
      );
      setEditing(false);
      onToast(`ACC project set to ${picked.name}.`, "success");
      await onSaved();
      // the document types' ACC read checks run against the new pick (in the background)
      onPicked?.();
    } catch (err) {
      // The pick may be saved even when confirming the account against it failed: re-read
      // the project so the page shows what the server holds.
      const fresh = await onSaved().catch(() => null);
      const refused = err?.status === 400 || errorCode(err) === "platform_project_locked";
      const saved = !refused && fresh?.platformProject?.name === picked.name;
      if (saved) {
        setEditing(false);
        setProblem({
          tone: "warning",
          text: `${picked.name} was saved, but the connected ACC account couldn't be confirmed for it. ${describeSetupError(
            err,
            "Reconnect ACC to confirm it."
          )}`,
        });
      } else {
        fail(err, "Couldn't save the ACC project — please try again.");
      }
    } finally {
      setSaving(false);
    }
  };

  const description = "The ACC project this project's CA log comes from.";

  let actions = null;
  if (canEdit && !locked && !editing) {
    actions = (
      <Button variant="outline" size="sm" onClick={startEditing} disabled={!connected}>
        {chosen ? "Change" : "Choose ACC project"}
      </Button>
    );
  }

  return (
    <Block id="acc-project" title="Project" description={description} actions={actions}>
      <div className="flex flex-col gap-4">
        <Facts
          rows={[
            {
              label: "Project",
              value: chosen ? (
                <span className="inline-flex items-center gap-2">
                  {current || <span className="text-slate-600">Chosen (name not recorded)</span>}
                  {locked ? <Lock className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" /> : null}
                </span>
              ) : (
                <span className="text-slate-500">Not chosen yet</span>
              ),
            },
          ]}
        />
        {locked ? <p className="text-sm text-slate-500">{LOCKED_NOTE}</p> : null}
        {canEditRole && archived && !locked ? (
          <p className="text-sm text-slate-500">Archived projects don't sync. Set the status back to Setting up or Active to choose an ACC project.</p>
        ) : null}
        {canEdit && !locked && !connected ? (
          <p className="text-sm text-slate-500">Connect ACC above first — the list of projects comes from the connected account.</p>
        ) : null}

        {editing ? (
          <div className="flex flex-col gap-4 rounded-xl border border-slate-200 bg-slate-50/60 p-4">
            {loading && !hubs ? <p className="text-sm text-slate-500" role="status">Loading ACC accounts…</p> : null}
            {hubs && hubs.length > 1 ? (
              <div className="flex flex-col gap-1.5">
                <Label htmlFor={hubId}>ACC account</Label>
                <Select value={hub} onValueChange={chooseHub} disabled={saving}>
                  <SelectTrigger id={hubId} className="bg-white sm:max-w-md">
                    <SelectValue placeholder="Choose an account" />
                  </SelectTrigger>
                  <SelectContent>
                    {hubs.map((h) => (
                      <SelectItem key={h.id} value={h.id}>{h.name}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : null}
            {hubs && hubs.length === 1 ? (
              <Facts rows={[{ label: "ACC account", value: hubs[0].name }]} />
            ) : null}
            {hubs && hubs.length === 0 ? <Note tone="warning">{NO_HUBS_NOTE}</Note> : null}

            {hub && loading ? <p className="text-sm text-slate-500" role="status">Loading ACC projects…</p> : null}
            {platformProjects ? (
              platformProjects.length === 0 ? (
                <p className="text-sm text-slate-600">This account has no projects the connected user can see.</p>
              ) : (
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor={projectSelectId}>ACC project</Label>
                  {platformProjects.length >= FILTER_FROM ? (
                    <Input
                      id={filterId}
                      type="search"
                      value={filter}
                      onChange={(e) => setFilter(e.target.value)}
                      placeholder="Filter by name"
                      aria-label="Filter ACC projects by name"
                      className="bg-white sm:max-w-md"
                    />
                  ) : null}
                  <Select value={choice} onValueChange={setChoice} disabled={saving}>
                    <SelectTrigger id={projectSelectId} className="bg-white sm:max-w-md">
                      <SelectValue placeholder={shown.length ? "Choose a project" : "No projects match the filter"} />
                    </SelectTrigger>
                    <SelectContent className="max-h-80">
                      {shown.map((p) => (
                        <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  {current ? (
                    <p className="text-xs text-slate-500">
                      Choosing a different project clears the confirmed ACC account until it is confirmed for the new one.
                    </p>
                  ) : null}
                </div>
              )
            ) : null}

            <div className="flex items-center gap-2">
              <Button size="sm" onClick={save} disabled={!choice || saving}>
                {saving ? "Saving…" : "Save"}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setEditing(false);
                  setProblem(null);
                }}
                disabled={saving}
              >
                Cancel
              </Button>
            </div>
          </div>
        ) : null}

        {problem ? (
          <Note tone={problem.tone} onDismiss={() => setProblem(null)}>{problem.text}</Note>
        ) : null}
      </div>
    </Block>
  );
}
