import React from "react";
import { FolderX, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * Signed in, but a member of no project (and not an Admin or Principal) - or an Admin before
 * the first project exists, who gets `onNewProject`.
 */
export default function NoProjectsPage({ me, onLogout, onNewProject }) {
  return (
    <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
      <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
        <header className="flex items-center justify-between gap-4 rounded-2xl border border-slate-200 bg-white/80 px-6 py-4 shadow-sm backdrop-blur">
          <h1 className="text-xl font-semibold tracking-tight">CA Document Manager</h1>
          <div className="flex items-center gap-3">
            {me?.name ? <span className="hidden text-sm text-slate-500 md:inline">{me.name}</span> : null}
            <Button variant="outline" onClick={onLogout} className="shadow-sm">
              Sign out
            </Button>
          </div>
        </header>

        <main className="flex min-h-[calc(100vh-8rem)] items-center justify-center">
          <div className="flex max-w-md flex-col items-center gap-3 text-center">
            <span className="flex h-12 w-12 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-400 shadow-sm">
              <FolderX className="h-6 w-6" aria-hidden="true" />
            </span>
            <h2 className="text-lg font-semibold text-slate-800">No projects to show</h2>
            {onNewProject ? (
              <>
                <p className="text-sm text-pretty text-slate-600">Create the first project to get started.</p>
                <Button onClick={onNewProject} className="mt-1">
                  <Plus aria-hidden="true" />
                  New project
                </Button>
              </>
            ) : (
              <p className="text-sm text-pretty text-slate-600">
                You're not on any projects yet — ask an Admin or your PM.
              </p>
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
