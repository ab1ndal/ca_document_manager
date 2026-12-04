import * as React from "react"

import { cn } from "@/lib/utils"

/**
 * On/off switch with the shadcn/ui API (`checked`, `defaultChecked`, `onCheckedChange`,
 * `disabled`, `data-state`), built on a native button with role="switch" so it needs no extra
 * Radix package. Space and Enter toggle it (native button behaviour). On = sky, off = slate.
 */
const Switch = React.forwardRef(
  ({ className, checked, defaultChecked = false, onCheckedChange, onClick, disabled, ...props }, ref) => {
    const [inner, setInner] = React.useState(defaultChecked)
    const controlled = checked !== undefined
    const on = controlled ? !!checked : inner
    const state = on ? "checked" : "unchecked"
    return (
      <button
        ref={ref}
        type="button"
        role="switch"
        aria-checked={on}
        data-state={state}
        disabled={disabled}
        onClick={(e) => {
          onClick?.(e)
          if (e.defaultPrevented) return
          if (!controlled) setInner(!on)
          onCheckedChange?.(!on)
        }}
        className={cn(
          "peer inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border-2 border-transparent shadow-sm transition-colors duration-150 ease-out motion-reduce:transition-none",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-600/60 focus-visible:ring-offset-1",
          "disabled:cursor-not-allowed disabled:opacity-50",
          "data-[state=checked]:bg-sky-600 data-[state=unchecked]:bg-slate-400",
          className
        )}
        {...props}
      >
        <span
          aria-hidden="true"
          data-state={state}
          className="pointer-events-none block h-4 w-4 rounded-full bg-white shadow-[0_1px_2px_rgb(15_23_42/0.25)] ring-0 transition-transform duration-150 ease-out motion-reduce:transition-none data-[state=checked]:translate-x-4 data-[state=unchecked]:translate-x-0"
        />
      </button>
    )
  }
)
Switch.displayName = "Switch"

export { Switch }
