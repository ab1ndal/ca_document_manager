// "Here now": who else has this view open (live presence, spec
// docs/superpowers/specs/2026-12-11-live-presence-design.md, "UI"). One initials chip per
// person in their colour; the tooltip names the row and column; a click goes to their cell.
// A row this list doesn't show is said, and its chip does nothing.
import { personColor, presenceInitials } from "@/lib/presence";

/**
 * people: barPeople(...) entries; describe(person) -> {text, inList}; onPick(entry).
 */
export default function PresenceBar({ people, describe, onPick }) {
  if (!people?.length) return null;
  return (
    <div role="group" aria-label="Here now" className="ml-auto flex items-center gap-1">
      <span className="mr-0.5 font-semibold text-slate-700">Here now</span>
      {people.map((p) => {
        const { text, inList } = describe(p);
        const style = p.you ? undefined : { background: personColor(p.person).outline };
        return (
          <button
            key={p.you ? "__you" : p.person || p.entry.key}
            type="button"
            title={text}
            aria-label={text}
            aria-disabled={inList ? undefined : "true"}
            onClick={() => inList && onPick(p.entry)}
            style={style}
            className={
              "inline-flex h-6 min-w-6 items-center justify-center rounded-full px-1.5 text-[11px] font-semibold leading-none " +
              "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600 " +
              (p.you ? "border border-slate-300 bg-white text-slate-700 " : "text-white ") +
              (inList ? "cursor-pointer" : "cursor-default opacity-60 ring-1 ring-dashed ring-slate-400")
            }
          >
            {p.you ? "You" : presenceInitials(p.name)}
          </button>
        );
      })}
    </div>
  );
}
