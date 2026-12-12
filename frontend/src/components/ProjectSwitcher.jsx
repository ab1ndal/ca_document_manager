import React from "react";
import { BarChart3, FolderKanban, LayoutList, Plus, Settings2 } from "lucide-react";
import AdminEntry from "@/components/AdminEntry";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
import { can } from "@/lib/projects";
import { switcherActions } from "@/lib/projectPicker";

const STATUS_NOTE = { setup: "Setting up", archived: "Archived" };

function ProjectName({ project }) {
  const note = STATUS_NOTE[project.status];
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span className="truncate">{project.name || "Untitled project"}</span>
      {note ? <span className="shrink-0 text-xs font-normal text-slate-500">{note}</span> : null}
    </span>
  );
}

function Picker({ projects, current, projectId, onChange }) {
  if (projects.length <= 1) {
    return current ? (
      <div className="flex h-9 min-w-0 max-w-[22rem] items-center gap-2 px-1 text-sm font-medium text-slate-700">
        <FolderKanban className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
        <ProjectName project={current} />
      </div>
    ) : null;
  }

  return (
    <Select value={projectId ?? ""} onValueChange={onChange}>
      <SelectTrigger
        aria-label="Project"
        title="Switch project"
        className="h-9 w-auto min-w-[12rem] max-w-[22rem] gap-2 border-slate-200 bg-white font-medium text-slate-800 hover:bg-slate-50 focus-visible:ring-2 focus-visible:ring-sky-600"
      >
        {/* a div: the trigger line-clamps direct <span> children, which breaks the row layout */}
        <div className="flex min-w-0 items-center gap-2">
          <FolderKanban className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
          {current ? <ProjectName project={current} /> : <span className="text-slate-500">Choose a project</span>}
        </div>
      </SelectTrigger>
      <SelectContent align="start" className="max-h-80 min-w-[var(--radix-select-trigger-width)]">
        {projects.map((p) => (
          <SelectItem key={p.id} value={p.id} textValue={p.name || "Untitled project"}>
            <ProjectName project={p} />
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

/**
 * Header project picker: only the projects the user can see. With one project it is a plain
 * label. Radix Select gives arrow-key / type-ahead navigation and Escape to close.
 * Next to it: "All projects" (back to the Choose a project page, when `onShowAll` is given),
 * "Project setup" (when the current project allows `manage_members` and `onOpenSetup` is
 * given), "Dashboard" (any member, when `onOpenDashboard` is given), "New project" (Admins, when `onNewProject` is given) and the firm page entry (Admins and
 * Principals, when `onOpenAdmin` is given).
 */
export default function ProjectSwitcher({ projects, projectId, onChange, onShowAll, onOpenSetup, onOpenDashboard, onNewProject, onOpenAdmin, isAdmin }) {
  const current = projects.find((p) => p.id === projectId) || null;
  const actions = switcherActions({
    canShowAll: !!onShowAll,
    canOpenSetup: !!onOpenSetup && can(current, "manage_members"),
    canCreate: !!onNewProject && !!isAdmin,
  });
  const showSetup = actions.includes("setup");
  const showNew = actions.includes("new");

  return (
    <div className="flex min-w-0 items-center gap-1.5">
      <Picker projects={projects} current={current} projectId={projectId} onChange={onChange} />
      {actions.includes("all") ? (
        <Button variant="ghost" size="sm" onClick={onShowAll} className="text-slate-600" title="All projects">
          <LayoutList aria-hidden="true" />
          <span className="hidden min-[1700px]:inline">All projects</span>
          <span className="sr-only min-[1700px]:hidden">All projects</span>
        </Button>
      ) : null}
      {onOpenDashboard && can(current, "view") ? (
        <Button variant="ghost" size="sm" onClick={onOpenDashboard} className="text-slate-600" title="Response dashboard">
          <BarChart3 aria-hidden="true" />
          <span className="hidden min-[1700px]:inline">Dashboard</span>
          <span className="sr-only min-[1700px]:hidden">Dashboard</span>
        </Button>
      ) : null}
      {showSetup ? (
        <Button variant="ghost" size="sm" onClick={onOpenSetup} className="text-slate-600" title="Project setup">
          <Settings2 aria-hidden="true" />
          <span className="hidden min-[1700px]:inline">Project setup</span>
          <span className="sr-only min-[1700px]:hidden">Project setup</span>
        </Button>
      ) : null}
      {showNew ? (
        <Button variant="ghost" size="sm" onClick={onNewProject} className="text-slate-600" title="New project">
          <Plus aria-hidden="true" />
          <span className="hidden min-[1700px]:inline">New project</span>
          <span className="sr-only min-[1700px]:hidden">New project</span>
        </Button>
      ) : null}
      <AdminEntry onOpen={onOpenAdmin} isAdmin={isAdmin} />
    </div>
  );
}
