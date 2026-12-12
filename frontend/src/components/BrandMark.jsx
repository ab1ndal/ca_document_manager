import React from "react";
import { cn } from "@/lib/utils";

/** The NYA logo (public/NYA_logo.svg). Decorative by default: the firm or product name sits beside it. */
export function NyaLogo({ className, label }) {
  return (
    <img
      src="/NYA_logo.svg"
      alt={label ?? ""}
      aria-hidden={label ? undefined : true}
      width="900"
      height="939"
      className={cn("h-8 w-auto shrink-0", className)}
      draggable="false"
    />
  );
}

/** Microsoft's four-square mark for the sign-in button. */
export function MicrosoftMark({ className }) {
  return (
    <svg viewBox="0 0 21 21" aria-hidden="true" focusable="false" className={cn("h-4 w-4 shrink-0", className)}>
      <rect x="1" y="1" width="9" height="9" fill="#f25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
      <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
      <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
    </svg>
  );
}

/**
 * The app's title in page headers: the NYA logo beside the product name. `compact` (the item
 * table's one-line header): the name is shown from 1440 px wide; narrower, the logo only (the
 * name stays for screen readers).
 */
export function AppTitle({ compact = false }) {
  return (
    <h1 className="flex shrink-0 items-center gap-2.5 text-xl font-semibold tracking-tight">
      <NyaLogo className="h-7" />
      <span className={compact ? "sr-only min-[1440px]:not-sr-only" : undefined}>CA Document Manager</span>
    </h1>
  );
}
