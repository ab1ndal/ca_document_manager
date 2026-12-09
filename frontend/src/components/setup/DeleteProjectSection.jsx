import React, { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Note, Section } from "@/components/setup/parts";
import { deleteProject } from "@/lib/api";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import HoldToConfirmButton from "@/components/setup/HoldToConfirmButton";

/**
 * Project setup -> "Delete project" (Admins, `manage_project`). A soft delete: the project is
 * hidden for everyone, Admins included (switcher, views, links, syncs, health checks); its data
 * stays in the database and only support can bring it back (docs/runbooks/delete-project.md).
 * The dialog says what stops; the delete fires only after a 2-second hold. `onDeleted` runs after
 * the server confirmed (the app then re-reads the project list and leaves the project).
 */
export default function DeleteProjectSection({ api, project, onDeleted }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const returnFocus = useReturnFocus();

  const remove = useCallback(async () => {
    setBusy(true);
    setError("");
    try {
      await deleteProject(api);
    } catch {
      setBusy(false);
      setError("The project wasn't deleted. Check your connection and hold Delete again.");
      return;
    }
    setOpen(false);
    setBusy(false);
    await onDeleted?.();
  }, [api, onDeleted]);

  return (
    <Section
      id="delete-project"
      title="Delete project"
      description="Removes the project from the app for everyone, Admins included. Its data is kept in the database."
      className="border-rose-200"
      actions={
        <Button
          variant="outline"
          className="border-rose-200 text-rose-700 hover:bg-rose-50 hover:text-rose-800"
          onClick={() => {
            setError("");
            setOpen(true);
          }}
        >
          Delete project…
        </Button>
      }
    >
      <Dialog open={open} onOpenChange={(next) => !busy && setOpen(next)}>
        <DialogContent className="max-w-md gap-5 rounded-2xl border-slate-200 bg-white" {...returnFocus}>
          <DialogHeader className="text-left">
            <DialogTitle className="text-base text-balance">Delete {project.name}?</DialogTitle>
            <DialogDescription asChild>
              <div className="space-y-3 text-sm text-pretty text-slate-600">
                <p>The project disappears for everyone, Admins included. As soon as it is deleted:</p>
                <ul className="list-disc space-y-1 pl-5 marker:text-rose-400">
                  <li>Syncing with ACC stops.</li>
                  <li>Its views, dashboard and exports are gone from the app.</li>
                  <li>Links and bookmarks to it stop working.</li>
                </ul>
                <p>
                  Its data stays in the database. There is no undo here: bringing the project back
                  needs someone with database access.
                </p>
              </div>
            </DialogDescription>
          </DialogHeader>
          {error ? <Note tone="error">{error}</Note> : null}
          <DialogFooter className="flex-col-reverse items-stretch gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
            <Button variant="outline" onClick={() => setOpen(false)} disabled={busy}>
              Cancel
            </Button>
            <HoldToConfirmButton onConfirm={remove} disabled={busy}>
              {busy ? "Deleting…" : "Hold to delete"}
            </HoldToConfirmButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Section>
  );
}
