import React from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { leaveText, unsavedText } from "@/lib/internalEditing";

/**
 * Asked before a view or group switch would drop NYA changes that failed or conflict:
 * Retry (re-send the failed ones and stay), Discard (drop them and switch) or Stay.
 * `pending` = {count, failed, target} or null (closed).
 */
export default function LeaveEditsDialog({ pending, onRetry, onDiscard, onStay }) {
  const count = pending?.count ?? 0;
  return (
    <Dialog open={!!pending} onOpenChange={(open) => (open ? null : onStay?.())}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{unsavedText(count)}</DialogTitle>
          <DialogDescription>{leaveText(count, pending?.target)}</DialogDescription>
        </DialogHeader>
        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="ghost" onClick={onDiscard} className="text-rose-700 hover:bg-rose-50 hover:text-rose-800 sm:mr-auto">
            Discard and switch
          </Button>
          {pending?.failed ? (
            <Button variant="outline" onClick={onRetry}>
              Retry
            </Button>
          ) : null}
          <Button onClick={onStay} autoFocus>
            Stay
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
