import React from "react";
import { UserRound } from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { presenceInitials } from "@/lib/presence";

/**
 * The header's account menu: a round initials button (keeps the header on one line), the
 * signed-in user's name and "Sign out" inside.
 */
export default function UserMenu({ name, onLogout }) {
  const shown = typeof name === "string" && name.trim() ? name.trim() : "";
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger
        aria-label={shown ? `Account: ${shown}` : "Account"}
        title={shown || "Account"}
        className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-slate-200 bg-slate-100 text-xs font-semibold text-slate-700 shadow-sm hover:bg-slate-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
      >
        {shown ? presenceInitials(shown) : <UserRound className="h-4 w-4" aria-hidden="true" />}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-[12rem]">
        {shown ? (
          <>
            <DropdownMenuLabel className="font-medium text-slate-800">{shown}</DropdownMenuLabel>
            <DropdownMenuSeparator />
          </>
        ) : null}
        <DropdownMenuItem onSelect={onLogout}>Sign out</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
