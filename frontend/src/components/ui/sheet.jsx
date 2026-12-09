import * as React from "react"
import * as DialogPrimitive from "@radix-ui/react-dialog"
import { X } from "lucide-react"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

// shadcn's Sheet on Radix Dialog, styled like the Edit filters sheet: slate overlay, white
// panel with a soft shadow. Right side by default (the app's sheets); `side="left"` for the
// setup steps on narrow screens.

const Sheet = DialogPrimitive.Root
const SheetTrigger = DialogPrimitive.Trigger
const SheetClose = DialogPrimitive.Close
const SheetPortal = DialogPrimitive.Portal

const SheetOverlay = React.forwardRef(({ className, ...props }, ref) => (
  <DialogPrimitive.Overlay
    ref={ref}
    className={cn(
      "fixed inset-0 z-50 bg-slate-900/30 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 motion-reduce:animate-none",
      className
    )}
    {...props} />
))
SheetOverlay.displayName = DialogPrimitive.Overlay.displayName

const SIDES = {
  right:
    "right-0 border-l shadow-[-8px_0_32px_-12px_rgba(15,23,42,0.25)] data-[state=open]:slide-in-from-right data-[state=closed]:slide-out-to-right",
  left:
    "left-0 border-r shadow-[8px_0_32px_-12px_rgba(15,23,42,0.25)] data-[state=open]:slide-in-from-left data-[state=closed]:slide-out-to-left",
}

/** `closeLabel`: the ✕ button's accessible name (and tooltip). `side`: "right" (default) or "left". */
const SheetContent = React.forwardRef(({ className, children, closeLabel = "Close", side = "right", ...props }, ref) => (
  <SheetPortal>
    <SheetOverlay />
    <DialogPrimitive.Content
      ref={ref}
      className={cn(
        "fixed inset-y-0 z-50 flex w-full flex-col border-slate-200 bg-white duration-200 ease-out focus:outline-none data-[state=open]:animate-in data-[state=closed]:animate-out motion-reduce:animate-none sm:w-[min(30rem,94vw)]",
        SIDES[side] || SIDES.right,
        className
      )}
      {...props}>
      {children}
      <DialogPrimitive.Close asChild>
        <Button variant="ghost" size="icon" className="absolute right-4 top-3.5" aria-label={closeLabel} title={closeLabel}>
          <X className="h-4 w-4" aria-hidden="true" />
        </Button>
      </DialogPrimitive.Close>
    </DialogPrimitive.Content>
  </SheetPortal>
))
SheetContent.displayName = DialogPrimitive.Content.displayName

const SheetHeader = ({ className, ...props }) => (
  <div className={cn("border-b border-slate-100 py-4 pl-6 pr-14", className)} {...props} />
)
SheetHeader.displayName = "SheetHeader"

const SheetFooter = ({ className, ...props }) => (
  <div className={cn("border-t border-slate-100 px-6 py-4", className)} {...props} />
)
SheetFooter.displayName = "SheetFooter"

const SheetTitle = React.forwardRef(({ className, ...props }, ref) => (
  <DialogPrimitive.Title ref={ref} className={cn("text-lg font-semibold tracking-tight text-slate-900", className)} {...props} />
))
SheetTitle.displayName = DialogPrimitive.Title.displayName

const SheetDescription = React.forwardRef(({ className, ...props }, ref) => (
  <DialogPrimitive.Description ref={ref} className={cn("mt-0.5 text-sm text-slate-600", className)} {...props} />
))
SheetDescription.displayName = DialogPrimitive.Description.displayName

export {
  Sheet,
  SheetPortal,
  SheetOverlay,
  SheetTrigger,
  SheetClose,
  SheetContent,
  SheetHeader,
  SheetFooter,
  SheetTitle,
  SheetDescription,
}
