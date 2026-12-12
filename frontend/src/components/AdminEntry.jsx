import React from "react";
import { Activity, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";

/**
 * The firm page entry (`?page=admin`): "Admin" for Admins, "Projects overview" for Principals;
 * nothing for anyone else (or without `onOpen`). Text hidden below `lg`, kept for screen readers.
 */
export default function AdminEntry({ onOpen, isAdmin, variant = "ghost" }) {
  if (!onOpen) return null;
  const label = isAdmin ? "Admin" : "Projects overview";
  const Icon = isAdmin ? ShieldCheck : Activity;
  return (
    <Button variant={variant} size="sm" onClick={onOpen} className="text-slate-600" title={label}>
      <Icon aria-hidden="true" />
      <span className="hidden min-[1700px]:inline">{label}</span>
      <span className="sr-only min-[1700px]:hidden">{label}</span>
    </Button>
  );
}

