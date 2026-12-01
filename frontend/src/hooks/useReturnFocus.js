import { useRef } from "react";
import { pickFocusTarget } from "@/lib/focus";

/**
 * Radix returns focus to a DialogTrigger; these dialogs are opened from ordinary buttons, so
 * remember whatever had focus when the dialog opened and return to it (if still on the page).
 * `fallbacks` (optional) -> candidate elements for when the opener is gone, so focus never
 * drops to the page body.
 */
export function useReturnFocus(fallbacks) {
  const ref = useRef(null);
  return {
    onOpenAutoFocus: () => {
      ref.current = document.activeElement;
    },
    onCloseAutoFocus: (e) => {
      const el = pickFocusTarget(ref.current, fallbacks);
      ref.current = null;
      if (el) {
        e.preventDefault();
        el.focus();
      }
    },
  };
}
