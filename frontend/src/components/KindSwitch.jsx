import React from "react";
import { kindUi } from "@/lib/itemKinds";

const plainClick = (e) => e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey;

/**
 * Header "RFIs | Submittals": which document type the project page shows. Switching kinds is
 * page navigation, so it is a `nav` of links (`aria-current="page"` on the shown one): Tab and
 * Enter, shareable, opens in a new tab. A plain click switches in place (`onSwitch(kind)`, so
 * the page can first ask about unsaved NYA changes); modified clicks keep the browser's
 * behaviour. Hidden with fewer than two kinds: single-kind projects see no new chrome.
 * `kinds`: the kinds to offer, `value`: the shown one, `hrefFor(kind)`: the link.
 */
export default function KindSwitch({ kinds, value, hrefFor, onSwitch }) {
  if (!Array.isArray(kinds) || kinds.length < 2) return null;
  return (
    <nav aria-label="Document type" className="shrink-0">
      <ul className="inline-flex gap-0.5 rounded-lg border border-slate-200 bg-slate-100/70 p-0.5">
        {kinds.map((kind) => {
          const on = kind === value;
          return (
            <li key={kind}>
              <a
                href={hrefFor(kind)}
                aria-current={on ? "page" : undefined}
                onClick={(e) => {
                  if (!onSwitch || !plainClick(e)) return;
                  e.preventDefault();
                  if (!on) onSwitch(kind);
                }}
                className={`flex h-8 items-center rounded-md px-3 text-sm font-semibold transition-colors duration-150 ease-out focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600 motion-reduce:transition-none ${
                  on
                    ? "bg-white text-slate-900 shadow-[0_1px_2px_rgba(15,23,42,0.08),0_1px_6px_-2px_rgba(15,23,42,0.08)]"
                    : "text-slate-600 hover:bg-white/60 hover:text-slate-900"
                }`}
              >
                {kindUi(kind).nounPlural}
              </a>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
