import React, { forwardRef } from "react";
import { MoreHorizontal } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { personName } from "@/lib/setup";

/**
 * The actions of one person of the project (text items, no icons): "Mark inactive on this project"
 * / "Make active again"; staff: "Project-only initials…"; outside people and companies:
 * "Edit…"; Admins: "Open in the NYA list" (staff). Nothing is ever deleted.
 * `onAction(kind, person)` with kind "inactive" | "active" | "initials" | "edit" | "firm".
 */
const PersonRowMenu = forwardRef(function PersonRowMenu({ person, disabled = false, isAdmin = false, onAction }, ref) {
  const staff = person.kind === "staff";
  const active = (person.status || "active") === "active";
  // someone inactive or who left NYA is made active again on the NYA list, not here
  const firmBlocked = staff && (person.status === "firm_inactive" || person.status === "former");
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <Button
          ref={ref}
          variant="ghost"
          size="icon"
          className="h-8 w-8 text-slate-600 hover:bg-slate-100 hover:text-slate-900"
          disabled={disabled}
          aria-label={`Actions for ${personName(person)}`}
          data-person-menu={person.id}
        >
          <MoreHorizontal aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-[14rem]">
        {active ? (
          <DropdownMenuItem onSelect={() => onAction("inactive", person)}>Mark inactive on this project</DropdownMenuItem>
        ) : person.status === "inactive" ? (
          <DropdownMenuItem onSelect={() => onAction("active", person)}>Make active again</DropdownMenuItem>
        ) : null}
        {staff ? (
          <DropdownMenuItem onSelect={() => onAction("initials", person)}>Project-only initials…</DropdownMenuItem>
        ) : (
          <DropdownMenuItem onSelect={() => onAction("edit", person)}>Edit…</DropdownMenuItem>
        )}
        {isAdmin && staff ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => onAction("firm", person)}>
              {firmBlocked ? "Open in the NYA list to change their status" : "Open in the NYA list"}
            </DropdownMenuItem>
          </>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
});

export default PersonRowMenu;
