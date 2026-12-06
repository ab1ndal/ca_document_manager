import React from "react";
import { cn } from "@/lib/utils";

const base = "inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold leading-4 whitespace-nowrap";

export function Badge({ className, children, title }) {
  return (
    <span className={cn(base, className)} title={title}>
      {children}
    </span>
  );
}

/** New / Updated since the user's last "Mark all seen". */
export function NewStateBadge({ state }) {
  if (state === "new") return <Badge className="border-sky-200 bg-sky-50 text-sky-700">New</Badge>;
  if (state === "updated") return <Badge className="border-violet-200 bg-violet-50 text-violet-700">Updated</Badge>;
  return null;
}

/** "NYA" next to NYA's own party (a submittal's ball in court, reviewer): words, never colour alone. */
export function NyaBadge() {
  return <Badge className="border-sky-200 bg-sky-50 text-sky-800">NYA</Badge>;
}
