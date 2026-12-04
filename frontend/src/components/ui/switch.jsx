import * as React from "react"

import { cn } from "@/lib/utils"

// shadcn's Switch API (checked / onCheckedChange) on a plain button with role="switch": the
// project has no @radix-ui/react-switch, and a native button gives the same keyboard and
// screen-reader behaviour (Space/Enter toggle, "on/off" announced from aria-checked).
const Switch = React.forwardRef(({ className, checked = false, onCheckedChange, disabled, onClick, ...props }, ref) => {
  const state = checked ? "checked" : "unchecked"
  return (
    <button
      ref={ref}
      type="button"
      role="switch"
      aria-checked={checked}
      data-state={state}
      disabled={disabled}
      onClick={(e) => {
        onClick?.(e)
        if (!e.defaultPrevented) onCheckedChange?.(!checked)
      }}
      className={cn(
        "peer inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border-2 border-transparent transition-colors duration-150 ease-out",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-600/60 focus-visible:ring-offset-1",
        "disabled:cursor-not-allowed disabled:opacity-50",
        "data-[state=checked]:bg-sky-600 data-[state=unchecked]:bg-slate-400",
        className
      )}
      {...props}>
      <span
        data-state={state}
        className="pointer-events-none block h-4 w-4 rounded-full bg-white shadow-sm ring-0 transition-transform duration-150 ease-out data-[state=checked]:translate-x-4 data-[state=unchecked]:translate-x-0 motion-reduce:transition-none"
      />
    </button>
  )
})
Switch.displayName = "Switch"

export { Switch }
