import React from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { TAKE_OVER_BODY, TAKE_OVER_CANCEL, TAKE_OVER_CONFIRM, takeOverTitle } from "@/lib/cellLocks";

/**
 * "Take over from Maria Lopez?" (people with project settings): an alert dialog that traps
 * focus. The cell that opened it is redrawn while it is open, so the caller returns focus by
 * RFI in `onCloseAutoFocus` (after `e.preventDefault()`), or opens the editor on a take-over.
 */
export default function TakeOverDialog({ open, name, onConfirm, onCancel, onCloseAutoFocus }) {
  return (
    <Dialog open={!!open} onOpenChange={(o) => (!o ? onCancel?.() : undefined)}>
      <DialogContent role="alertdialog" className="max-w-md rounded-2xl border-slate-200 p-0" onCloseAutoFocus={onCloseAutoFocus}>
        <DialogHeader className="px-6 pb-2 pt-5">
          <DialogTitle className="text-base">{takeOverTitle(name)}</DialogTitle>
          <DialogDescription className="text-pretty text-slate-600">{TAKE_OVER_BODY}</DialogDescription>
        </DialogHeader>
        <DialogFooter className="gap-2 px-6 pb-5 pt-3">
          <Button type="button" variant="outline" onClick={() => onCancel?.()}>
            {TAKE_OVER_CANCEL}
          </Button>
          <Button type="button" onClick={() => onConfirm?.()}>
            {TAKE_OVER_CONFIRM}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
