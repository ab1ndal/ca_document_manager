import { useRef } from "react";

/**
 * Radix returns focus to a DialogTrigger; these dialogs are opened from ordinary buttons, so
 * remember whatever had focus when the dialog opened and return to it (if still on the page).
 */
export function useReturnFocus() {
  const ref = useRef(null);
  return {
    onOpenAutoFocus: () => {
      ref.current = document.activeElement;
    },
    onCloseAutoFocus: (e) => {
      const el = ref.current;
      ref.current = null;
      if (el && el.isConnected && typeof el.focus === "function") {
        e.preventDefault();
        el.focus();
      }
    },
  };
}
