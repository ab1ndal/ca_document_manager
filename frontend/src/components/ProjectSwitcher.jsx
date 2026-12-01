import React from "react";
import { FolderKanban } from "lucide-react";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";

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

/**
 * Header project picker: only the projects the user can see. With one project it is a plain
 * label. Radix Select gives arrow-key / type-ahead navigation and Escape to close.
 */
export default function ProjectSwitcher({ projects, projectId, onChange }) {
  const current = projects.find((p) => p.id === projectId) || null;

  if (projects.length <= 1) {
    return current ? (
      <div className="flex h-9 min-w-0 max-w-[22rem] items-center gap-2 px-1 text-sm font-medium text-slate-700">
        <FolderKanban className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
        <ProjectName project={current} />
      </div>
    ) : null;
  }

  return (
    <Select value={projectId ?? undefined} onValueChange={onChange}>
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
